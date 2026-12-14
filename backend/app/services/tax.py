"""GST-inclusive tax helpers (rules B6/B9 in ARCHITECTURE)."""

from decimal import Decimal

from app.core.money import ZERO, money
from app.models import StoreSettings


def gst_rate_for(unit_net: Decimal, product_rate: Decimal | None, s: StoreSettings) -> Decimal:
    if product_rate is not None:
        return Decimal(product_rate)
    return Decimal(s.gst_rate_low) if unit_net <= Decimal(s.gst_slab_threshold) else Decimal(s.gst_rate_high)


def split_inclusive(net: Decimal, rate: Decimal) -> tuple[Decimal, Decimal]:
    """Return (taxable_value, tax_amount) for a GST-inclusive net amount."""
    if rate <= ZERO:
        return money(net), ZERO
    taxable = money(net / (1 + rate / 100))
    return taxable, money(net - taxable)


def round_to_rupee(amount: Decimal) -> tuple[Decimal, Decimal]:
    """Return (rounded_total, round_off)."""
    rounded = money(amount).quantize(Decimal("1"), rounding="ROUND_HALF_UP")
    return money(rounded), money(rounded - amount)
