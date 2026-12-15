"""R1: versioned festival calendar (managers/admins), point-in-time version boundaries."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import or_, select

from app.models import AuditLog, FestivalEvent

API = "/api/v1"


def _fest(client, h, **body):
    data = {"name": "Diwali", "type": "festival", "start_date": "2026-11-08", "end_date": "2026-11-09",
            "states": [], "expected_change_pct": "40", "prep_days": 21} | body
    return client.post(f"{API}/festivals", headers=h, json=data)


def test_create_and_list(client, manager_h, retail):
    r = _fest(client, manager_h, states=["ka", " MH", "KA"], category_ids=[retail["category"]["id"]] * 2,
              notes="Configured assumption")
    assert r.status_code == 201, r.text
    f = r.json()
    assert f["states"] == ["KA", "MH"] and f["category_ids"] == [retail["category"]["id"]]
    assert f["expected_change_pct"] == "40.00" and f["is_simulated"] is False and f["lineage_id"] == f["id"]
    _fest(client, manager_h, name="End of season sale", type="promotion", start_date="2026-12-20",
          end_date="2026-12-31", expected_change_pct=None)
    _fest(client, manager_h, name="Holi", start_date="2026-03-04", end_date="2026-03-04", is_active=False)
    get = lambda qs: client.get(f"{API}/festivals{qs}", headers=manager_h).json()  # noqa: E731
    assert [x["name"] for x in get("")["items"]] == ["Holi", "Diwali", "End of season sale"]
    assert get("?active=true")["total"] == 2
    assert [x["name"] for x in get("?start=2026-11-09&end=2026-12-25")["items"]] == ["Diwali", "End of season sale"]
    assert get("?q=sale")["total"] == 1


@pytest.mark.parametrize("body", [
    {"states": ["XX"]},
    {"end_date": "2026-11-01"},  # before start
    {"end_date": "2027-12-01"},  # longer than 367 days
    {"expected_change_pct": "-91"},
    {"expected_change_pct": "501"},
    {"prep_days": -1},
    {"type": "holiday"},
    {"name": ""},
    {"id": 5},  # unknown field
])
def test_validation(client, manager_h, body):
    assert _fest(client, manager_h, **body).status_code == 422


def test_unknown_category_and_duplicates(client, manager_h):
    assert _fest(client, manager_h, category_ids=[999]).status_code == 404
    assert _fest(client, manager_h).status_code == 201
    assert _fest(client, manager_h, name="DIWALI").status_code == 409  # same name (any case) and start date
    assert _fest(client, manager_h, start_date="2027-10-29", end_date="2027-10-30").status_code == 201


def test_versioning_history_and_deactivation(client, manager_h, admin_h, db):
    first = _fest(client, manager_h).json()
    body = {"name": "Diwali", "start_date": "2026-11-08", "end_date": "2026-11-10", "expected_change_pct": "35"}
    r = client.put(f"{API}/festivals/{first['id']}", headers=admin_h, json=body)
    assert r.status_code == 200
    second = r.json()
    assert second["lineage_id"] == first["lineage_id"] and second["end_date"] == "2026-11-10"
    r = client.put(f"{API}/festivals/{first['id']}", headers=manager_h, json=body)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "stale_version"
    third = client.put(f"{API}/festivals/{second['id']}", headers=manager_h, json=body | {"is_active": False}).json()
    hist = client.get(f"{API}/festivals/{first['lineage_id']}/history", headers=manager_h).json()
    assert [(h["expected_change_pct"], h["is_active"]) for h in hist] == [
        ("40.00", True), ("35.00", True), ("35.00", False)]
    assert client.get(f"{API}/festivals", headers=manager_h).json()["total"] == 1
    actions = db.scalars(select(AuditLog.action).where(AuditLog.entity == "festival_event")
                         .order_by(AuditLog.id)).all()
    assert actions == ["create", "update", "deactivate"]
    assert client.delete(f"{API}/festivals/{third['id']}", headers=manager_h).status_code == 405
    assert client.put(f"{API}/festivals/999", headers=manager_h, json=body).status_code == 404


def test_point_in_time_boundaries(client, manager_h, db):
    """Exactly one version of a lineage is valid at any instant after it was first recorded (and none before):
    valid at T  <=>  recorded_at < T and (superseded_at is NULL or superseded_at >= T)."""
    first = _fest(client, manager_h).json()
    body = {"name": "Diwali", "start_date": "2026-11-08", "end_date": "2026-11-09", "expected_change_pct": "30"}
    second = client.put(f"{API}/festivals/{first['id']}", headers=manager_h, json=body).json()
    v1, v2 = db.get(FestivalEvent, first["id"]), db.get(FestivalEvent, second["id"])
    assert v1.recorded_at < v2.recorded_at == v1.superseded_at

    def valid_at(t):
        return db.scalars(select(FestivalEvent.id).where(
            FestivalEvent.lineage_id == first["lineage_id"], FestivalEvent.recorded_at < t,
            or_(FestivalEvent.superseded_at.is_(None), FestivalEvent.superseded_at >= t))).all()

    us = timedelta(microseconds=1)
    assert valid_at(v1.recorded_at) == []  # not yet known at the instant it was recorded
    assert valid_at(v1.recorded_at + us) == [v1.id]
    assert valid_at(v2.recorded_at) == [v1.id]  # the boundary instant still sees the old version
    assert valid_at(v2.recorded_at + us) == [v2.id]
    assert valid_at(datetime(2100, 1, 1)) == [v2.id]


def test_simulated_entries_are_read_only(client, manager_h, db):
    sim = FestivalEvent(name="Demo festival (simulated)", type="festival", start_date=datetime(2026, 9, 1).date(),
                        end_date=datetime(2026, 9, 2).date(), states=[], category_ids=[], prep_days=0, notes="",
                        is_simulated=True, recorded_at=datetime(2026, 1, 1))
    db.add(sim)
    db.flush()
    sim.lineage_id = sim.id
    db.commit()
    r = client.put(f"{API}/festivals/{sim.id}", headers=manager_h,
                   json={"name": "Real festival", "start_date": "2026-09-01", "end_date": "2026-09-02"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "simulated_entry"
    assert client.get(f"{API}/festivals", headers=manager_h).json()["items"][0]["is_simulated"] is True


def test_calendar_needs_manager(client, cashier_h):
    assert client.get(f"{API}/festivals", headers=cashier_h).status_code == 403
    assert _fest(client, cashier_h).status_code == 403
    assert client.get(f"{API}/festivals/1/history", headers=cashier_h).status_code == 403
