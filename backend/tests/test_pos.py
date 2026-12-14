import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models import Payment, Sale, StockMovement, StoreSettings
from app.services.numbering import fiscal_year
from app.services.queries import today_local

API = "/api/v1"
D = Decimal


def key():
    return uuid.uuid4().hex


@pytest.fixture
def shop(client, manager_h):
    """Two products: a tee at ₹699 (slab GST) and a jacket at ₹3,999 (slab GST), stocked."""
    out = {}
    for code, name, mrp, price, sizes in (("TEE-1", "Classic Tee", "799", "699", ["S", "M"]),
                                          ("JKT-1", "Denim Jacket", "4999", "3999", ["M"])):
        p = client.post(f"{API}/products", headers=manager_h, json={
            "style_code": code, "name": name, "gender": "men", "mrp": mrp, "selling_price": price,
            "cost_price": "300"}).json()
        vs = client.post(f"{API}/products/{p['id']}/variants", headers=manager_h,
                         json={"sizes": sizes, "colors": ["Black"]}).json()
        for v in vs:
            r = client.post(f"{API}/inventory/stock-in", headers=manager_h,
                            json={"variant_id": v["id"], "quantity": "10", "unit_cost": "300"})
            assert r.status_code == 200, r.text
        out[code] = vs
    return out


def tee(shop):
    return shop["TEE-1"][0]["id"]


def jacket(shop):
    return shop["JKT-1"][0]["id"]


def stock(db, vid):
    from app.models import ProductVariant
    db.expire_all()
    return db.get(ProductVariant, vid).stock_qty


def sell(client, h, lines, payments, **extra):
    body = {"lines": lines, "payments": payments, "idempotency_key": key()} | extra
    return client.post(f"{API}/pos/checkout", json=body, headers=h)


# ---------- quote / pricing ----------
def test_quote_gst_slabs_discounts_and_rounding(client, cashier_h, shop):
    r = client.post(f"{API}/pos/quote", headers=cashier_h, json={
        "lines": [{"variant_id": tee(shop), "quantity": "2"}, {"variant_id": jacket(shop), "quantity": "1"}],
        "bill_discount": {"type": "percent", "value": "5"}})
    assert r.status_code == 200, r.text
    q = r.json()
    assert q["errors"] == []
    t, j = q["lines"]
    assert q["subtotal"] == "5397.00" and q["discount_total"] == "269.85"
    # pro-rata bill discount: tee 1398 × 5% = 69.90, jacket 3999 × 5% = 199.95
    assert (t["discount"], t["net_amount"], t["gst_rate"]) == ("69.90", "1328.10", "5.00")
    assert (j["discount"], j["net_amount"], j["gst_rate"]) == ("199.95", "3799.05", "18.00")  # 3799.05 > 2500 → 18%
    assert t["taxable_value"] == "1264.86" and t["tax_amount"] == "63.24"
    assert j["taxable_value"] == "3219.53" and j["tax_amount"] == "579.52"
    assert q["net_total"] == "5127.15" and q["total"] == "5127.00" and q["round_off"] == "-0.15"
    assert D(q["cgst"]) + D(q["sgst"]) == D("642.76")
    assert D(q["taxable_total"]) + D(q["cgst"]) + D(q["sgst"]) == D(q["net_total"])


def test_slab_uses_discounted_unit_price(client, manager_h, shop):
    # a 40% line discount takes the jacket from ₹3,999 to ₹2,399.40 per unit → 5% slab
    q = client.post(f"{API}/pos/quote", headers=manager_h, json={"lines": [
        {"variant_id": jacket(shop), "quantity": "1", "discount": {"type": "percent", "value": "40"}}]}).json()
    assert q["lines"][0]["gst_rate"] == "5.00" and q["lines"][0]["net_amount"] == "2399.40"


def test_product_gst_rate_overrides_slab(client, manager_h, shop):
    pid = client.get(f"{API}/variants/barcode/{shop['TEE-1'][0]['barcode']}", headers=manager_h).json()["product_id"]
    detail = client.get(f"{API}/products/{pid}", headers=manager_h).json()
    body = {k: detail[k] for k in ("name", "gender", "mrp", "selling_price", "cost_price", "unit")}
    r = client.patch(f"{API}/products/{pid}", headers=manager_h, json=body | {"gst_rate": "12"})
    assert r.status_code == 200, r.text
    q = client.post(f"{API}/pos/quote", headers=manager_h,
                    json={"lines": [{"variant_id": tee(shop), "quantity": "1"}]}).json()
    assert q["lines"][0]["gst_rate"] == "12.00"


def test_quote_errors(client, cashier_h, manager_h, shop):
    def q(h, **body):
        return client.post(f"{API}/pos/quote", headers=h, json=body).json()
    over = q(cashier_h, lines=[{"variant_id": tee(shop), "quantity": "1"}],
             bill_discount={"type": "percent", "value": "15"})
    assert any("cashier limit" in e for e in over["errors"])
    assert q(manager_h, lines=[{"variant_id": tee(shop), "quantity": "1"}],
             bill_discount={"type": "percent", "value": "15"})["errors"] == []
    assert any("only 10 in stock" in e for e in q(cashier_h, lines=[{"variant_id": tee(shop), "quantity": "6"},
                                                                    {"variant_id": tee(shop), "quantity": "5"}])["errors"])
    assert any("whole number" in e for e in q(cashier_h, lines=[{"variant_id": tee(shop), "quantity": "1.5"}])["errors"])
    big = q(manager_h, lines=[{"variant_id": tee(shop), "quantity": "1", "discount": {"type": "amount", "value": "900"}}])
    assert any("larger than the line" in e for e in big["errors"])
    assert client.post(f"{API}/pos/quote", headers=cashier_h,
                       json={"lines": [{"variant_id": 9999, "quantity": "1"}]}).status_code == 404
    assert client.post(f"{API}/pos/quote", headers=cashier_h, json={"lines": [], }).status_code == 422
    assert client.post(f"{API}/pos/quote", headers=cashier_h, json={
        "lines": [{"variant_id": tee(shop), "quantity": "1"}],
        "bill_discount": {"type": "percent", "value": "120"}}).status_code == 422


def test_inactive_variant_cannot_be_sold(client, manager_h, shop):
    client.patch(f"{API}/variants/{tee(shop)}", headers=manager_h, json={"is_active": False})
    q = client.post(f"{API}/pos/quote", headers=manager_h, json={"lines": [{"variant_id": tee(shop), "quantity": "1"}]})
    assert any("inactive" in e for e in q.json()["errors"])


# ---------- checkout ----------
def test_checkout_split_payment_invoice_stock_and_audit(client, cashier_h, db, shop):
    r = sell(client, cashier_h, [{"variant_id": tee(shop), "quantity": "2"}, {"variant_id": jacket(shop), "quantity": "1"}],
             [{"method": "card", "amount": "3000", "reference": "AUTH123"},
              {"method": "upi", "amount": "1000", "reference": "UTR9", "confirmed": True},
              {"method": "cash", "amount": "2000"}],
             # frontend-supplied totals are not part of the contract and are rejected outright
             )
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["total"] == "5397.00" and s["change_due"] == "603.00"
    assert s["invoice_no"] == f"INV/{fiscal_year(today_local())}/000001"
    pays = {p["method"]: p["amount"] for p in s["payments"]}
    assert pays == {"card": "3000.00", "upi": "1000.00", "cash": "1397.00"}  # cash recorded net of change
    assert s["cashier_name"] and s["status"] == "completed"
    assert stock(db, tee(shop)) == D("8") and stock(db, jacket(shop)) == D("9")
    mv = db.scalars(select(StockMovement).where(StockMovement.type == "sale")).all()
    assert {m.ref_id for m in mv} == {s["id"]} and sum(m.quantity for m in mv) == D("-3")
    assert all(m.unit_cost == D("300") for m in mv)
    assert sell(client, cashier_h, [{"variant_id": tee(shop), "quantity": "1"}],
                [{"method": "cash", "amount": "699"}]).json()["invoice_no"].endswith("000002")
    log = client.get(f"{API}/audit-logs?q=sale", headers={"Authorization": cashier_h["Authorization"]})
    assert log.status_code == 403  # audit log stays admin-only


def test_client_totals_are_not_accepted(client, cashier_h, shop):
    r = client.post(f"{API}/pos/checkout", headers=cashier_h, json={
        "lines": [{"variant_id": tee(shop), "quantity": "1", "unit_price": "1"}], "total": "1",
        "payments": [{"method": "cash", "amount": "1"}], "idempotency_key": key()})
    assert r.status_code == 422


def test_checkout_is_idempotent(client, cashier_h, manager_h, db, shop):
    body = {"lines": [{"variant_id": tee(shop), "quantity": "1"}], "payments": [{"method": "cash", "amount": "700"}],
            "idempotency_key": key()}
    first = client.post(f"{API}/pos/checkout", json=body, headers=cashier_h)
    again = client.post(f"{API}/pos/checkout", json=body, headers=cashier_h)
    assert first.status_code == 201 and again.status_code == 200
    assert again.headers["X-Idempotent-Replay"] == "true" and again.json()["id"] == first.json()["id"]
    assert db.scalar(select(func.count()).select_from(Sale)) == 1 and stock(db, tee(shop)) == D("9")
    assert client.post(f"{API}/pos/checkout", json=body, headers=manager_h).status_code == 409


def test_checkout_is_atomic_on_failure(client, cashier_h, db, shop):
    # second line is short of stock → nothing is written, invoice number not consumed
    r = sell(client, cashier_h, [{"variant_id": tee(shop), "quantity": "1"}, {"variant_id": jacket(shop), "quantity": "11"}],
             [{"method": "cash", "amount": "50000"}])
    assert r.status_code == 400 and r.json()["detail"]["code"] == "invalid_cart"
    assert stock(db, tee(shop)) == D("10")
    assert db.scalar(select(func.count()).select_from(Sale)) == 0
    assert db.scalar(select(func.count()).select_from(Payment)) == 0
    ok = sell(client, cashier_h, [{"variant_id": tee(shop), "quantity": "1"}], [{"method": "cash", "amount": "699"}])
    assert ok.json()["invoice_no"].endswith("000001")


@pytest.mark.parametrize("payments,code", [
    ([{"method": "cash", "amount": "500"}], "payment_short"),
    ([{"method": "card", "amount": "800"}], "payment_overpaid"),
    ([{"method": "upi", "amount": "699"}], "payment_unconfirmed"),
    ([], "payment_short"),
])
def test_payment_rules(client, cashier_h, shop, payments, code):
    r = sell(client, cashier_h, [{"variant_id": tee(shop), "quantity": "1"}], payments)
    assert r.status_code == 400 and r.json()["detail"]["code"] == code


def test_upi_requires_confirmation_flag_and_records_reference(client, cashier_h, shop):
    r = sell(client, cashier_h, [{"variant_id": tee(shop), "quantity": "1"}],
             [{"method": "upi", "amount": "699", "reference": "412345678901", "confirmed": True}])
    assert r.status_code == 201 and r.json()["payments"][0]["reference"] == "412345678901"


def test_cashier_discount_limit_enforced_at_checkout(client, cashier_h, manager_h, shop):
    lines = [{"variant_id": tee(shop), "quantity": "1", "discount": {"type": "percent", "value": "20"}}]
    assert sell(client, cashier_h, lines, [{"method": "cash", "amount": "700"}]).status_code == 400
    assert sell(client, manager_h, lines, [{"method": "cash", "amount": "700"}]).status_code == 201


def test_discount_policy_is_configurable(client, admin_h, cashier_h, shop):
    s = client.get(f"{API}/settings", headers=admin_h).json()
    r = client.put(f"{API}/settings", headers=admin_h, json=s | {"cashier_max_discount_pct": "25", "upi_id": "store@okbank"})
    assert r.status_code == 200 and r.json()["upi_id"] == "store@okbank"
    lines = [{"variant_id": tee(shop), "quantity": "1", "discount": {"type": "percent", "value": "20"}}]
    assert sell(client, cashier_h, lines, [{"method": "cash", "amount": "700"}]).status_code == 201
    assert client.put(f"{API}/settings", headers=admin_h, json=s | {"upi_id": "not a vpa"}).status_code == 422
    info = client.get(f"{API}/pos/store", headers=cashier_h).json()
    assert info["upi_id"] == "store@okbank" and info["cashier_max_discount_pct"] == "25.00"


# ---------- sales history ----------
def test_sales_list_and_detail(client, cashier_h, shop):
    c = client.post(f"{API}/customers", headers=cashier_h, json={"phone": "9876543210", "name": "Asha Rao"}).json()
    sell(client, cashier_h, [{"variant_id": tee(shop), "quantity": "1"}], [{"method": "cash", "amount": "699"}],
         customer_id=c["id"])
    sell(client, cashier_h, [{"variant_id": jacket(shop), "quantity": "1"}], [{"method": "card", "amount": "3999"}])
    page = client.get(f"{API}/sales", headers=cashier_h).json()
    assert page["total"] == 2 and page["items"][0]["payment_methods"] == ["card"]
    assert client.get(f"{API}/sales?q=98765", headers=cashier_h).json()["items"][0]["customer_name"] == "Asha Rao"
    today = today_local().isoformat()
    assert client.get(f"{API}/sales?start={today}&end={today}", headers=cashier_h).json()["total"] == 2
    old = (today_local() - timedelta(days=3)).isoformat()
    assert client.get(f"{API}/sales?end={old}", headers=cashier_h).json()["total"] == 0
    sid = page["items"][1]["id"]
    d = client.get(f"{API}/sales/{sid}", headers=cashier_h).json()
    assert d["items"][0]["sku"] and d["returns"] == [] and d["customer_phone"] == "9876543210"
    assert client.get(f"{API}/sales/999", headers=cashier_h).status_code == 404
    assert client.post(f"{API}/customers/{c['id']}/sales", headers=cashier_h).status_code == 405
    hist = client.get(f"{API}/customers/{c['id']}/sales", headers=cashier_h).json()
    assert [h["id"] for h in hist] == [sid]
    assert client.get(f"{API}/sales", headers={}).status_code == 401


# ---------- returns / exchanges ----------
def _sale(client, h, shop):
    r = sell(client, h, [{"variant_id": tee(shop), "quantity": "3"}, {"variant_id": jacket(shop), "quantity": "1"}],
             [{"method": "cash", "amount": "6096"}], bill_discount={"type": "amount", "value": "0.50"})
    assert r.status_code == 201, r.text
    return r.json()


def test_partial_then_full_return_reconciles_to_total(client, manager_h, cashier_h, db, shop):
    s = _sale(client, manager_h, shop)
    tee_item = next(i for i in s["items"] if i["variant_id"] == tee(shop))
    jkt_item = next(i for i in s["items"] if i["variant_id"] == jacket(shop))
    assert client.post(f"{API}/sales/{s['id']}/returns", headers=cashier_h, json={
        "items": [{"sale_item_id": tee_item["id"], "quantity": "1"}], "reason": "x"}).status_code == 403
    r = client.post(f"{API}/sales/{s['id']}/returns", headers=manager_h, json={
        "items": [{"sale_item_id": tee_item["id"], "quantity": "1"}], "reason": "Size too small"})
    assert r.status_code == 201, r.text
    first = r.json()
    assert first["number"].startswith("RET/") and first["refund_total"] == "699.00"
    assert stock(db, tee(shop)) == D("8")
    ret_mv = db.scalar(select(StockMovement).where(StockMovement.type == "return"))
    assert ret_mv.unit_cost == D("300") and ret_mv.ref_id == first["id"]
    assert client.post(f"{API}/sales/{s['id']}/returns", headers=manager_h, json={
        "items": [{"sale_item_id": tee_item["id"], "quantity": "3"}], "reason": "x"}).json()["detail"]["code"] == "return_too_many"
    r = client.post(f"{API}/sales/{s['id']}/returns", headers=manager_h, json={
        "items": [{"sale_item_id": tee_item["id"], "quantity": "2"}, {"sale_item_id": jkt_item["id"], "quantity": "1"}],
        "reason": "Changed mind", "refund_method": "upi", "refund_reference": "UTR1"})
    assert r.status_code == 201, r.text
    d = client.get(f"{API}/sales/{s['id']}", headers=manager_h).json()
    assert d["status"] == "returned" and len(d["returns"]) == 2
    assert sum(D(x["refund_total"]) for x in d["returns"]) == D(s["total"])
    out = db.scalars(select(Payment).where(Payment.direction == "out")).all()
    assert sum(p.amount for p in out) == D(s["total"]) and {p.method for p in out} == {"cash", "upi"}
    assert stock(db, tee(shop)) == D("10") and stock(db, jacket(shop)) == D("10")


def test_return_window_and_foreign_item(client, manager_h, db, shop):
    s = _sale(client, manager_h, shop)
    other = _sale(client, manager_h, shop)
    r = client.post(f"{API}/sales/{s['id']}/returns", headers=manager_h, json={
        "items": [{"sale_item_id": other["items"][0]["id"], "quantity": "1"}], "reason": "x"})
    assert r.json()["detail"]["code"] == "invalid_item"
    db.get(StoreSettings, 1).return_window_days = 0
    sale = db.get(Sale, s["id"])
    sale.created_at = sale.created_at - timedelta(days=2)
    db.commit()
    r = client.post(f"{API}/sales/{s['id']}/returns", headers=manager_h, json={
        "items": [{"sale_item_id": s["items"][0]["id"], "quantity": "1"}], "reason": "x"})
    assert r.json()["detail"]["code"] == "return_window"


def test_exchange_with_balance_payable_and_with_refund(client, manager_h, db, shop):
    s = sell(client, manager_h, [{"variant_id": tee(shop), "quantity": "1"}], [{"method": "cash", "amount": "699"}]).json()
    m_tee = shop["TEE-1"][1]["id"]
    # same price swap S → M: no money changes hands
    r = client.post(f"{API}/sales/{s['id']}/exchange", headers=manager_h, json={
        "return_items": [{"sale_item_id": s["items"][0]["id"], "quantity": "1"}], "reason": "Size swap",
        "new_lines": [{"variant_id": m_tee, "quantity": "1"}], "idempotency_key": key()})
    assert r.status_code == 201, r.text
    ex = r.json()
    assert ex["credit_used"] == "699.00" and ex["refund_due"] == "0.00"
    assert [(p["method"], p["amount"]) for p in ex["sale"]["payments"]] == [("exchange", "699.00")]
    assert stock(db, tee(shop)) == D("10") and stock(db, m_tee) == D("9")
    # upgrade the M tee to a jacket: pay the difference, and the call is idempotent
    body = {"return_items": [{"sale_item_id": ex["sale"]["items"][0]["id"], "quantity": "1"}], "reason": "Upgrade",
            "new_lines": [{"variant_id": jacket(shop), "quantity": "1"}],
            "payments": [{"method": "card", "amount": "3300"}], "idempotency_key": key()}
    short = client.post(f"{API}/sales/{ex['sale']['id']}/exchange", headers=manager_h,
                        json=body | {"payments": [{"method": "card", "amount": "100"}]})
    assert short.json()["detail"]["code"] == "payment_short" and stock(db, m_tee) == D("9")
    r = client.post(f"{API}/sales/{ex['sale']['id']}/exchange", headers=manager_h, json=body)
    assert r.status_code == 201, r.text
    up = r.json()
    assert up["credit_used"] == "699.00" and up["sale"]["total"] == "3999.00"
    again = client.post(f"{API}/sales/{ex['sale']['id']}/exchange", headers=manager_h, json=body)
    assert again.status_code == 201 and again.json()["sale"]["id"] == up["sale"]["id"]
    assert db.scalar(select(func.count()).select_from(Sale)) == 3
    # downgrade the jacket to a tee: refund the difference in cash
    r = client.post(f"{API}/sales/{up['sale']['id']}/exchange", headers=manager_h, json={
        "return_items": [{"sale_item_id": up["sale"]["items"][0]["id"], "quantity": "1"}], "reason": "Too warm",
        "new_lines": [{"variant_id": tee(shop), "quantity": "1"}], "refund_method": "cash", "idempotency_key": key()})
    down = r.json()
    assert down["credit_used"] == "699.00" and down["refund_due"] == "3300.00"
    assert down["sales_return"]["refund_method"] == "cash"


# ---------- customers ----------
def test_customer_crud_lookup_and_validation(client, cashier_h, shop):
    r = client.post(f"{API}/customers", headers=cashier_h, json={"phone": "9123456789", "name": " Ravi ", "email": "R@X.IN"})
    assert r.status_code == 201 and r.json()["name"] == "Ravi" and r.json()["email"] == "r@x.in"
    cid = r.json()["id"]
    assert client.post(f"{API}/customers", headers=cashier_h, json={"phone": "9123456789", "name": "Dup"}).status_code == 409
    assert client.post(f"{API}/customers", headers=cashier_h, json={"phone": "12345", "name": "Bad"}).status_code == 422
    assert client.get(f"{API}/customers/lookup?phone=9123456789", headers=cashier_h).json()["id"] == cid
    assert client.get(f"{API}/customers/lookup?phone=9000000000", headers=cashier_h).status_code == 404
    r = client.put(f"{API}/customers/{cid}", headers=cashier_h, json={"phone": "9123456780", "name": "Ravi K"})
    assert r.json()["phone"] == "9123456780"
    sell(client, cashier_h, [{"variant_id": tee(shop), "quantity": "1"}], [{"method": "cash", "amount": "699"}], customer_id=cid)
    lst = client.get(f"{API}/customers?q=ravi", headers=cashier_h).json()
    assert lst["total"] == 1 and lst["items"][0]["visits"] == 1 and lst["items"][0]["total_spent"] == "699.00"
    assert client.get(f"{API}/customers/{cid}", headers=cashier_h).json()["visits"] == 1
    assert sell(client, cashier_h, [{"variant_id": tee(shop), "quantity": "1"}], [{"method": "cash", "amount": "699"}],
                customer_id=999).status_code == 404


# ---------- reports ----------
def test_reports_json_csv_and_roles(client, manager_h, cashier_h, shop):
    s = sell(client, manager_h, [{"variant_id": tee(shop), "quantity": "2"}], [{"method": "upi", "amount": "1398", "confirmed": True}]).json()
    client.post(f"{API}/sales/{s['id']}/returns", headers=manager_h, json={
        "items": [{"sale_item_id": s["items"][0]["id"], "quantity": "1"}], "reason": "x"})
    assert client.get(f"{API}/reports/daily-sales", headers=cashier_h).status_code == 403
    r = client.get(f"{API}/reports/daily-sales", headers=manager_h).json()
    assert len(r["days"]) == 7 and r["totals"]["bills"] == 1
    assert (r["totals"]["sales"], r["totals"]["refunds"], r["totals"]["net_sales"]) == ("1398.00", "699.00", "699.00")
    assert {m["method"]: m["amount"] for m in r["payment_mix"]} == {"cash": "-699.00", "upi": "1398.00", "card": "0.00"}
    csv = client.get(f"{API}/reports/daily-sales?format=csv", headers=manager_h)
    assert csv.headers["content-type"].startswith("text/csv") and csv.text.splitlines()[0] == "date,bills,items,sales,refunds,net_sales"
    bad = client.get(f"{API}/reports/daily-sales?start=2026-02-01&end=2026-01-01", headers=manager_h)
    assert bad.status_code == 400
    inv = client.get(f"{API}/reports/inventory", headers=manager_h).json()
    assert inv["totals"]["variants"] == 3 and inv["totals"]["units"] == "29.000"
    assert inv["totals"]["stock_value"] == "8700.00"
    low = client.get(f"{API}/reports/low-stock", headers=manager_h).json()
    assert low["totals"]["variants"] == 0
    lcsv = client.get(f"{API}/reports/low-stock?format=csv", headers=manager_h).text
    assert lcsv.startswith("sku,barcode,product")
