"""The ONLY code path that changes stock (ARCHITECTURE §2.3 rule 3)."""

from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.errors import DomainError
from app.core.money import ZERO, cost, qty
from app.models import ProductVariant, StockMovement, User
from app.services import audit

WHOLE_UNITS = {"pcs", "pair", "set"}
INBOUND_COSTED = {"purchase", "stock_in"}


class InsufficientStock(DomainError):
    status_code = 409
    code = "insufficient_stock"


def check_quantity(variant: ProductVariant, quantity: Decimal) -> None:
    if variant.product.unit in WHOLE_UNITS and quantity != quantity.to_integral_value():
        raise DomainError(f"{variant.sku}: quantity must be a whole number for unit '{variant.product.unit}'",
                          "invalid_quantity")


def apply_movement(
    db: Session,
    variant: ProductVariant,
    change: Decimal,
    mtype: str,
    user: User | None,
    *,
    unit_cost: Decimal | None = None,
    reason: str = "",
    ref_type: str | None = None,
    ref_id: int | None = None,
) -> StockMovement:
    """Apply a signed stock change in the caller's transaction and record it in the ledger."""
    change = qty(change)
    if change == ZERO:
        raise DomainError("Quantity change cannot be zero", "invalid_quantity")
    check_quantity(variant, abs(change))
    current = Decimal(variant.stock_qty)
    new_qty = current + change
    if new_qty < ZERO:
        have, want = f"{current.normalize():f}", f"{(-change).normalize():f}"
        raise InsufficientStock(f"{variant.sku}: only {have} in stock, cannot remove {want}")

    if change > ZERO and mtype in INBOUND_COSTED and unit_cost is not None:
        old_value = current * Decimal(variant.avg_cost)
        variant.avg_cost = cost((old_value + change * unit_cost) / new_qty)
    movement_cost = unit_cost if (change > ZERO and unit_cost is not None) else Decimal(variant.avg_cost)
    variant.stock_qty = new_qty
    m = StockMovement(variant_id=variant.id, type=mtype, quantity=change, balance_after=new_qty,
                      unit_cost=cost(movement_cost), reason=reason[:200], ref_type=ref_type, ref_id=ref_id,
                      user_id=user.id if user else None)
    db.add(m)
    db.flush()
    return m


def stock_in(db: Session, variant: ProductVariant, quantity: Decimal, user: User, unit_cost: Decimal | None,
             reason: str) -> StockMovement:
    m = apply_movement(db, variant, quantity, "stock_in", user, unit_cost=unit_cost, reason=reason or "Stock in")
    audit.log(db, user.id, "stock_in", "variant", variant.id, quantity=quantity, unit_cost=unit_cost, reason=reason)
    return m


def stock_out(db: Session, variant: ProductVariant, quantity: Decimal, user: User, reason: str,
              note: str = "") -> StockMovement:
    text = reason.replace("_", " ") + (f": {note}" if note else "")
    m = apply_movement(db, variant, -quantity, "stock_out", user, reason=text)
    audit.log(db, user.id, "stock_out", "variant", variant.id, quantity=quantity, reason=text)
    return m


def adjust_to(db: Session, variant: ProductVariant, counted: Decimal, user: User,
              reason: str) -> StockMovement | None:
    check_quantity(variant, counted)
    diff = qty(counted) - Decimal(variant.stock_qty)
    if diff == ZERO:
        return None
    m = apply_movement(db, variant, diff, "adjustment", user, reason=reason or "Physical count")
    audit.log(db, user.id, "adjust", "variant", variant.id, counted=counted, change=diff, reason=reason)
    return m
