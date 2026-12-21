"""The stores/stock-locations migration on an existing database: quantities and history unchanged, no duplicates on
re-run, a working downgrade, and a clean database."""

from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command

BACKEND = Path(__file__).resolve().parents[1]
BEFORE, HEAD = "71df9dd56d44", "ab176ee48d06"
NOW = "2026-12-01 10:00:00.000000"


def _cfg(url: str) -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


@pytest.fixture
def old_db(tmp_path, monkeypatch):
    """A database at the revision before stores, holding settings, users, two variants, movements and a sale."""
    url = f"sqlite:///{tmp_path / 'old.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    from app.core.config import get_settings
    get_settings.cache_clear()
    cfg = _cfg(url)
    command.upgrade(cfg, BEFORE)
    eng = sa.create_engine(url)
    with eng.begin() as c:
        x = lambda sql, **p: c.execute(sa.text(sql), p)  # noqa: E731
        x("INSERT INTO store_settings (id, store_name, address, phone, gstin, invoice_prefix, gst_slab_threshold, "
          "gst_rate_low, gst_rate_high, cashier_max_discount_pct, return_window_days, default_reorder_level, "
          "upi_id, state_code) VALUES (1, 'Old Shop', '1 Main Rd', '99', '', 'OLD', 2500, 5, 18, 10, 7, 5, "
          "'old@upi', 'KA')")
        for i, (u, role) in enumerate((("admin", "admin"), ("mgr", "manager"), ("cash", "cashier")), 1):
            x("INSERT INTO users (id, username, full_name, password_hash, role, is_active, created_at) "
              "VALUES (:i, :u, :u, 'x', :r, 1, :t)", i=i, u=u, r=role, t=NOW)
        x("INSERT INTO products (id, style_code, name, gender, unit, description, mrp, selling_price, cost_price, "
          "is_active, created_at) VALUES (1, 'S1', 'Shirt', 'men', 'pcs', '', 999, 899, 400, 1, :t)", t=NOW)
        for vid, sku, q in ((1, "S1-A", 7), (2, "S1-B", 0)):
            x("INSERT INTO product_variants (id, product_id, size, color, sku, barcode, avg_cost, stock_qty, "
              "reorder_level, is_active, version, created_at) VALUES (:v, 1, 'M', :s, :s, :b, 400, :q, 5, 1, 1, "
              ":t)", v=vid, s=sku, b=f"89000000000{vid}", q=q, t=NOW)
        x("INSERT INTO stock_movements (variant_id, type, quantity, balance_after, unit_cost, reason, created_at) "
          "VALUES (1, 'stock_in', 8, 8, 400, '', :t)", t=NOW)
        x("INSERT INTO stock_movements (variant_id, type, quantity, balance_after, unit_cost, reason, created_at) "
          "VALUES (1, 'sale', -1, 7, 400, '', :t)", t=NOW)
        x("INSERT INTO sales (id, invoice_no, cashier_id, subtotal, discount_total, taxable_total, cgst, sgst, "
          "round_off, total, status, idempotency_key, created_at) VALUES (1, 'OLD/1', 3, 899, 0, 856, 21, 22, 0, "
          "899, 'completed', 'k1', :t)", t=NOW)
    yield cfg, eng
    eng.dispose()
    get_settings.cache_clear()


def _q(eng, sql):
    with eng.connect() as c:
        return c.execute(sa.text(sql)).all()


def test_upgrade_moves_existing_data_without_changing_quantities(old_db):
    cfg, eng = old_db
    command.upgrade(cfg, HEAD)
    assert _q(eng, "SELECT code, name, address, upi_id, state_code, invoice_prefix FROM stores") == [
        ("MAIN", "Old Shop", "1 Main Rd", "old@upi", "KA", "OLD")]
    assert _q(eng, "SELECT code, is_sales_location, is_receiving_location FROM stock_locations") == [
        ("MAIN-STOCK", 1, 1)]
    assert sorted(_q(eng, "SELECT variant_id, quantity FROM inventory_balances")) == [(1, 7), (2, 0)]
    assert _q(eng, "SELECT stock_qty FROM product_variants ORDER BY id") == [(7,), (0,)]
    loc = _q(eng, "SELECT id FROM stock_locations")[0][0]
    assert _q(eng, "SELECT COUNT(*), MIN(location_id), MAX(location_id) FROM stock_movements") == [(2, loc, loc)]
    assert _q(eng, "SELECT balance_after FROM stock_movements ORDER BY id") == [(8,), (7,)]
    assert _q(eng, "SELECT location_id FROM sales") == [(loc,)]
    # non-admin users get the store; administrators need no row
    assert sorted(_q(eng, "SELECT u.username FROM user_store_access a JOIN users u ON u.id = a.user_id")) == [
        ("cash",), ("mgr",)]


def test_downgrade_restores_the_single_store_schema_and_upgrade_again_creates_no_duplicates(old_db):
    cfg, eng = old_db
    command.upgrade(cfg, HEAD)
    command.downgrade(cfg, BEFORE)
    tables = {r[0] for r in _q(eng, "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert not {"stores", "stock_locations", "inventory_balances", "user_store_access"} & tables
    assert _q(eng, "SELECT stock_qty FROM product_variants ORDER BY id") == [(7,), (0,)]
    assert _q(eng, "SELECT COUNT(*) FROM stock_movements") == [(2,)]
    command.upgrade(cfg, HEAD)
    assert _q(eng, "SELECT COUNT(*) FROM stores") == [(1,)]
    assert _q(eng, "SELECT COUNT(*) FROM stock_locations") == [(1,)]
    assert _q(eng, "SELECT COUNT(*) FROM inventory_balances") == [(2,)]


def test_downgrade_is_refused_once_a_second_location_exists(old_db):
    cfg, eng = old_db
    command.upgrade(cfg, HEAD)
    with eng.begin() as c:
        c.execute(sa.text("INSERT INTO stock_locations (store_id, code, name, type, is_active, is_sales_location, "
                          "is_receiving_location, created_at, updated_at) VALUES (1, 'BACK', 'Back', 'backroom', 1, "
                          "0, 0, :t, :t)"), {"t": NOW})
    with pytest.raises(RuntimeError, match="more than one"):
        command.downgrade(cfg, BEFORE)


def test_clean_database_upgrades_and_gets_the_default_store(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'clean.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    from app.core.config import get_settings
    get_settings.cache_clear()
    try:
        command.upgrade(_cfg(url), HEAD)
        eng = sa.create_engine(url)
        assert _q(eng, "SELECT code, invoice_prefix FROM stores") == [("MAIN", "INV")]
        assert _q(eng, "SELECT COUNT(*) FROM inventory_balances") == [(0,)]
        eng.dispose()
    finally:
        get_settings.cache_clear()
