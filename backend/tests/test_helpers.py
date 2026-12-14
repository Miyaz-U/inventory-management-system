from datetime import date
from decimal import Decimal

import pytest

from app.models import StoreSettings
from app.services.codes import is_valid_ean13, make_ean13, make_sku
from app.services.numbering import fiscal_year, next_number
from app.services.tax import gst_rate_for, round_to_rupee, split_inclusive


def test_ean13():
    code = make_ean13(1)
    assert code == "2000000000015" and is_valid_ean13(code)
    assert not is_valid_ean13("2000000000016") and not is_valid_ean13("abc")
    assert is_valid_ean13("4006381333931")  # known valid EAN
    with pytest.raises(ValueError):
        make_ean13(10**9)


def test_sku():
    assert make_sku("tsh-100", "Navy Blue", "XL") == "TSH100-NAV-XL"
    assert make_sku("A", "", "") == "A-X-X"


@pytest.mark.parametrize("d,fy", [(date(2026, 3, 31), "2526"), (date(2026, 4, 1), "2627"), (date(2099, 12, 1), "9900")])
def test_fiscal_year(d, fy):
    assert fiscal_year(d) == fy


def test_next_number_sequential_per_fy(db):
    assert next_number(db, "INV", date(2026, 5, 1)) == "INV/2627/000001"
    assert next_number(db, "INV", date(2026, 6, 1)) == "INV/2627/000002"
    assert next_number(db, "INV", date(2027, 4, 1)) == "INV/2728/000001"
    assert next_number(db, "RET", date(2026, 6, 1)) == "RET/2627/000001"


S = StoreSettings(gst_slab_threshold=Decimal("2500"), gst_rate_low=Decimal("5"), gst_rate_high=Decimal("18"))


@pytest.mark.parametrize("unit,rate,expected", [
    (Decimal("2500"), None, Decimal("5")), (Decimal("2500.01"), None, Decimal("18")),
    (Decimal("100"), Decimal("12"), Decimal("12")), (Decimal("9000"), Decimal("0"), Decimal("0")),
])
def test_gst_rate_for(unit, rate, expected):
    assert gst_rate_for(unit, rate, S) == expected


def test_split_inclusive():
    assert split_inclusive(Decimal("1050"), Decimal("5")) == (Decimal("1000.00"), Decimal("50.00"))
    assert split_inclusive(Decimal("699"), Decimal("5")) == (Decimal("665.71"), Decimal("33.29"))
    assert split_inclusive(Decimal("500"), Decimal("0")) == (Decimal("500.00"), Decimal("0"))


@pytest.mark.parametrize("amt,total,ro", [("1398.50", "1399.00", "0.50"), ("1398.49", "1398.00", "-0.49"),
                                          ("100", "100.00", "0.00")])
def test_round_to_rupee(amt, total, ro):
    assert round_to_rupee(Decimal(amt)) == (Decimal(total), Decimal(ro))
