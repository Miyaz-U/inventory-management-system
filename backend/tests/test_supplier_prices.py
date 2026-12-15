"""R1: versioned supplier price lists, supplier lead time and order charge."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import AuditLog, Supplier, SupplierPrice

API = "/api/v1"


def _price(client, h, sup_id, **body):
    data = {"unit_price": "250", "valid_from": "2026-01-01"} | body
    return client.post(f"{API}/suppliers/{sup_id}/prices", headers=h, json=data)


def test_create_variant_and_product_prices(client, manager_h, retail):
    sup = retail["suppliers"][0]["id"]
    v = retail["variants"][0]["id"]
    r = _price(client, manager_h, sup, variant_id=v, min_order_qty="20", pack_size="5", note="Price list Q1")
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["lineage_id"] == out["id"] and out["superseded_at"] is None and out["recorded_by"]
    assert (out["unit_price"], out["min_order_qty"], out["pack_size"]) == ("250.0000", "20.000", "5.000")
    r = _price(client, manager_h, sup, product_id=retail["product"]["id"], unit_price="240.5")
    assert r.status_code == 201 and r.json()["variant_id"] is None
    lst = client.get(f"{API}/suppliers/{sup}/prices", headers=manager_h).json()
    assert lst["total"] == 2
    assert client.get(f"{API}/suppliers/{sup}/prices?variant_id={v}", headers=manager_h).json()["total"] == 1


def test_price_target_label_for_display(client, manager_h, retail):
    """Prices carry a read-only label naming the variant (with SKU) or the whole product, for the price list."""
    sup = retail["suppliers"][0]["id"]
    var, prod = retail["variants"][0], retail["product"]
    vr = _price(client, manager_h, sup, variant_id=var["id"]).json()
    pr = _price(client, manager_h, sup, product_id=prod["id"]).json()
    assert vr["target_label"] == f"{prod['name']} {var['size']} · {var['color']} ({var['sku']})"
    assert pr["target_label"] == f"{prod['name']} (whole product, {prod['style_code']})"
    labels = {p["id"]: p["target_label"] for p in client.get(f"{API}/suppliers/{sup}/prices", headers=manager_h).json()["items"]}
    assert labels == {vr["id"]: vr["target_label"], pr["id"]: pr["target_label"]}
    hist = client.get(f"{API}/supplier-prices/{vr['lineage_id']}/history", headers=manager_h).json()
    assert hist[0]["target_label"] == vr["target_label"]


@pytest.mark.parametrize("body", [
    {},  # no target
    {"variant_id": 1, "product_id": 1},  # both targets
    {"variant_id": 1, "unit_price": "-1"},
    {"variant_id": 1, "min_order_qty": "0"},
    {"variant_id": 1, "pack_size": "0"},
    {"variant_id": 1, "valid_until": "2025-12-31"},  # ends before it starts
    {"variant_id": 1, "unit_price": "1.00001"},  # too many decimals
    {"variant_id": 1, "surprise": True},  # unknown field
])
def test_price_validation(client, manager_h, retail, body):
    assert _price(client, manager_h, retail["suppliers"][0]["id"], **body).status_code == 422


def test_price_not_found_cases(client, manager_h, retail):
    sup = retail["suppliers"][0]["id"]
    assert _price(client, manager_h, 999, variant_id=retail["variants"][0]["id"]).status_code == 404
    assert _price(client, manager_h, sup, variant_id=999).status_code == 404
    assert _price(client, manager_h, sup, product_id=999).status_code == 404
    assert client.get(f"{API}/suppliers/999/prices", headers=manager_h).status_code == 404
    assert client.put(f"{API}/supplier-prices/999", headers=manager_h,
                      json={"variant_id": 1, "unit_price": "1", "valid_from": "2026-01-01"}).status_code == 404


def test_overlapping_prices_rejected(client, manager_h, retail):
    sup, other = retail["suppliers"][0]["id"], retail["suppliers"][1]["id"]
    v = retail["variants"][0]["id"]
    assert _price(client, manager_h, sup, variant_id=v, valid_from="2026-01-01",
                  valid_until="2026-03-31").status_code == 201
    r = _price(client, manager_h, sup, variant_id=v, valid_from="2026-03-31")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "price_overlap"
    # Back-to-back periods, another supplier, another variant or an inactive record are all fine.
    assert _price(client, manager_h, sup, variant_id=v, valid_from="2026-04-01").status_code == 201
    assert _price(client, manager_h, other, variant_id=v, valid_from="2026-02-01").status_code == 201
    assert _price(client, manager_h, sup, variant_id=retail["variants"][1]["id"]).status_code == 201
    assert _price(client, manager_h, sup, variant_id=v, valid_from="2026-02-01", is_active=False).status_code == 201
    # An open-ended price overlaps anything after it.
    r = _price(client, manager_h, sup, variant_id=v, valid_from="2027-06-01", valid_until="2027-06-30")
    assert r.status_code == 409


def test_update_creates_new_version_and_keeps_history(client, manager_h, admin_h, retail, db):
    sup = retail["suppliers"][0]["id"]
    v = retail["variants"][0]["id"]
    first = _price(client, manager_h, sup, variant_id=v).json()
    body = {"variant_id": v, "unit_price": "230", "valid_from": "2026-01-01"}
    second = client.put(f"{API}/supplier-prices/{first['id']}", headers=admin_h, json=body)
    assert second.status_code == 200
    second = second.json()
    assert second["id"] != first["id"] and second["lineage_id"] == first["lineage_id"]
    # Editing the old version again is refused: the caller must reload.
    r = client.put(f"{API}/supplier-prices/{first['id']}", headers=manager_h, json=body | {"unit_price": "1"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "stale_version"
    hist = client.get(f"{API}/supplier-prices/{first['lineage_id']}/history", headers=manager_h).json()
    assert [h["unit_price"] for h in hist] == ["250.0000", "230.0000"]
    # Contiguous validity: the old version ends exactly when the new one was recorded (point-in-time reads).
    old, new = db.get(SupplierPrice, first["id"]), db.get(SupplierPrice, second["id"])
    assert old.superseded_at == new.recorded_at and new.superseded_at is None
    assert client.get(f"{API}/suppliers/{sup}/prices", headers=manager_h).json()["total"] == 1  # current only
    # The record can't move to another item.
    r = client.put(f"{API}/supplier-prices/{second['id']}", headers=manager_h,
                   json=body | {"variant_id": retail["variants"][1]["id"]})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "target_change"
    # Deactivation is a new version, audited as such; nothing is deleted.
    r = client.put(f"{API}/supplier-prices/{second['id']}", headers=manager_h, json=body | {"is_active": False})
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert len(db.scalars(select(SupplierPrice)).all()) == 3
    actions = db.scalars(select(AuditLog.action).where(AuditLog.entity == "supplier_price")
                         .order_by(AuditLog.id)).all()
    assert actions == ["create", "update", "deactivate"]
    assert client.delete(f"{API}/supplier-prices/{second['id']}", headers=manager_h).status_code == 405


def test_price_endpoints_need_manager(client, cashier_h, retail):
    sup = retail["suppliers"][0]["id"]
    assert client.get(f"{API}/suppliers/{sup}/prices", headers=cashier_h).status_code == 403
    assert _price(client, cashier_h, sup, variant_id=retail["variants"][0]["id"]).status_code == 403
    assert client.get(f"{API}/supplier-prices/1/history", headers=cashier_h).status_code == 403


def test_supplier_lead_time_and_order_charge(client, manager_h, db):
    r = client.post(f"{API}/suppliers", headers=manager_h,
                    json={"name": "Gamma Mills", "phone": "9876543210", "lead_time_days": 10, "order_charge": "450"})
    assert r.status_code == 201, r.text
    s = r.json()
    assert (s["lead_time_days"], s["order_charge"]) == (10, "450.00")
    # Existing full-replacement PATCH contract is kept, except the two new fields stay when not sent.
    r = client.patch(f"{API}/suppliers/{s['id']}", headers=manager_h, json={"name": "Gamma Mills"})
    assert (r.json()["lead_time_days"], r.json()["order_charge"], r.json()["phone"]) == (10, "450.00", "")
    r = client.patch(f"{API}/suppliers/{s['id']}", headers=manager_h,
                     json={"name": "Gamma Mills", "lead_time_days": None, "order_charge": None})
    assert (r.json()["lead_time_days"], r.json()["order_charge"]) == (None, None)
    for bad in ({"lead_time_days": -1}, {"lead_time_days": 366}, {"order_charge": "-5"},
                {"order_charge": "1.234"}):
        assert client.patch(f"{API}/suppliers/{s['id']}", headers=manager_h,
                            json={"name": "Gamma Mills"} | bad).status_code == 422
    # Database constraints back the API validation.
    sup = db.get(Supplier, s["id"])
    sup.lead_time_days = 400
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    sup = db.get(Supplier, s["id"])
    sup.order_charge = Decimal("-1")
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_price_target_check_constraint(db, retail):
    db.add(SupplierPrice(supplier_id=retail["suppliers"][0]["id"], product_id=None, variant_id=None,
                         unit_price=Decimal("1"), valid_from=date(2026, 1, 1)))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
