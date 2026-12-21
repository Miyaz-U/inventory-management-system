"""The stock-transfers migration on an existing multi-store database: one In-transit location per store, nothing else
changed, no duplicates on re-run, downgrade refused once transfers were used, and a clean database."""

import pytest
import sqlalchemy as sa

from alembic import command
from tests.test_store_migration import NOW, _cfg, _q, old_db  # noqa: F401  (old_db is a fixture)

STORES, HEAD = "ab176ee48d06", "fd2544035816"


@pytest.fixture
def stores_db(old_db):  # noqa: F811
    """The old database upgraded to multi-store Phase 1, with a second store whose location already uses code TRANSIT."""
    cfg, eng = old_db
    command.upgrade(cfg, STORES)
    with eng.begin() as c:
        c.execute(sa.text("INSERT INTO stores (id, code, name, address, phone, gstin, upi_id, state_code, "
                          "invoice_prefix, is_active, created_at, updated_at) VALUES (2, 'S2', 'Second', '', '', '', "
                          "'', '', 'S2', 1, :t, :t)"), {"t": NOW})
        c.execute(sa.text("INSERT INTO stock_locations (store_id, code, name, type, is_active, is_sales_location, "
                          "is_receiving_location, created_at, updated_at) VALUES (2, 'TRANSIT', 'Transit bay', "
                          "'other', 1, 1, 1, :t, :t)"), {"t": NOW})
    return cfg, eng


def _snapshot(eng):
    return (_q(eng, "SELECT variant_id, location_id, quantity FROM inventory_balances ORDER BY 1, 2"),
            _q(eng, "SELECT id, variant_id, location_id, type, quantity, balance_after FROM stock_movements"),
            _q(eng, "SELECT id, stock_qty, avg_cost FROM product_variants ORDER BY id"))


def test_upgrade_adds_one_transit_location_per_store_and_changes_nothing_else(stores_db):
    cfg, eng = stores_db
    before = _snapshot(eng)
    command.upgrade(cfg, HEAD)
    assert _q(eng, "SELECT store_id, code, name, is_active, is_sales_location, is_receiving_location "
                   "FROM stock_locations WHERE type = 'transit' ORDER BY store_id") == [
        (1, "TRANSIT", "In transit", 1, 0, 0), (2, "TRANSIT-SYS", "In transit", 1, 0, 0)]
    assert _snapshot(eng) == before
    for t in ("stock_transfers", "stock_transfer_items", "stock_transfer_receipts"):
        assert _q(eng, f"SELECT COUNT(*) FROM {t}") == [(0,)]


def test_new_types_are_accepted_and_a_second_transit_location_is_refused(stores_db):
    cfg, eng = stores_db
    command.upgrade(cfg, HEAD)
    with eng.begin() as c:
        c.execute(sa.text("INSERT INTO stock_movements (variant_id, location_id, type, quantity, balance_after, "
                          "unit_cost, reason, created_at) VALUES (1, 1, 'transfer_out', -1, 6, 400, '', :t)"),
                  {"t": NOW})
    with pytest.raises(sa.exc.IntegrityError), eng.begin() as c:
        c.execute(sa.text("INSERT INTO stock_locations (store_id, code, name, type, is_active, is_sales_location, "
                          "is_receiving_location, created_at, updated_at) VALUES (1, 'T2', 'T2', 'transit', 1, 0, 0, "
                          ":t, :t)"), {"t": NOW})


def test_downgrade_and_upgrade_again_creates_no_duplicates(stores_db):
    cfg, eng = stores_db
    before = _snapshot(eng)
    command.upgrade(cfg, HEAD)
    command.downgrade(cfg, STORES)
    tables = {r[0] for r in _q(eng, "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert not {"stock_transfers", "stock_transfer_items", "stock_transfer_receipts"} & tables
    assert _q(eng, "SELECT COUNT(*) FROM stock_locations WHERE type = 'transit'") == [(0,)]
    assert _snapshot(eng) == before
    command.upgrade(cfg, HEAD)
    assert _q(eng, "SELECT COUNT(*) FROM stock_locations WHERE type = 'transit'") == [(2,)]


def test_downgrade_is_refused_once_transfers_were_used(stores_db):
    cfg, eng = stores_db
    command.upgrade(cfg, HEAD)
    with eng.begin() as c:
        c.execute(sa.text("INSERT INTO stock_movements (variant_id, location_id, type, quantity, balance_after, "
                          "unit_cost, reason, created_at) VALUES (1, 1, 'transfer_out', -1, 6, 400, '', :t)"),
                  {"t": NOW})
    with pytest.raises(RuntimeError, match="Stock transfers have been used"):
        command.downgrade(cfg, STORES)


def test_clean_database_upgrades_with_a_transit_location_for_the_default_store(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'clean.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    from app.core.config import get_settings
    get_settings.cache_clear()
    try:
        command.upgrade(_cfg(url), "head")
        eng = sa.create_engine(url)
        assert _q(eng, "SELECT s.code, l.code, l.type FROM stock_locations l JOIN stores s ON s.id = l.store_id "
                       "ORDER BY l.id") == [("MAIN", "MAIN-STOCK", "retail_floor"), ("MAIN", "TRANSIT", "transit")]
        eng.dispose()
    finally:
        get_settings.cache_clear()
