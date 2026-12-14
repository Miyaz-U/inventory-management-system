from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal("0")
PAISE = Decimal("0.01")


def money(v) -> Decimal:
    return Decimal(v).quantize(PAISE, rounding=ROUND_HALF_UP)


def qty(v) -> Decimal:
    return Decimal(v).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def cost(v) -> Decimal:
    return Decimal(v).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
