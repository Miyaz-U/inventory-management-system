"""R1: replenishment planning settings, store state (admin-only) and the R1 migration round trip."""

from decimal import Decimal

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from annotated_types import Ge, Gt, Le, Lt
from sqlalchemy import inspect, text

from alembic import command
from app.core.db import make_engine
from app.models import AuditLog, StoreSettings
from app.schemas.replenishment import STATE_CODES, ReplenishmentConfig
from app.seed import BACKEND_DIR, migrate

API = "/api/v1"
URL = f"{API}/replenishment/settings"

# The approved plan's initial values (§6.9); a change here must be a deliberate plan change.
PLAN_DEFAULTS = {
    "recent_days": 28, "long_days": 90, "recent_weight": Decimal("0.6"), "min_history_days": 14,
    "trend_min": Decimal("0.7"), "trend_max": Decimal("1.3"), "seasonal_min": Decimal("0.5"),
    "seasonal_max": Decimal("2.0"), "evidence_units": 10, "review_days": 14, "safety_days": 7,
    "lookahead_days": 60, "default_lead_time_days": 14, "price_max_age_days": 180, "min_on_time_orders": 3,
    "partial_day_weight": Decimal("0.5"), "spike_mad_k": Decimal("3.5"), "spike_min_multiple": Decimal("3.0"),
    "spike_min_units": 5, "spike_persist_days": 3, "spike_persist_window": 7, "spike_lookback_days": 56,
    "spike_min_lookback_days": 28, "seasonal_min_valid_months": 10, "seasonal_min_month_days": 15,
    "falling_threshold": Decimal("0.8"), "dead_stock_days": 90, "urgency_high_days": 7,
}


def test_defaults_match_the_approved_plan(client, manager_h):
    cfg = ReplenishmentConfig()
    for k, v in PLAN_DEFAULTS.items():
        assert getattr(cfg, k) == v, k
    r = client.get(URL, headers=manager_h).json()
    assert r["config"] == r["defaults"] and r["customised"] == []


def test_update_marks_customised_fields_and_audits(client, manager_h, admin_h, db):
    cfg = client.get(URL, headers=manager_h).json()["config"]
    r = client.put(URL, headers=manager_h, json=cfg | {"review_days": 21, "safety_days": 10})
    assert r.status_code == 200, r.text
    assert r.json()["config"]["review_days"] == 21 and sorted(r.json()["customised"]) == ["review_days",
                                                                                        "safety_days"]
    log = db.query(AuditLog).filter_by(entity="replenishment_settings").one()
    assert log.details["changed"]["review_days"] == {"from": "14", "to": "21"}
    # Partial bodies fall back to defaults for omitted fields (the page always sends the full set).
    r = client.put(URL, headers=admin_h, json={"lookahead_days": 90})
    assert r.json()["customised"] == ["lookahead_days"] and r.json()["config"]["review_days"] == 14


@pytest.mark.parametrize("change", [
    {"recent_days": 90},  # not shorter than long_days
    {"min_history_days": 100, "long_days": 95},
    {"spike_persist_days": 8},
    {"spike_min_lookback_days": 60},
    {"lookahead_days": 10},  # below review_days
    {"urgency_high_days": 15},
    {"unknown_setting": 1},
])
def test_cross_field_rules(client, manager_h, change):
    assert client.put(URL, headers=manager_h, json=change).status_code == 422


def _bounds(field):
    out = []
    for m in field.metadata:
        if isinstance(m, Ge):
            out.append(("below", m.ge))
        elif isinstance(m, Gt):
            out.append(("at", m.gt))
        elif isinstance(m, Le):
            out.append(("above", m.le))
        elif isinstance(m, Lt):
            out.append(("at", m.lt))
    return out


@pytest.mark.parametrize("name", list(ReplenishmentConfig.model_fields))
def test_every_setting_has_enforced_bounds(name):
    """Every configurable constant is bounded and an out-of-range value is rejected."""
    field = ReplenishmentConfig.model_fields[name]
    bounds = _bounds(field)
    assert len(bounds) == 2, f"{name} needs a lower and an upper bound"
    step = 1 if field.annotation is int else Decimal("0.01")
    for kind, b in bounds:
        bad = b - step if kind == "below" else b + step if kind == "above" else b
        with pytest.raises(ValueError):
            ReplenishmentConfig(**{name: bad})


def test_unknown_stored_keys_are_ignored(client, manager_h, db):
    db.get(StoreSettings, 1).replenishment_config = {"review_days": 20, "retired_setting": 5}
    db.commit()
    r = client.get(URL, headers=manager_h).json()
    assert r["config"]["review_days"] == 20 and "retired_setting" not in r["config"]


def test_settings_need_manager(client, cashier_h):
    assert client.get(URL, headers=cashier_h).status_code == 403
    assert client.put(URL, headers=cashier_h, json={}).status_code == 403
    assert client.get(f"{API}/replenishment/states", headers=cashier_h).status_code == 403


def test_store_state_is_admin_only(client, admin_h, manager_h):
    states = client.get(f"{API}/replenishment/states", headers=manager_h).json()
    assert len(states) == 36 and {"code": "KA", "name": "Karnataka"} in states
    s = client.get(f"{API}/settings", headers=admin_h).json()
    assert s["state_code"] == ""
    r = client.put(f"{API}/settings", headers=admin_h, json=s | {"state_code": "ka"})
    assert r.status_code == 200 and r.json()["state_code"] == "KA"
    assert client.put(f"{API}/settings", headers=admin_h, json=s | {"state_code": "ZZ"}).status_code == 422
    # Omitting the field (older clients) keeps the stored value; "" clears it.
    without = {k: v for k, v in s.items() if k != "state_code"}
    assert client.put(f"{API}/settings", headers=admin_h, json=without).json()["state_code"] == "KA"
    assert client.put(f"{API}/settings", headers=manager_h, json=s | {"state_code": "MH"}).status_code == 403
    assert client.put(f"{API}/settings", headers=admin_h, json=s | {"state_code": ""}).json()["state_code"] == ""
    assert set(STATE_CODES) >= {"KA", "MH", "TN", "DL"}


def test_r1_migration_downgrade_and_upgrade_preserve_data(tmp_path):
    url = f"sqlite:///{tmp_path / 'mig.db'}"
    migrate(url)
    eng = make_engine(url)
    with eng.begin() as c:
        c.execute(text("INSERT INTO suppliers (name, phone, email, gstin, address, is_active, lead_time_days, "
                       "order_charge, created_at) VALUES ('Old Mill', '', '', '', '', 1, 9, 100, CURRENT_TIMESTAMP)"))
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.downgrade(cfg, "b64eed23dfca")
    insp = inspect(eng)
    assert "purchase_orders" not in insp.get_table_names()
    assert "lead_time_days" not in {c["name"] for c in insp.get_columns("suppliers")}
    with eng.connect() as c:
        assert c.execute(text("SELECT name FROM suppliers")).scalar() == "Old Mill"
    command.upgrade(cfg, "head")
    insp = inspect(eng)
    for t in ("supplier_prices", "festival_events", "purchase_orders", "purchase_order_items",
              "purchase_order_receipts", "spike_day_classifications", "replenishment_plans",
              "replenishment_recommendations"):
        assert t in insp.get_table_names(), t
    with eng.connect() as c:
        assert c.execute(text("SELECT name, lead_time_days FROM suppliers")).one() == ("Old Mill", None)
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == ScriptDirectory.from_config(cfg).get_current_head()
    with eng.begin() as c, pytest.raises(Exception, match="CHECK"):
        c.execute(text("UPDATE suppliers SET lead_time_days = 999"))
    eng.dispose()
