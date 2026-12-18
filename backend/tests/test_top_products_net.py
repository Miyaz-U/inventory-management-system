"""Top products use the same basis as net sales: net units and net revenue, with returns on their processing date.

`store` (from test_ai): Classic Tee 4 × S + 1 × M at ₹699 (₹3,495) and Bomber Jacket 1 × L at ₹3,999, all today.
"""
import uuid
from datetime import timedelta
from decimal import Decimal as D

from sqlalchemy import select

from app.ai import tools as T
from app.models import ReturnItem, Sale, SaleItem, SalesReturn
from app.services import queries
from tests.test_ai import API, ask, store  # noqa: F401  (store is a fixture)


def top(db, by="quantity", days_back=0, window=30):
    end = queries.today_local() - timedelta(days=days_back)
    rows = queries.top_products(db, end - timedelta(days=window - 1), end, limit=10, by=by)
    return {r["name"]: (r["quantity"], r["revenue"]) for r in rows}


def sell(client, h, variant_id, qty, discount=None):
    body = {"lines": [{"variant_id": variant_id, "quantity": qty}], "payments": [{"method": "cash", "amount": "20000"}],
            "idempotency_key": uuid.uuid4().hex}
    if discount:
        body["bill_discount"] = {"type": "amount", "value": discount}
    r = client.post(f"{API}/pos/checkout", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def give_back(client, h, sale, qty, line=0):
    r = client.post(f"{API}/sales/{sale['id']}/returns", headers=h, json={
        "items": [{"sale_item_id": sale["items"][line]["id"], "quantity": qty}], "reason": "Customer return"})
    assert r.status_code == 201, r.text
    return r.json()


def backdate(db, model, row_id, days):
    obj = db.get(model, row_id)
    obj.created_at = obj.created_at - timedelta(days=days)
    db.commit()


def net_sales_30(db):
    return queries.dashboard(db)["last_30_days"]["net_sales"]


BASE = {"Classic Tee": (D("5"), D("3495.00")), "Bomber Jacket": (D("1"), D("3999.00"))}


# 1. full return: a sale and its full return in the window contribute nothing
def test_full_return_leaves_product_units_and_revenue_unchanged(client, manager_h, db, store):  # noqa: F811
    assert top(db) == BASE and net_sales_30(db) == D("7494.00")
    sale = sell(client, manager_h, store["TEE1-BLA-S"], "1")
    assert top(db)["Classic Tee"] == (D("6"), D("4194.00"))
    give_back(client, manager_h, sale, "1")
    assert top(db) == BASE  # the reported bug: revenue stayed +₹699 after a full refund
    # same basis as net sales: with every product listed and no rounding, the products add up to net sales
    assert sum(r for _, r in top(db).values()) == net_sales_30(db) == D("7494.00")


# 2. partial return: the returned share of the line is deducted
def test_partial_return_deducts_returned_units_and_refund(client, manager_h, db, store):  # noqa: F811
    sale = sell(client, manager_h, store["TEE1-BLA-M"], "3")
    ret = give_back(client, manager_h, sale, "1")
    assert ret["refund_total"] == "699.00"
    assert top(db)["Classic Tee"] == (D("7"), D("4893.00"))  # 5 + 3 − 1 units; 3,495 + 2,097 − 699
    assert net_sales_30(db) == D("7494.00") + D("2097.00") - D("699.00")


# 3. partial return with a bill discount: the deduction is the stored line refund, discount share included
def test_partial_return_with_bill_discount_uses_stored_line_refund(client, manager_h, db, store):  # noqa: F811
    sale = sell(client, manager_h, store["TEE1-BLA-M"], "3", discount="100")
    line = db.get(SaleItem, sale["items"][0]["id"])
    assert line.net_amount == D("1997.00")  # 2,097 − 100 bill discount
    give_back(client, manager_h, sale, "1")
    refund = db.scalar(select(ReturnItem.refund_amount).where(ReturnItem.sale_item_id == line.id))
    assert refund == D("665.67")  # one third of the discounted line, not the ₹699 list price
    assert top(db)["Classic Tee"] == (D("7"), D("3495.00") + D("1997.00") - refund)


# 4. two partial returns that complete a line: nothing remains, not even a rounding remainder
def test_two_partial_returns_completing_a_line_leave_nothing(client, manager_h, db, store):  # noqa: F811
    sale = sell(client, manager_h, store["TEE1-BLA-M"], "3", discount="100")
    give_back(client, manager_h, sale, "1")
    give_back(client, manager_h, sale, "2")
    assert db.get(Sale, sale["id"]).status == "returned"
    assert top(db)["Classic Tee"] == BASE["Classic Tee"]


# 5. exchange: the returned product drops, the replacement counts at its new line value
def test_exchange_moves_revenue_to_the_replacement_product(client, manager_h, db, store):  # noqa: F811
    sale = sell(client, manager_h, store["TEE1-BLA-S"], "1")
    before = net_sales_30(db)
    r = client.post(f"{API}/sales/{sale['id']}/exchange", headers=manager_h, json={
        "return_items": [{"sale_item_id": sale["items"][0]["id"], "quantity": "1"}], "reason": "Upgrade",
        "new_lines": [{"variant_id": store["JKT1-BLA-L"], "quantity": "1"}],
        "payments": [{"method": "cash", "amount": "3300"}], "idempotency_key": uuid.uuid4().hex})
    assert r.status_code == 201, r.text
    t = top(db)
    assert t["Classic Tee"] == BASE["Classic Tee"]  # the exchanged tee no longer counts
    assert t["Bomber Jacket"] == (D("2"), D("7998.00"))  # the replacement jacket does
    assert net_sales_30(db) == before + D("3999.00") - D("699.00")
    assert sum(rev for _, rev in t.values()) == net_sales_30(db)


# 6. sale before the window, returned inside it: deducted in the window, like net sales; not listed on its own
def test_return_of_a_sale_from_before_the_window_counts_on_its_return_date(client, manager_h, db, store):  # noqa: F811
    sale = sell(client, manager_h, store["TEE1-BLA-S"], "1")
    give_back(client, manager_h, sale, "1")
    backdate(db, Sale, sale["id"], 40)  # the sale is outside the 30-day window; the return is today
    assert top(db)["Classic Tee"] == (D("4"), D("2796.00"))  # 3,495 − 699 refunded today
    assert net_sales_30(db) == D("7494.00") - D("699.00")
    # a product with only a return in the window is not listed
    jacket = db.scalar(select(SaleItem).where(SaleItem.sku == "JKT1-BLA-L"))
    give_back(client, manager_h, {"id": jacket.sale_id, "items": [{"id": jacket.id}]}, "1")
    backdate(db, Sale, jacket.sale_id, 40)
    assert "Bomber Jacket" not in top(db)


# 7. sale inside the window, returned after it: a window ending before the return still shows the sale
def test_return_after_the_window_does_not_reduce_it(client, manager_h, db, store):  # noqa: F811
    sale = sell(client, manager_h, store["TEE1-BLA-S"], "2")
    ret = give_back(client, manager_h, sale, "1")
    backdate(db, Sale, sale["id"], 20)
    backdate(db, SalesReturn, ret["id"], 5)
    past = top(db, days_back=10, window=30)  # window ends 10 days ago: the sale is in, the return is not
    assert past["Classic Tee"] == (D("2"), D("1398.00"))
    daily = queries.daily_sales(db, queries.today_local() - timedelta(days=39), queries.today_local() - timedelta(days=10))
    assert sum((d["net_sales"] for d in daily), D(0)) == D("1398.00")  # net sales agree for the same window
    assert top(db)["Classic Tee"] == (D("6"), D("4194.00"))  # today's window: 5 + 2 − 1 units


# 8. ranking follows the net figures, by units and by revenue
def test_ranking_updates_after_returns(client, manager_h, db, store):  # noqa: F811
    assert list(top(db, by="revenue")) == ["Bomber Jacket", "Classic Tee"]
    jacket = db.scalar(select(SaleItem).where(SaleItem.sku == "JKT1-BLA-L"))
    give_back(client, manager_h, {"id": jacket.sale_id, "items": [{"id": jacket.id}]}, "1")
    assert list(top(db, by="revenue")) == ["Classic Tee", "Bomber Jacket"]
    assert top(db, by="revenue")["Bomber Jacket"] == (D("0"), D("0.00"))
    assert list(top(db)) == ["Classic Tee", "Bomber Jacket"]
    tee = db.scalar(select(SaleItem).where(SaleItem.sku == "TEE1-BLA-S"))
    give_back(client, manager_h, {"id": tee.sale_id, "items": [{"id": tee.id}]}, "4")  # 5 − 4 = 1 tee unit left
    assert top(db)["Classic Tee"] == (D("1"), D("699.00"))
    assert list(top(db)) == ["Classic Tee", "Bomber Jacket"]  # 1 unit beats 0 units


# 9. the dashboard and the daily sales report return the net figures
def test_dashboard_and_report_return_net_product_figures(client, manager_h, db, store):  # noqa: F811
    sale = sell(client, manager_h, store["TEE1-BLA-S"], "1")
    give_back(client, manager_h, sale, "1")
    d = client.get(f"{API}/dashboard", headers=manager_h).json()
    tee = next(p for p in d["top_products"] if p["name"] == "Classic Tee")
    assert (D(tee["quantity"]), D(tee["revenue"])) == BASE["Classic Tee"]
    # bills and items stay counts of bills issued and items sold (before returns), as before
    assert d["today"]["bills"] == 4 and D(d["today"]["items_sold"]) == D("7")
    assert D(d["today"]["sales"]) == D("7494.00")
    rep = client.get(f"{API}/reports/daily-sales", headers=manager_h).json()
    tee = next(p for p in rep["top_products"] if p["name"] == "Classic Tee")
    assert (D(tee["quantity"]), D(tee["revenue"])) == BASE["Classic Tee"]


# 10. the assistant reports net product revenue and says so
def test_assistant_reports_net_product_revenue(client, manager_h, db, store):  # noqa: F811
    jacket = db.scalar(select(SaleItem).where(SaleItem.sku == "JKT1-BLA-L"))
    give_back(client, manager_h, {"id": jacket.sale_id, "items": [{"id": jacket.id}]}, "1")
    tool = T.run_tool(db, "sales", "top_products", {"days": 30, "by": "revenue"})
    assert tool["revenue_basis"].startswith("net revenue")
    assert tool["products"][0] == {"name": "Classic Tee", "quantity": "5", "revenue": "3495.00"}
    a = ask(client, manager_h, "Which product generated the highest sales revenue in the last 30 days?").json()["answer"]
    assert "Classic Tee (₹3,495 revenue from 5 unit(s) sold)" in a["answer"]
    assert "minus refunds processed in the period" in a["answer"]
    assert "Bomber Jacket (₹3,999" not in a["answer"]
