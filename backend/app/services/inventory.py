"""The ONLY code path that changes stock (ARCHITECTURE §2.3 rule 3)."""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import DomainError
from app.core.money import ZERO, cost, qty
from app.models import InventoryBalance, ProductVariant, StockLocation, StockMovement, User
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


def balance_for(db: Session, variant: ProductVariant, location: StockLocation, *, create: bool = False
                ) -> InventoryBalance | None:
    b = db.scalar(select(InventoryBalance).where(InventoryBalance.variant_id == variant.id,
                                                 InventoryBalance.location_id == location.id))
    if b is None and create:
        b = InventoryBalance(variant_id=variant.id, location_id=location.id, quantity=ZERO)
        db.add(b)
        db.flush()
    return b


def location_qty(db: Session, variant: ProductVariant, location: StockLocation) -> Decimal:
    b = balance_for(db, variant, location)
    return Decimal(b.quantity) if b else ZERO


def apply_movement(
    db: Session,
    variant: ProductVariant,
    change: Decimal,
    mtype: str,
    user: User | None,
    *,
    location: StockLocation,
    unit_cost: Decimal | None = None,
    reason: str = "",
    ref_type: str | None = None,
    ref_id: int | None = None,
) -> StockMovement:
    """Apply a signed stock change at one stock location, in the caller's transaction, and record it in the ledger.

    The location's balance may never go negative (stock elsewhere does not count). variant.stock_qty is kept as the
    total over all locations in the same transaction; the weighted-average cost stays one figure per variant and is
    computed on that total. balance_after is the location's balance."""
    change = qty(change)
    if change == ZERO:
        raise DomainError("Quantity change cannot be zero", "invalid_quantity")
    check_quantity(variant, abs(change))
    bal = balance_for(db, variant, location, create=True)
    at_location = Decimal(bal.quantity)
    new_at_location = at_location + change
    if new_at_location < ZERO:
        have, want = f"{at_location.normalize():f}", f"{(-change).normalize():f}"
        raise InsufficientStock(f"{variant.sku}: only {have} in stock at {location.name}, cannot remove {want}")
    total = Decimal(variant.stock_qty)
    new_total = total + change

    if change > ZERO and mtype in INBOUND_COSTED and unit_cost is not None:
        old_value = total * Decimal(variant.avg_cost)
        variant.avg_cost = cost((old_value + change * unit_cost) / new_total)
    movement_cost = unit_cost if (change > ZERO and unit_cost is not None) else Decimal(variant.avg_cost)
    bal.quantity = new_at_location
    variant.stock_qty = new_total
    m = StockMovement(variant_id=variant.id, location_id=location.id, type=mtype, quantity=change,
                      balance_after=new_at_location,
                      unit_cost=cost(movement_cost), reason=reason[:200], ref_type=ref_type, ref_id=ref_id,
                      user_id=user.id if user else None)
    db.add(m)
    db.flush()
    return m


def stock_in(db: Session, variant: ProductVariant, quantity: Decimal, user: User, unit_cost: Decimal | None,
             reason: str, *, location: StockLocation) -> StockMovement:
    m = apply_movement(db, variant, quantity, "stock_in", user, unit_cost=unit_cost, reason=reason or "Stock in",
                       location=location)
    audit.log(db, user.id, "stock_in", "variant", variant.id, quantity=quantity, unit_cost=unit_cost, reason=reason,
              location=location.code)
    return m


def stock_out(db: Session, variant: ProductVariant, quantity: Decimal, user: User, reason: str,
              note: str = "", *, location: StockLocation) -> StockMovement:
    text = reason.replace("_", " ") + (f": {note}" if note else "")
    m = apply_movement(db, variant, -quantity, "stock_out", user, reason=text, location=location)
    audit.log(db, user.id, "stock_out", "variant", variant.id, quantity=quantity, reason=text, location=location.code)
    return m


def adjust_to(db: Session, variant: ProductVariant, counted: Decimal, user: User,
              reason: str, *, location: StockLocation) -> StockMovement | None:
    """Set the counted quantity at one location (a physical count of that location only)."""
    check_quantity(variant, counted)
    diff = qty(counted) - location_qty(db, variant, location)
    if diff == ZERO:
        return None
    m = apply_movement(db, variant, diff, "adjustment", user, reason=reason or "Physical count", location=location)
    audit.log(db, user.id, "adjust", "variant", variant.id, counted=counted, change=diff, reason=reason,
              location=location.code)
    return m
