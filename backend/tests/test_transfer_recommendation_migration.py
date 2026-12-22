"""The transfer-recommendation migration (multi-store Phase 3) on an existing database: existing transfer lines keep
their data with no link; the column is nullable and at most one line may name a recommendation; the upgrade is
repeat-safe; downgrade is refused once a transfer was created from a recommendation."""
import pytest
import sqlalchemy as sa

from alembic import command
from tests.test_store_migration import NOW, _q, old_db  # noqa: F401  (old_db is a fixture)

BEFORE, HEAD = "cb96353ea669", "9b3e1d7c4a52"


@pytest.fixture
def tr_db(old_db):  # noqa: F811
    """At the revision before: one draft transfer line of 2 units (between two locations; the link is per line)."""
    cfg, eng = old_db
    command.upgrade(cfg, BEFORE)
    with eng.begin() as c:
        x = lambda sql, **p: c.execute(sa.text(sql), p)  # noqa: E731
        src = c.execute(sa.text("SELECT id FROM stock_locations WHERE code = 'MAIN-STOCK'")).scalar()
        store, transit = c.execute(sa.text("SELECT store_id, (SELECT id FROM stock_locations WHERE type = 'transit')"
                                           " FROM stock_locations WHERE id = :s"), {"s": src}).one()
        x("INSERT INTO stock_locations (id, store_id, code, name, type, is_sales_location, is_receiving_location, "
          "is_active, created_at, updated_at) VALUES (90, :st, 'BACK', 'Backroom', 'backroom', 0, 0, 1, :t, :t)",
          st=store, t=NOW)
        x("INSERT INTO stock_transfers (id, number, from_location_id, to_location_id, transit_location_id, status, "
          "notes, created_by, status_reason, updated_at, version, created_at) "
          "VALUES (1, 'TRF/1', :s, 90, :tr, 'draft', '', 1, '', :t, 1, :t)", s=src, tr=transit, t=NOW)
        x("INSERT INTO stock_transfer_items (id, transfer_id, variant_id, quantity, dispatched_qty, received_qty, "
          "lost_qty) VALUES (1, 1, 1, 2, 0, 0, 0)")
    return cfg, eng


def test_existing_transfer_lines_are_kept_without_a_link(tr_db):
    cfg, eng = tr_db
    command.upgrade(cfg, HEAD)
    assert _q(eng, "SELECT transfer_id, variant_id, quantity, recommendation_id FROM stock_transfer_items") == [
        (1, 1, 2, None)]
    command.upgrade(cfg, HEAD)  # nothing left to do
    with eng.begin() as c:  # many lines without a link are allowed
        c.execute(sa.text("INSERT INTO stock_transfer_items (id, transfer_id, variant_id, quantity, dispatched_qty, "
                          "received_qty, lost_qty) VALUES (2, 1, 2, 1, 0, 0, 0)"))


def test_one_line_per_recommendation_and_downgrade_refused_once_linked(tr_db):
    cfg, eng = tr_db
    command.upgrade(cfg, HEAD)
    command.downgrade(cfg, BEFORE)  # no links yet: allowed, the line is untouched
    assert _q(eng, "SELECT quantity FROM stock_transfer_items") == [(2,)]
    command.upgrade(cfg, HEAD)
    with eng.begin() as c:
        c.execute(sa.text("PRAGMA foreign_keys = OFF"))  # a recommendation row is not needed for the index check
        c.execute(sa.text("UPDATE stock_transfer_items SET recommendation_id = 7"))
    with pytest.raises(sa.exc.IntegrityError):
        with eng.begin() as c:
            c.execute(sa.text("PRAGMA foreign_keys = OFF"))
            c.execute(sa.text("INSERT INTO stock_transfer_items (id, transfer_id, variant_id, quantity, "
                              "dispatched_qty, received_qty, lost_qty, recommendation_id) "
                              "VALUES (3, 1, 2, 1, 0, 0, 0, 7)"))
    with pytest.raises(RuntimeError, match="created from replenishment recommendations"):
        command.downgrade(cfg, BEFORE)
