from datetime import timedelta
from decimal import Decimal

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import Base, make_engine
from app.models import Payment, ProductVariant, Sale, StockMovement, User
from app.seed import migrate, seed_base, seed_demo
from app.services.queries import day_start_utc, today_local

API = "/api/v1"


def test_migrations_match_models_and_seed_clean_db(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'fresh.db'}"
    monkeypatch.setenv("SEED_ADMIN_PASSWORD", "strongpass1")
    migrate(url)
    eng = make_engine(url)
    with eng.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"render_as_batch": True}), Base.metadata)
    assert diff == []
    with Session(eng) as db:
        notes = seed_base(db)
        assert any("admin" in n for n in notes)
        assert seed_base(db) == []  # idempotent
        assert "variants" in seed_demo(db)[0]
        assert "skipped" in seed_demo(db)[0]  # idempotent
        assert db.scalar(select(func.count()).select_from(User)) == 3
    migrate(url)  # re-running migrations is a no-op
    eng.dispose()


def test_seed_data_is_consistent(db):
    seed_demo(db)
    for v in db.scalars(select(ProductVariant)):
        moved = db.scalar(select(func.sum(StockMovement.quantity)).where(StockMovement.variant_id == v.id))
        assert Decimal(moved) == v.stock_qty >= 0
    for sale in db.scalars(select(Sale)):
        paid = sum(p.amount for p in db.scalars(select(Payment).where(Payment.sale_id == sale.id)))
        assert paid == sale.total
        assert sale.cgst + sale.sgst == sum(i.tax_amount for i in sale.items)
        assert sale.subtotal + sale.round_off == sale.total


def test_dashboard_empty(client, manager_h):
    d = client.get(f"{API}/dashboard", headers=manager_h).json()
    assert d["today"] == {"sales": "0.00", "bills": 0, "items_sold": "0"}
    assert d["stock_value"] == "0.00" and d["low_stock_count"] == 0
    assert len(d["sales_trend"]) == 30 and d["top_products"] == []
    assert [m["method"] for m in d["payment_mix"]] == ["cash", "upi", "card"]


def test_dashboard_with_demo_data(client, manager_h, db):
    seed_demo(db)
    d = client.get(f"{API}/dashboard", headers=manager_h).json()
    today = today_local()
    lo, hi = day_start_utc(today), day_start_utc(today + timedelta(days=1))
    bills_today = db.scalar(select(func.count()).select_from(Sale).where(Sale.created_at >= lo, Sale.created_at < hi))
    assert d["today"]["bills"] == bills_today
    expected_value = sum((v.stock_qty * v.avg_cost for v in db.scalars(select(ProductVariant))), Decimal(0))
    assert Decimal(d["stock_value"]) == expected_value.quantize(Decimal("0.01"))
    month_sales = sum(Decimal(x["net_sales"]) for x in d["sales_trend"])
    assert Decimal(d["last_30_days"]["net_sales"]) == month_sales
    assert sum(Decimal(m["amount"]) for m in d["payment_mix"]) == month_sales
    assert 0 < len(d["top_products"]) <= 5
    qtys = [Decimal(p["quantity"]) for p in d["top_products"]]
    assert qtys == sorted(qtys, reverse=True)
    assert d["active_products"] == 8
