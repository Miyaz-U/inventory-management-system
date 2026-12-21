"""POS pricing, checkout, returns and exchanges (ARCHITECTURE rules B6–B11).

Totals are always recomputed here from catalogue prices; the client only sends variant ids,
quantities and discount requests. Every stock change goes through inventory.apply_movement.
"""

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.errors import Conflict, DomainError, NotFound
from app.core.money import ZERO, money, qty
from app.models import (
    Customer,
    Payment,
    ProductVariant,
    ReturnItem,
    Sale,
    SaleItem,
    SalesReturn,
    StockLocation,
    Store,
    StoreSettings,
    User,
)
from app.schemas.pos import CartLine, CheckoutIn, Discount, ExchangeIn, PaymentIn, ReturnIn, ReturnLineIn
from app.services import audit, inventory
from app.services.numbering import next_number
from app.services.queries import local_date, today_local
from app.services.tax import gst_rate_for, round_to_rupee, split_inclusive

HUNDRED = Decimal("100")

sale_load = (
    selectinload(Sale.items),
    selectinload(Sale.payments),
    selectinload(Sale.returns).selectinload(SalesReturn.items),
    joinedload(Sale.customer),
    joinedload(Sale.cashier),
    joinedload(Sale.location),
)


def _discount_amount(d: Discount | None, base: Decimal) -> Decimal:
    if d is None or d.value == ZERO:
        return ZERO
    return money(base * d.value / HUNDRED) if d.type == "percent" else money(d.value)


def quote(db: Session, lines: list[CartLine], bill_discount: Discount | None, s: StoreSettings,
          user: User, location: StockLocation) -> dict:
    """Price a cart. Problems are collected in `errors`; checkout refuses a quote with errors.

    Stock is checked at `location` (the store's sales location); stock at other locations cannot be sold."""
    errors: list[str] = []
    ids = {ln.variant_id for ln in lines}
    variants = {
        v.id: v for v in db.scalars(
            select(ProductVariant).options(joinedload(ProductVariant.product)).where(ProductVariant.id.in_(ids))
        )
    }
    stock_at = {vid: inventory.location_qty(db, v, location) for vid, v in variants.items()}
    priced = []
    for ln in lines:
        v = variants.get(ln.variant_id)
        if v is None:
            raise NotFound(f"Variant {ln.variant_id} not found")
        if not (v.is_active and v.product.is_active):
            errors.append(f"{v.sku} is inactive and cannot be sold")
        try:
            inventory.check_quantity(v, ln.quantity)
        except DomainError as e:
            errors.append(e.message)
        quantity = qty(ln.quantity)
        gross = money(Decimal(v.price) * quantity)
        line_disc = _discount_amount(ln.discount, gross)
        if line_disc > gross:
            errors.append(f"{v.sku}: discount is larger than the line amount")
            line_disc = gross
        priced.append({"v": v, "quantity": quantity, "gross": gross, "line_discount": line_disc})

    after_line = sum((p["gross"] - p["line_discount"] for p in priced), ZERO)
    bill_disc = _discount_amount(bill_discount, after_line)
    if bill_disc > after_line:
        errors.append("Bill discount is larger than the bill amount")
        bill_disc = after_line
    # Allocate the bill discount pro rata; the rounding remainder goes to the largest line.
    shares = [money(bill_disc * (p["gross"] - p["line_discount"]) / after_line) if after_line else ZERO
              for p in priced]
    if priced and bill_disc:
        biggest = max(range(len(priced)), key=lambda i: priced[i]["gross"] - priced[i]["line_discount"])
        shares[biggest] += bill_disc - sum(shares, ZERO)

    wanted: dict[int, Decimal] = defaultdict(lambda: ZERO)
    out_lines = []
    for p, share in zip(priced, shares, strict=True):
        v = p["v"]
        discount = p["line_discount"] + share
        net = p["gross"] - discount
        rate = money(gst_rate_for(net / p["quantity"], v.product.gst_rate, s))
        taxable, tax = split_inclusive(net, rate)
        wanted[v.id] += p["quantity"]
        out_lines.append({
            "variant_id": v.id, "sku": v.sku, "name": v.product.name, "size": v.size, "color": v.color,
            "quantity": p["quantity"], "unit_price": money(v.price), "mrp": money(v.product.mrp),
            "line_discount": p["line_discount"], "bill_discount_share": share, "discount": discount,
            "net_amount": net, "gst_rate": rate, "taxable_value": taxable, "tax_amount": tax,
            "stock_qty": stock_at[v.id], "unit_cost": Decimal(v.avg_cost),
        })
    for vid, q in wanted.items():
        v = variants[vid]
        if q > stock_at[vid]:
            errors.append(f"{v.sku}: only {stock_at[vid].normalize():f} in stock")

    subtotal = sum((ln["unit_price"] * ln["quantity"] for ln in out_lines), ZERO)
    subtotal = money(subtotal)
    discount_total = sum((ln["discount"] for ln in out_lines), ZERO)
    tax_total = sum((ln["tax_amount"] for ln in out_lines), ZERO)
    net_total = sum((ln["net_amount"] for ln in out_lines), ZERO)
    total, round_off = round_to_rupee(net_total)
    pct = money(discount_total * HUNDRED / subtotal) if subtotal else ZERO
    if user.role == "cashier" and pct > Decimal(s.cashier_max_discount_pct):
        errors.append(f"Discount {pct}% exceeds the cashier limit of {money(s.cashier_max_discount_pct)}%; "
                      "a manager must apply it")
    cgst = money(tax_total / 2)
    return {
        "lines": out_lines, "item_count": qty(sum((ln["quantity"] for ln in out_lines), ZERO)),
        "subtotal": subtotal, "discount_total": money(discount_total), "discount_pct": pct,
        "taxable_total": money(sum((ln["taxable_value"] for ln in out_lines), ZERO)),
        "cgst": cgst, "sgst": money(tax_total - cgst), "net_total": money(net_total),
        "round_off": round_off, "total": total, "errors": errors, "_variants": variants,
    }


def _validate_payments(payments: list[PaymentIn], due: Decimal) -> tuple[list[tuple[str, Decimal, str]], Decimal]:
    """Return the payment rows to record (cash net of change) and the change to hand back."""
    for p in payments:
        if p.method == "upi" and not p.confirmed:
            raise DomainError("UPI payment must be confirmed as received before completing the bill "
                              "(showing the QR code is not a payment)", "payment_unconfirmed")
    cash = sum((p.amount for p in payments if p.method == "cash"), ZERO)
    other = sum((p.amount for p in payments if p.method != "cash"), ZERO)
    if other > due:
        raise DomainError("UPI/card amounts cannot exceed the amount due", "payment_overpaid")
    if cash + other < due:
        raise DomainError(f"Payments of {money(cash + other)} do not cover the amount due {money(due)}",
                          "payment_short")
    change = money(cash + other - due)
    rows = [(p.method, money(p.amount), p.reference.strip()) for p in payments if p.method != "cash"]
    if cash - change > ZERO:
        refs = ", ".join(p.reference.strip() for p in payments if p.method == "cash" and p.reference.strip())
        rows.insert(0, ("cash", money(cash - change), refs[:60]))
    return rows, change


def _create_sale(db: Session, q: dict, rows: list[tuple[str, Decimal, str]], user: User, store: Store,
                 location: StockLocation, customer_id: int | None, key: str) -> Sale:
    if customer_id is not None and db.get(Customer, customer_id) is None:
        raise NotFound("Customer not found")
    sale = Sale(invoice_no=next_number(db, store.invoice_prefix, today_local()), customer_id=customer_id,
                location_id=location.id,
                cashier_id=user.id, subtotal=q["subtotal"], discount_total=q["discount_total"],
                taxable_total=q["taxable_total"], cgst=q["cgst"], sgst=q["sgst"], round_off=q["round_off"],
                total=q["total"], status="completed", idempotency_key=key)
    db.add(sale)
    db.flush()
    for ln in q["lines"]:
        sale.items.append(SaleItem(
            variant_id=ln["variant_id"], sku=ln["sku"], name=ln["name"], size=ln["size"], color=ln["color"],
            quantity=ln["quantity"], unit_price=ln["unit_price"], discount=ln["discount"],
            net_amount=ln["net_amount"], gst_rate=ln["gst_rate"], taxable_value=ln["taxable_value"],
            tax_amount=ln["tax_amount"], unit_cost=ln["unit_cost"], returned_qty=ZERO,
        ))
        inventory.apply_movement(db, q["_variants"][ln["variant_id"]], -ln["quantity"], "sale", user,
                                 ref_type="sale", ref_id=sale.id, reason=sale.invoice_no, location=location)
    for method, amount, ref in rows:
        sale.payments.append(Payment(method=method, amount=amount, reference=ref, direction="in"))
    db.flush()
    return sale


def find_by_key(db: Session, key: str) -> Sale | None:
    return db.scalar(select(Sale).options(*sale_load).where(Sale.idempotency_key == key))


def _replay(existing: Sale, user: User) -> Sale:
    if existing.cashier_id != user.id:
        raise Conflict("This checkout key was already used by another user", "idempotency_conflict")
    existing.replayed = True  # type: ignore[attr-defined]
    return existing


def checkout(db: Session, data: CheckoutIn, user: User, s: StoreSettings, store: Store,
             location: StockLocation) -> tuple[Sale, Decimal]:
    """Create a bill atomically at the store's sales location. Repeating the same idempotency_key returns the
    original bill."""
    existing = find_by_key(db, data.idempotency_key)
    if existing:
        return _replay(existing, user), ZERO
    q = quote(db, data.lines, data.bill_discount, s, user, location)
    if q["errors"]:
        raise DomainError("; ".join(q["errors"]), "invalid_cart")
    rows, change = _validate_payments(data.payments, q["total"])
    try:
        sale = _create_sale(db, q, rows, user, store, location, data.customer_id, data.idempotency_key)
        audit.log(db, user.id, "sale.create", "sale", sale.id, invoice_no=sale.invoice_no, total=str(sale.total))
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = find_by_key(db, data.idempotency_key)
        if existing is None:
            raise
        return _replay(existing, user), ZERO
    except Exception:
        db.rollback()
        raise
    return sale, change


# ---------------------------------------------------------------- returns


def get_sale(db: Session, sale_id: int, store: Store | None = None) -> Sale:
    """A sale; with `store`, only a sale made at one of that store's locations (others read as not found)."""
    sale = db.scalar(select(Sale).options(*sale_load).where(Sale.id == sale_id))
    if sale is None or (store is not None and sale.location.store_id != store.id):
        raise NotFound("Sale not found")
    return sale


def _build_return(db: Session, sale: Sale, items: list[ReturnLineIn], reason: str, user: User,
                  s: StoreSettings, refund_method: str) -> SalesReturn:
    if (today_local() - local_date(sale.created_at)).days > s.return_window_days:
        raise DomainError(f"Returns are only accepted within {s.return_window_days} days of the sale",
                          "return_window")
    by_id = {it.id: it for it in sale.items}
    wanted: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for ln in items:
        if ln.sale_item_id not in by_id:
            raise DomainError(f"Item {ln.sale_item_id} is not on invoice {sale.invoice_no}", "invalid_item")
        wanted[ln.sale_item_id] += qty(ln.quantity)

    refunded_before = defaultdict(lambda: ZERO)
    for r in sale.returns:
        for ri in r.items:
            refunded_before[ri.sale_item_id] += Decimal(ri.refund_amount)

    ret = SalesReturn(number=next_number(db, "RET", today_local()), sale_id=sale.id, reason=reason.strip(),
                      refund_total=ZERO, refund_method=refund_method, user_id=user.id)
    db.add(ret)
    db.flush()
    raw_total = ZERO
    variants = {v.id: v for v in db.scalars(
        select(ProductVariant).options(joinedload(ProductVariant.product))
        .where(ProductVariant.id.in_({by_id[i].variant_id for i in wanted}))
    )}
    for item_id, q in wanted.items():
        it = by_id[item_id]
        remaining = Decimal(it.quantity) - Decimal(it.returned_qty)
        if q > remaining:
            raise DomainError(f"{it.sku}: only {remaining.normalize():f} left to return", "return_too_many")
        if q == remaining:  # last units take whatever is left so totals reconcile exactly
            refund = money(Decimal(it.net_amount) - refunded_before[item_id])
        else:
            refund = money(Decimal(it.net_amount) * q / Decimal(it.quantity))
        _, tax = split_inclusive(refund, Decimal(it.gst_rate))
        ret.items.append(ReturnItem(sale_item_id=it.id, quantity=q, refund_amount=refund, tax_amount=tax))
        it.returned_qty = Decimal(it.returned_qty) + q
        raw_total += refund
        # Returned goods go back to the location the sale was made from (Phase 1: no cross-store returns).
        inventory.apply_movement(db, variants[it.variant_id], q, "return", user, unit_cost=Decimal(it.unit_cost),
                                 ref_type="return", ref_id=ret.id, reason=f"{ret.number} ({sale.invoice_no})",
                                 location=sale.location)

    previous = sum((Decimal(r.refund_total) for r in sale.returns if r.id != ret.id), ZERO)
    fully = all(Decimal(it.returned_qty) == Decimal(it.quantity) for it in sale.items)
    refund_total = money(Decimal(sale.total) - previous) if fully else round_to_rupee(raw_total)[0]
    refund_total = max(ZERO, min(refund_total, money(Decimal(sale.total) - previous)))
    ret.refund_total = refund_total
    sale.status = "returned" if fully else "partially_returned"
    db.flush()
    return ret


def create_return(db: Session, sale_id: int, data: ReturnIn, user: User, s: StoreSettings,
                  store: Store) -> SalesReturn:
    sale = get_sale(db, sale_id, store)
    try:
        ret = _build_return(db, sale, data.items, data.reason, user, s, data.refund_method)
        if ret.refund_total > ZERO:
            db.add(Payment(return_id=ret.id, method=data.refund_method, amount=ret.refund_total,
                           reference=data.refund_reference.strip(), direction="out"))
        audit.log(db, user.id, "sale.return", "sale", sale.id, number=ret.number, refund=str(ret.refund_total))
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(ret)
    return ret


def create_exchange(db: Session, sale_id: int, data: ExchangeIn, user: User, s: StoreSettings, store: Store,
                    location: StockLocation) -> dict:
    """Return items and sell replacements in one transaction; the return credit pays the new bill first."""
    existing = find_by_key(db, data.idempotency_key)
    if existing:
        _replay(existing, user)
        refs = [p.reference for p in existing.payments if p.method == "exchange"]
        ret = db.scalar(select(SalesReturn).options(selectinload(SalesReturn.items)).where(
            SalesReturn.sale_id == sale_id, SalesReturn.number.in_(refs) if refs else SalesReturn.id.is_not(None)
        ).order_by(SalesReturn.id.desc()))
        credit = sum((Decimal(p.amount) for p in existing.payments if p.method == "exchange"), ZERO)
        return {"sales_return": ret, "sale": existing, "credit_used": money(credit),
                "refund_due": money(Decimal(ret.refund_total) - credit) if ret else ZERO}
    original = get_sale(db, sale_id, store)
    try:
        ret = _build_return(db, original, data.return_items, data.reason, user, s, "exchange")
        q = quote(db, data.new_lines, data.bill_discount, s, user, location)
        if q["errors"]:
            raise DomainError("; ".join(q["errors"]), "invalid_cart")
        credit = Decimal(ret.refund_total)
        credit_used = min(credit, q["total"])
        rows, _change = _validate_payments(data.payments, q["total"] - credit_used)
        if credit_used > ZERO:
            rows.insert(0, ("exchange", money(credit_used), ret.number))
        sale = _create_sale(db, q, rows, user, store, location, original.customer_id, data.idempotency_key)
        refund_due = money(credit - credit_used)
        if refund_due > ZERO:
            ret.refund_method = data.refund_method
            db.add(Payment(return_id=ret.id, method=data.refund_method, amount=refund_due, direction="out"))
        audit.log(db, user.id, "sale.exchange", "sale", original.id, number=ret.number,
                  new_invoice=sale.invoice_no, credit=str(credit_used), refund=str(refund_due))
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(ret)
    return {"sales_return": ret, "sale": get_sale(db, sale.id), "credit_used": money(credit_used),
            "refund_due": refund_due}

