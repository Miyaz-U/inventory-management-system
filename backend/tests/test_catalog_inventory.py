from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models import ProductVariant, StockMovement
from app.services.codes import is_valid_ean13

API = "/api/v1"
D = Decimal


@pytest.fixture
def product(client, manager_h):
    b = client.post(f"{API}/brands", json={"name": "Urban Thread"}, headers=manager_h).json()
    c = client.post(f"{API}/categories", json={"name": "T-Shirts"}, headers=manager_h).json()
    r = client.post(f"{API}/products", headers=manager_h, json={
        "style_code": "tsh-100", "name": "Classic Tee", "brand_id": b["id"], "category_id": c["id"],
        "gender": "men", "mrp": "799", "selling_price": "699", "cost_price": "280"})
    assert r.status_code == 201, r.text
    p = r.json()
    r = client.post(f"{API}/products/{p['id']}/variants", headers=manager_h,
                    json={"sizes": ["S", "M"], "colors": ["Black", "Navy Blue"]})
    assert r.status_code == 201, r.text
    p["variants"] = r.json()
    return p


def stock_in(client, h, vid, q, cost=None):
    body = {"variant_id": vid, "quantity": str(q)} | ({"unit_cost": str(cost)} if cost is not None else {})
    return client.post(f"{API}/inventory/stock-in", json=body, headers=h)


# ---------- brands / categories ----------
def test_brand_category_crud(client, manager_h, cashier_h):
    r = client.post(f"{API}/brands", json={"name": "Bloom"}, headers=manager_h)
    assert r.status_code == 201
    assert client.post(f"{API}/brands", json={"name": "bloom"}, headers=manager_h).status_code == 409
    assert client.post(f"{API}/brands", json={"name": "X"}, headers=cashier_h).status_code == 403
    bid = r.json()["id"]
    r = client.patch(f"{API}/brands/{bid}", json={"name": "Bloom Co", "is_active": False}, headers=manager_h)
    assert r.json() == {"id": bid, "name": "Bloom Co", "is_active": False}
    assert client.get(f"{API}/brands?active_only=true", headers=cashier_h).json() == []
    assert client.patch(f"{API}/categories/99", json={"name": "Y"}, headers=manager_h).status_code == 404
    assert client.post(f"{API}/categories", json={"name": ""}, headers=manager_h).status_code == 422


# ---------- products / variants ----------
def test_product_and_variant_generation(client, manager_h, product):
    assert product["style_code"] == "TSH-100"
    vs = product["variants"]
    assert {(v["size"], v["color"]) for v in vs} == {("S", "Black"), ("M", "Black"), ("S", "Navy Blue"), ("M", "Navy Blue")}
    assert {v["sku"] for v in vs} == {"TSH100-BLA-S", "TSH100-BLA-M", "TSH100-NAV-S", "TSH100-NAV-M"}
    assert all(is_valid_ean13(v["barcode"]) for v in vs) and len({v["barcode"] for v in vs}) == 4
    assert all(v["price"] == "699.00" and v["avg_cost"] == "280.0000" and v["stock_qty"] == "0.000" for v in vs)
    # regenerate with an overlapping combination: only new ones are created
    r = client.post(f"{API}/products/{product['id']}/variants", headers=manager_h,
                    json={"sizes": ["m", "L"], "colors": ["black"]})
    assert [(v["size"], v["color"]) for v in r.json()] == [("L", "black")]
    detail = client.get(f"{API}/products/{product['id']}", headers=manager_h).json()
    assert len(detail["variants"]) == 5 and detail["brand"]["name"] == "Urban Thread"


@pytest.mark.parametrize("patch,status", [
    ({"selling_price": "900"}, 422),            # above MRP
    ({"mrp": "-1"}, 422),
    ({"gst_rate": "30"}, 422),
    ({"unit": "kg"}, 422),
    ({"brand_id": 999}, 404),
    ({"mrp": "799.555"}, 422),                  # too many decimals
])
def test_product_validation(client, manager_h, patch, status):
    body = {"style_code": "ABC1", "name": "Thing", "mrp": "799", "selling_price": "699"} | patch
    assert client.post(f"{API}/products", json=body, headers=manager_h).status_code == status


def test_duplicate_style_code_and_roles(client, manager_h, cashier_h, product):
    body = {"style_code": "TSH-100", "name": "Dup", "mrp": "1", "selling_price": "1"}
    assert client.post(f"{API}/products", json=body, headers=manager_h).status_code == 409
    assert client.post(f"{API}/products", json=body | {"style_code": "NEW1"}, headers=cashier_h).status_code == 403
    assert client.get(f"{API}/products", headers=cashier_h).status_code == 200


def test_product_update_and_listing(client, manager_h, product):
    pid = product["id"]
    body = {k: product[k] for k in ("name", "brand_id", "category_id", "gender", "unit", "description", "mrp",
                                    "selling_price", "cost_price", "gst_rate", "is_active")}
    r = client.patch(f"{API}/products/{pid}", json=body | {"name": "Classic Crew Tee", "gst_rate": "5"},
                     headers=manager_h)
    assert r.status_code == 200 and r.json()["name"] == "Classic Crew Tee" and r.json()["gst_rate"] == "5.00"
    stock_in(client, manager_h, product["variants"][0]["id"], 5, 300)
    lst = client.get(f"{API}/products?q=crew", headers=manager_h).json()
    assert lst["total"] == 1 and lst["items"][0]["variant_count"] == 4 and lst["items"][0]["total_stock"] == "5.000"
    assert client.get(f"{API}/products?q=TSH100-NAV", headers=manager_h).json()["total"] == 1
    assert client.get(f"{API}/products?q=zzz", headers=manager_h).json()["total"] == 0
    assert client.get(f"{API}/products/9999", headers=manager_h).status_code == 404


def test_variant_update_rules(client, manager_h, product):
    v1, v2 = product["variants"][:2]
    r = client.patch(f"{API}/variants/{v1['id']}", json={"price_override": "649", "reorder_level": "3"}, headers=manager_h)
    assert r.json()["price"] == "649.00" and r.json()["reorder_level"] == "3.000"
    assert client.patch(f"{API}/variants/{v1['id']}", json={"price_override": "999"}, headers=manager_h).status_code == 400
    assert client.patch(f"{API}/variants/{v1['id']}", json={"barcode": v2["barcode"]}, headers=manager_h).status_code == 409
    assert client.patch(f"{API}/variants/{v1['id']}", json={"barcode": "4006381333932"}, headers=manager_h).status_code == 400
    r = client.patch(f"{API}/variants/{v1['id']}", json={"barcode": "4006381333931"}, headers=manager_h)
    assert r.status_code == 200 and r.json()["barcode"] == "4006381333931"
    # MRP cannot be lowered below a variant override
    body = {k: product[k] for k in ("name", "gender", "unit", "description", "selling_price", "cost_price")}
    assert client.patch(f"{API}/products/{product['id']}", json=body | {"mrp": "700", "selling_price": "600"},
                        headers=manager_h).status_code == 200
    assert client.patch(f"{API}/products/{product['id']}", json=body | {"mrp": "600", "selling_price": "600"},
                        headers=manager_h).status_code == 400


def test_variant_search_and_barcode_lookup(client, cashier_h, manager_h, product):
    v = product["variants"][0]
    r = client.get(f"{API}/variants/barcode/{v['barcode']}", headers=cashier_h)
    assert r.status_code == 200 and r.json()["product_name"] == "Classic Tee" and r.json()["mrp"] == "799.00"
    assert client.get(f"{API}/variants/barcode/{v['sku'].lower()}", headers=cashier_h).json()["id"] == v["id"]
    assert client.get(f"{API}/variants/barcode/0000000000000", headers=cashier_h).status_code == 404
    assert len(client.get(f"{API}/variants/search?q=classic", headers=cashier_h).json()) == 4
    assert len(client.get(f"{API}/variants/search?q=NAV", headers=cashier_h).json()) == 2
    client.patch(f"{API}/variants/{v['id']}", json={"is_active": False}, headers=manager_h)
    assert len(client.get(f"{API}/variants/search?q=classic", headers=cashier_h).json()) == 3


def test_barcodes_skip_codes_already_used(client, manager_h, db):
    from app.seed import seed_demo
    seed_demo(db)  # uses internal barcodes 1..73 without the counter
    b = client.post(f"{API}/products", json={"style_code": "NEW1", "name": "N", "mrp": "10", "selling_price": "10"},
                    headers=manager_h).json()
    vs = client.post(f"{API}/products/{b['id']}/variants", json={"sizes": ["S"], "colors": ["Red"]},
                     headers=manager_h).json()
    assert vs[0]["barcode"] not in {v.barcode for v in db.scalars(select(ProductVariant)) if v.id != vs[0]["id"]}


# ---------- inventory ----------
def test_weighted_average_cost_and_movements(client, manager_h, product):
    vid = product["variants"][0]["id"]
    r = stock_in(client, manager_h, vid, 10, 300)
    assert r.json()["stock_qty"] == "10.000" and r.json()["avg_cost"] == "300.0000"
    r = stock_in(client, manager_h, vid, 5, 330)
    assert r.json()["avg_cost"] == "310.0000"  # (10*300 + 5*330) / 15
    r = stock_in(client, manager_h, vid, 5)     # no cost: average unchanged
    assert r.json()["stock_qty"] == "20.000" and r.json()["avg_cost"] == "310.0000"
    r = client.post(f"{API}/inventory/stock-out", headers=manager_h,
                    json={"variant_id": vid, "quantity": "2", "reason": "damaged", "note": "torn"})
    assert r.json()["stock_qty"] == "18.000" and r.json()["avg_cost"] == "310.0000"
    r = client.post(f"{API}/inventory/adjust", headers=manager_h, json={"variant_id": vid, "counted_qty": "17"})
    assert r.json()["stock_qty"] == "17.000"
    r = client.post(f"{API}/inventory/adjust", headers=manager_h, json={"variant_id": vid, "counted_qty": "17"})
    assert r.headers.get("X-No-Change") == "1"
    mv = client.get(f"{API}/inventory/movements?variant_id={vid}", headers=manager_h).json()
    assert [m["type"] for m in mv["items"]] == ["adjustment", "stock_out", "stock_in", "stock_in", "stock_in"]
    assert [m["quantity"] for m in mv["items"]] == ["-1.000", "-2.000", "5.000", "5.000", "10.000"]
    assert mv["items"][1]["reason"] == "damaged: torn" and mv["items"][0]["user_name"] == "Manager"


def test_negative_stock_prohibited(client, manager_h, product, db):
    vid = product["variants"][0]["id"]
    stock_in(client, manager_h, vid, 3, 100)
    r = client.post(f"{API}/inventory/stock-out", headers=manager_h,
                    json={"variant_id": vid, "quantity": "4", "reason": "lost"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "insufficient_stock"
    assert client.post(f"{API}/inventory/adjust", headers=manager_h,
                       json={"variant_id": vid, "counted_qty": "-1"}).status_code == 422
    db.expire_all()
    assert db.get(ProductVariant, vid).stock_qty == D(3)
    assert db.scalar(select(func.count()).select_from(StockMovement)) == 1


def test_db_constraint_blocks_negative_stock(db, client, manager_h, product):
    from sqlalchemy.exc import IntegrityError
    v = db.get(ProductVariant, product["variants"][0]["id"])
    v.stock_qty = D(-1)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_whole_units_and_validation(client, manager_h, product):
    vid = product["variants"][0]["id"]
    r = stock_in(client, manager_h, vid, "1.5", 10)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "invalid_quantity"
    assert stock_in(client, manager_h, vid, 0, 10).status_code == 422
    assert stock_in(client, manager_h, 9999, 1, 10).status_code == 404
    assert client.post(f"{API}/inventory/stock-out", headers=manager_h,
                       json={"variant_id": vid, "quantity": "1", "reason": "stolen?"}).status_code == 422


def test_decimal_units_allowed_for_metres(client, manager_h):
    p = client.post(f"{API}/products", headers=manager_h, json={"style_code": "FAB1", "name": "Linen fabric",
                    "unit": "m", "mrp": "500", "selling_price": "450"}).json()
    v = client.post(f"{API}/products/{p['id']}/variants", json={"sizes": ["Roll"], "colors": ["Beige"]},
                    headers=manager_h).json()[0]
    assert stock_in(client, manager_h, v["id"], "12.5", 200).json()["stock_qty"] == "12.500"


def test_inventory_permissions(client, cashier_h, product):
    vid = product["variants"][0]["id"]
    assert client.get(f"{API}/inventory", headers=cashier_h).status_code == 403
    assert stock_in(client, cashier_h, vid, 1, 1).status_code == 403
    assert client.get(f"{API}/inventory/movements", headers=cashier_h).status_code == 403


def test_low_stock_and_stock_list(client, manager_h, product):
    v = product["variants"]
    stock_in(client, manager_h, v[0]["id"], 20, 100)
    stock_in(client, manager_h, v[1]["id"], 3, 100)  # reorder level default 5
    low = client.get(f"{API}/inventory/low-stock", headers=manager_h).json()
    assert v[0]["id"] not in {x["id"] for x in low} and v[1]["id"] in {x["id"] for x in low} and len(low) == 3
    lst = client.get(f"{API}/inventory?low_only=true", headers=manager_h).json()
    assert lst["total"] == 3
    assert client.get(f"{API}/inventory?q={v[0]['sku']}", headers=manager_h).json()["items"][0]["stock_qty"] == "20.000"
    dash = client.get(f"{API}/dashboard", headers=manager_h).json()
    assert dash["low_stock_count"] == 3 and dash["stock_value"] == "2300.00"


def test_ledger_matches_stock_after_mixed_operations(client, manager_h, product, db):
    import random
    rng = random.Random(7)
    ids = [v["id"] for v in product["variants"]]
    for _ in range(60):
        vid = rng.choice(ids)
        op = rng.choice(["in", "out", "adj"])
        if op == "in":
            stock_in(client, manager_h, vid, rng.randint(1, 10), rng.randint(50, 500))
        elif op == "out":
            client.post(f"{API}/inventory/stock-out", headers=manager_h,
                        json={"variant_id": vid, "quantity": str(rng.randint(1, 8)), "reason": "other"})
        else:
            client.post(f"{API}/inventory/adjust", headers=manager_h,
                        json={"variant_id": vid, "counted_qty": str(rng.randint(0, 15))})
    db.expire_all()
    for vid in ids:
        v = db.get(ProductVariant, vid)
        total = db.scalar(select(func.coalesce(func.sum(StockMovement.quantity), 0)).where(StockMovement.variant_id == vid))
        assert D(total) == v.stock_qty >= 0
        last = db.scalar(select(StockMovement).where(StockMovement.variant_id == vid).order_by(StockMovement.id.desc()))
        assert last is None or last.balance_after == v.stock_qty


# ---------- suppliers / purchases ----------
@pytest.fixture
def supplier(client, manager_h):
    r = client.post(f"{API}/suppliers", headers=manager_h, json={
        "name": "Sunrise Garments", "phone": "9811111111", "email": "a@b.in", "gstin": "29ABCDE1234F1Z5"})
    assert r.status_code == 201, r.text
    return r.json()


def test_supplier_crud_and_validation(client, manager_h, cashier_h, supplier):
    assert client.post(f"{API}/suppliers", json={"name": "sunrise garments"}, headers=manager_h).status_code == 409
    for bad in ({"name": "X", "email": "nope"}, {"name": "X", "gstin": "123"}, {"name": "X", "phone": "abc"}):
        assert client.post(f"{API}/suppliers", json=bad, headers=manager_h).status_code == 422
    r = client.patch(f"{API}/suppliers/{supplier['id']}", headers=manager_h,
                     json={"name": "Sunrise Garments Pvt Ltd", "is_active": False})
    assert r.status_code == 200 and r.json()["is_active"] is False and r.json()["phone"] == ""
    assert client.get(f"{API}/suppliers?q=sunrise", headers=manager_h).json()["total"] == 1
    assert client.get(f"{API}/suppliers", headers=cashier_h).status_code == 403


def test_purchase_adds_stock_and_updates_cost(client, manager_h, product, supplier, db):
    v1, v2 = product["variants"][:2]
    stock_in(client, manager_h, v1["id"], 10, 300)
    r = client.post(f"{API}/purchases", headers=manager_h, json={
        "supplier_id": supplier["id"], "supplier_invoice_no": "SG-77", "purchase_date": "2026-12-10",
        "items": [{"variant_id": v1["id"], "quantity": "10", "unit_cost": "320"},
                  {"variant_id": v2["id"], "quantity": "4", "unit_cost": "250.50"}]})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["number"] == "PUR/2627/000001" and p["total"] == "4202.00" and p["item_count"] == 2
    assert p["items"][0]["sku"] == v1["sku"]
    db.expire_all()
    assert db.get(ProductVariant, v1["id"]).avg_cost == D("310.0000")
    assert db.get(ProductVariant, v2["id"]).stock_qty == D(4)
    mv = client.get(f"{API}/inventory/movements?type=purchase", headers=manager_h).json()["items"]
    assert {m["ref_id"] for m in mv} == {p["id"]} and mv[0]["reason"] == "Purchase PUR/2627/000001"
    lst = client.get(f"{API}/purchases?q=SG-77", headers=manager_h).json()
    assert lst["total"] == 1 and lst["items"][0]["supplier_name"] == "Sunrise Garments"
    assert client.get(f"{API}/purchases/{p['id']}", headers=manager_h).json()["items"][1]["line_total"] == "1002.00"
    assert client.get(f"{API}/purchases/999", headers=manager_h).status_code == 404


def test_purchase_validation_is_atomic(client, manager_h, product, supplier, db):
    v = product["variants"][0]
    base = {"supplier_id": supplier["id"], "purchase_date": str(date(2026, 12, 1))}
    item = {"variant_id": v["id"], "quantity": "2", "unit_cost": "10"}
    assert client.post(f"{API}/purchases", headers=manager_h, json=base | {"items": []}).status_code == 422
    assert client.post(f"{API}/purchases", headers=manager_h, json=base | {"items": [item, item]}).status_code == 400
    r = client.post(f"{API}/purchases", headers=manager_h,
                    json=base | {"items": [item, {"variant_id": 999, "quantity": "1", "unit_cost": "1"}]})
    assert r.status_code == 404
    r = client.post(f"{API}/purchases", headers=manager_h,
                    json=base | {"items": [item, {**item, "variant_id": product["variants"][1]["id"], "quantity": "0.5"}]})
    assert r.status_code == 400  # fractional pieces -> whole transaction rolled back
    assert client.post(f"{API}/purchases", headers=manager_h, json=base | {"supplier_id": 999, "items": [item]}).status_code == 404
    client.patch(f"{API}/suppliers/{supplier['id']}", headers=manager_h, json={"name": "S", "is_active": False})
    assert client.post(f"{API}/purchases", headers=manager_h, json=base | {"items": [item]}).status_code == 400
    db.expire_all()
    assert db.get(ProductVariant, v["id"]).stock_qty == 0
    assert db.scalar(select(func.count()).select_from(StockMovement)) == 0
