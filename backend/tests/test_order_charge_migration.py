"""The order-charge migration on an existing database: existing purchase orders and purchases get a zero charge and
keep their totals; the upgrade is repeat-safe; downgrade is refused once a charge was recorded; clean database works."""
import pytest
import sqlalchemy as sa

from alembic import command
from tests.test_store_migration import NOW, _q, old_db  # noqa: F401  (old_db is a fixture)

BEFORE, HEAD = "fd2544035816", "cb96353ea669"


@pytest.fixture
def po_db(old_db):  # noqa: F811
    cfg, eng = old_db
    command.upgrade(cfg, BEFORE)
    with eng.begin() as c:
        x = lambda sql, **p: c.execute(sa.text(sql), p)  # noqa: E731
        loc = c.execute(sa.text("SELECT id FROM stock_locations WHERE code = 'MAIN-STOCK'")).scalar()
        x("INSERT INTO suppliers (id, name, phone, email, address, gstin, is_active, created_at) "
          "VALUES (1, 'Sup', '', '', '', '', 1, :t)", t=NOW)
        x("INSERT INTO purchases (id, number, supplier_id, supplier_invoice_no, purchase_date, total, notes, user_id, "
          "location_id, created_at) VALUES (1, 'PUR/1', 1, '', '2026-12-01', 1234.50, '', 1, :l, :t)", l=loc, t=NOW)
        x("INSERT INTO purchase_orders (id, number, supplier_id, location_id, status, notes, total, created_by, "
          "status_reason, updated_at, version, created_at) VALUES (1, 'PO/1', 1, :l, 'draft', '', 999.99, 1, '', :t, 1, "
          ":t)", l=loc, t=NOW)
    return cfg, eng


def test_existing_orders_and_purchases_keep_their_totals_with_a_zero_charge(po_db):
    cfg, eng = po_db
    command.upgrade(cfg, HEAD)
    assert _q(eng, "SELECT total, order_charge FROM purchase_orders") == [(999.99, 0)]
    assert _q(eng, "SELECT total, order_charge FROM purchases") == [(1234.5, 0)]
    command.upgrade(cfg, HEAD)  # nothing left to do
    with pytest.raises(sa.exc.IntegrityError):
        with eng.begin() as c:
            c.execute(sa.text("UPDATE purchases SET order_charge = -1"))


def test_downgrade_is_refused_once_a_charge_was_recorded(po_db):
    cfg, eng = po_db
    command.upgrade(cfg, HEAD)
    command.downgrade(cfg, BEFORE)  # no charges yet: allowed, totals untouched
    assert _q(eng, "SELECT total FROM purchase_orders") == [(999.99,)]
    command.upgrade(cfg, HEAD)
    with eng.begin() as c:
        c.execute(sa.text("UPDATE purchase_orders SET order_charge = 50, total = total + 50"))
    with pytest.raises(RuntimeError, match="Order charges have been recorded"):
        command.downgrade(cfg, BEFORE)
