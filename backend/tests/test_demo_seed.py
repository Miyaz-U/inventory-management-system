"""R5: simulated demo data — marker, labels, explicit extended history, real-data protection, no contamination."""

import shutil
import sys
import uuid
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.api import auth as auth_api
from app.core import db as dbmod
from app.main import create_app
from app.models import (
    AuditLog,
    Brand,
    Category,
    FestivalEvent,
    Product,
    ProductVariant,
    Purchase,
    Sale,
    SaleItem,
    StockMovement,
    StoreSettings,
    User,
)
from app.seed import EXTENDED_DAYS, DemoSeedRefused, check_demo_allowed, main, migrate, seed_base, seed_demo
from app.services import replenishment as rp
from app.services.demo_data import data_status, real_sales_count
from app.services.queries import IST, as_utc, local_date, today_local

API = "/api/v1"


def _count(db, model, *where):
    return db.scalar(select(func.count()).select_from(model).where(*where))


def _snapshot(db):
    """Row counts of everything the demo seed writes, to prove a refusal changed nothing."""
    db.expire_all()
    st = db.get(StoreSettings, 1)
    return ({m.__name__: _count(db, m) for m in (User, Product, ProductVariant, Sale, Purchase, StockMovement,
                                                 FestivalEvent, AuditLog)},
            st.demo_data_info if st else None)


def _client(engine):
    Session_ = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override():
        with Session_() as s:
            yield s

    auth_api._attempts.clear()
    app = create_app()
    app.dependency_overrides[dbmod.get_db] = override
    return TestClient(app)


def _h(c, user="manager"):
    r = c.post(f"{API}/auth/login", json={"username": user, "password": "password123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _real_sale(c):
    """A real POS sale (after seeding): the data becomes mixed."""
    h = _h(c, "cashier")
    vid = c.get(f"{API}/variants/search?q=TSH100", headers=h).json()[0]["id"]
    q = c.post(f"{API}/pos/quote", headers=h, json={"lines": [{"variant_id": vid, "quantity": "1"}]}).json()
    r = c.post(f"{API}/pos/checkout", headers=h, json={"lines": [{"variant_id": vid, "quantity": "1"}],
               "payments": [{"method": "cash", "amount": q["total"]}], "idempotency_key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text


# ---------------------------------------------------------------- default 30-day demo


def test_default_demo_is_marked_simulated(db, client, manager_h, cashier_h):
    assert data_status(db)["label"] == "actual"  # nothing seeded yet
    notes = seed_demo(db)
    assert "SIMULATED demo data" in notes[0] and "30 days" in notes[0]
    info = db.get(StoreSettings, 1).demo_data_info
    assert info["simulated"] is True and info["kind"] == "default" and info["days"] == 30
    assert info["label"] == "Simulated demo data" and info["sales"] == _count(db, Sale) > 0
    seeded = as_utc(datetime.fromisoformat(info["seeded_at"]))
    sales = [as_utc(t) for (t,) in db.execute(select(Sale.created_at))]
    assert max(sales) < seeded  # every demo sale is before the marker, so none counts as real
    assert min(local_date(t) for t in sales) >= today_local() - timedelta(days=30)
    assert real_sales_count(db) == 0
    assert _count(db, FestivalEvent) == 0  # the default demo adds no calendar entries
    # every role sees the label; planning and the forecast check report simulated data
    for h in (manager_h, cashier_h):
        assert client.get(f"{API}/demo-data", headers=h).json() == {
            "label": "simulated", "kind": "default", "days": 30, "seeded_at": info["seeded_at"], "real_sales": 0}
    assert client.get(f"{API}/demo-data").status_code == 401
    plan = client.post(f"{API}/replenishment/plans", headers=manager_h).json()["plan"]
    assert plan["summary"]["data"] == "simulated"
    assert {r["data"]["labels"]["data"] for r in plan["recommendations"]} == {"simulated"}
    bt = client.get(f"{API}/replenishment/backtest", headers=manager_h).json()
    assert bt["data"] == "simulated" and bt["data_note"] == rp.SIMULATED_LABEL


def test_demo_timestamps_are_stored_in_utc(db):
    """Demo sales happen 10:00–20:59 shop time; stored as UTC they must fall on the same local day."""
    seed_demo(db)
    for (t,) in db.execute(select(Sale.created_at)):
        local = as_utc(t).astimezone(IST)
        assert 10 <= local.hour <= 20


def test_repeated_seeding_is_a_no_op(db):
    seed_demo(db)
    before = _snapshot(db)
    assert seed_demo(db) == ["Demo data already present (30 days, simulated) — skipped."]
    assert _snapshot(db) == before


def test_real_sale_after_seeding_makes_data_mixed_and_blocks_reseeding(db, engine, client, manager_h):
    seed_demo(db)
    _real_sale(client)
    db.expire_all()
    assert real_sales_count(db) == 1
    assert client.get(f"{API}/demo-data", headers=manager_h).json()["label"] == "mixed"
    plan = client.post(f"{API}/replenishment/plans", headers=manager_h).json()["plan"]
    assert plan["summary"]["data"] == "mixed"
    before = _snapshot(db)
    for extended in (False, True):
        with pytest.raises(DemoSeedRefused, match="1 real sale"):
            seed_demo(db, extended=extended)
    assert _snapshot(db) == before


# ---------------------------------------------------------------- refusals before any change


def test_refuses_store_with_unmarked_sales(db, client, manager_h):
    """A database seeded before R5 (or a real store): sales without the demo marker are real."""
    seed_demo(db)
    db.get(StoreSettings, 1).demo_data_info = None
    db.commit()
    before = _snapshot(db)
    n = _count(db, Sale)
    with pytest.raises(DemoSeedRefused, match=f"{n} real sale"):
        check_demo_allowed(db)
    with pytest.raises(DemoSeedRefused):
        seed_demo(db, extended=True)
    assert _snapshot(db) == before
    assert client.get(f"{API}/demo-data", headers=manager_h).json()["label"] == "actual"


def test_refuses_real_catalogue_without_sales(db):
    b, c = Brand(name="Own brand"), Category(name="Shirts")
    db.add(Product(style_code="OWN1", name="Own shirt", brand=b, category=c, gender="men", unit="pcs",
                   mrp=D(999), selling_price=D(899), cost_price=D(400)))
    db.commit()
    before = _snapshot(db)
    with pytest.raises(DemoSeedRefused, match="catalogue already exists"):
        seed_demo(db)
    assert _snapshot(db) == before


def test_marker_without_time_treats_all_sales_as_real(db):
    seed_demo(db)
    db.get(StoreSettings, 1).demo_data_info = {"simulated": True}
    db.commit()
    assert real_sales_count(db) == _count(db, Sale)
    with pytest.raises(DemoSeedRefused):
        seed_demo(db)


def test_extended_history_needs_an_empty_store(db):
    seed_demo(db)  # default 30 days already present
    before = _snapshot(db)
    with pytest.raises(DemoSeedRefused, match="needs a fresh database"):
        seed_demo(db, extended=True)
    assert _snapshot(db) == before


def test_cli_flags(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["seed", "--extended-history"])
    with pytest.raises(SystemExit) as e:  # parser error before any database work
        main()
    assert e.value.code == 2 and "requires --demo" in capsys.readouterr().err


def test_cli_refuses_without_changes(tmp_path, monkeypatch, capsys):
    url = f"sqlite:///{tmp_path / 'cli.db'}"
    migrate(url)
    eng = dbmod.make_engine(url)
    with Session(eng) as db:
        seed_base(db)
        seed_demo(db)
        db.get(StoreSettings, 1).demo_data_info = None  # now looks like a store with real sales
        db.commit()
        before = _snapshot(db)
    import app.seed as seed_mod
    monkeypatch.setattr(seed_mod, "migrate", lambda: None)
    monkeypatch.setattr(seed_mod, "SessionLocal", sessionmaker(bind=eng))
    monkeypatch.setattr(sys, "argv", ["seed", "--demo", "--extended-history"])
    with pytest.raises(SystemExit) as e:
        main()
    assert e.value.code == 2 and "Nothing was changed" in capsys.readouterr().err
    with Session(eng) as db:
        assert _snapshot(db) == before
    eng.dispose()


# ---------------------------------------------------------------- extended 400-day demo


@pytest.fixture(scope="module")
def extended_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("ext") / "extended.db"
    migrate(f"sqlite:///{path}")
    eng = dbmod.make_engine(f"sqlite:///{path}")
    with Session(eng) as db:
        seed_base(db)
        notes = seed_demo(db, extended=True)
    eng.dispose()
    return path, notes


@pytest.fixture
def ext(extended_db, tmp_path):
    """A private copy of the extended demo database for one test."""
    src, notes = extended_db
    dst = tmp_path / "copy.db"
    shutil.copy(src, dst)
    eng = dbmod.make_engine(f"sqlite:///{dst}")
    with Session(eng, expire_on_commit=False) as db, _client(eng) as c:
        yield db, c, notes
    eng.dispose()


def test_extended_history_is_opt_in(db):
    seed_demo(db)
    assert db.get(StoreSettings, 1).demo_data_info["days"] == 30  # default never produces 400 days


def test_extended_demo_contents_and_labels(ext):
    db, c, notes = ext
    assert "400 days" in notes[0] and "fictional calendar entries marked simulated" in notes[2]
    info = db.get(StoreSettings, 1).demo_data_info
    assert info["kind"] == "extended" and info["days"] == EXTENDED_DAYS == 400 and info["simulated"] is True
    days = {local_date(t) for (t,) in db.execute(select(Sale.created_at))}
    assert min(days) <= today_local() - timedelta(days=390)
    # stock history reconciles, never negative; restocks are labelled simulated purchases
    for v in db.scalars(select(ProductVariant)):
        assert db.scalar(select(func.sum(StockMovement.quantity)).where(StockMovement.variant_id == v.id)) == v.stock_qty
        assert v.stock_qty >= 0
    assert _count(db, Purchase, Purchase.notes == "Restock (simulated demo)") > 40
    # fictional calendar entries: marked simulated, explained, recorded at the start of the history
    fests = db.scalars(select(FestivalEvent)).all()
    assert len(fests) == 3 and all(f.is_simulated and "(simulated)" in f.name and "Fictional" in f.notes for f in fests)
    assert all(f.lineage_id == f.id and local_date(f.recorded_at) <= min(days) for f in fests)
    h = _h(c)
    listed = c.get(f"{API}/festivals?page_size=50", headers=h).json()["items"]
    assert {f["is_simulated"] for f in listed} == {True}
    # simulated entries stay read-only
    f = listed[0]
    body = {k: f[k] for k in ("name", "type", "start_date", "end_date", "states", "category_ids", "prep_days",
                              "notes", "is_active")} | {"expected_change_pct": "10"}
    r = c.put(f"{API}/festivals/{f['id']}", headers=h, json=body)
    assert r.status_code == 400 and "imulated" in r.json()["detail"]["message"]


def test_extended_demo_supports_seasonal_festival_and_backtest_scenarios(ext):
    db, c, _ = ext
    h = _h(c)
    # Controlled scenario, independent of the calendar date: which variants need a reorder depends on the
    # simulated stock on the day the test runs, so empty the best-selling variant in a category of the
    # upcoming fictional festival (seeded at today + 20 days) through the normal stock-out API.
    cats = {cat.id for cat in db.scalars(select(Category).where(Category.name.in_(["Kurtis", "Dresses"])))}
    since = datetime.combine(today_local() - timedelta(days=28), datetime.min.time(), IST)
    sold = (select(SaleItem.variant_id, func.sum(SaleItem.quantity).label("units"))
            .join(Sale, Sale.id == SaleItem.sale_id).join(ProductVariant, ProductVariant.id == SaleItem.variant_id)
            .join(Product, Product.id == ProductVariant.product_id)
            .where(Product.category_id.in_(cats), Sale.created_at >= as_utc(since))
            .group_by(SaleItem.variant_id).order_by(func.sum(SaleItem.quantity).desc(), SaleItem.variant_id))
    vid, units = db.execute(sold).first()
    assert units > 0
    stock = db.get(ProductVariant, vid).stock_qty
    if stock > 0:
        r = c.post(f"{API}/inventory/stock-out", headers=h, json={"variant_id": vid, "quantity": str(stock), "reason": "other",
                                                         "note": "test: force a festival-category reorder"})
        assert r.status_code == 200, r.text
    plan = c.post(f"{API}/replenishment/plans", headers=h).json()["plan"]
    assert plan["summary"]["data"] == "simulated"
    recs = plan["recommendations"]
    rec = next(r for r in recs if r["variant_id"] == vid)
    assert rec["data"]["category_id"] in cats and rec["recommended_qty"] is not None
    # seasonal index from 12+ months of simulated history
    assert rec["data"]["seasonal"]["status"] == "Applied"
    # the upcoming fictional festival is applied only as a simulated, labelled configured assumption (+60 %);
    # its fictional past occurrence is never used as historical evidence
    uplift = rec["data"]["festivals"]
    assert uplift and all(f["festival"].endswith("(simulated)") and f["simulated"]
                          and f["source"] == "configured assumption (simulated demo entry)"
                          and D(str(f["u"])) == D("1.6") and f["evidence"] is None for f in uplift)
    everywhere = [f for r in recs for f in r["data"]["festivals"]]
    assert all(f["simulated"] and f["source"] == "configured assumption (simulated demo entry)"
               for f in everywhere)
    bt = c.get(f"{API}/replenishment/backtest", headers=h).json()
    assert bt["status"] == "ok" and bt["data"] == "simulated" and bt["data_note"] == rp.SIMULATED_LABEL
    assert bt["point_in_time"]["groups"]["all"]["model"]["n"] > 0


def test_simulated_evidence_never_reaches_real_or_mixed_data(ext):
    db, c, _ = ext
    _real_sale(c)
    h = _h(c)
    assert c.get(f"{API}/demo-data", headers=h).json()["label"] == "mixed"
    plan = c.post(f"{API}/replenishment/plans", headers=h).json()["plan"]
    assert plan["summary"]["data"] == "mixed"
    for r in plan["recommendations"]:
        assert r["data"]["labels"]["data"] == "mixed"
        assert not any(f["simulated"] for f in r["data"]["festivals"])  # fictional entries ignored
        assert not any("historical evidence" in (f["source"] or "") for f in r["data"]["festivals"])
    # a forecast for a date before the real sale still sees purely simulated data (point-in-time)
    hist = rp.load_history(db)
    assert hist.data_label(as_utc(datetime.now()) - timedelta(days=30)) == "simulated"
    assert hist.data_label(as_utc(datetime.now()) + timedelta(minutes=1)) == "mixed"
    # the AI assistant reports the same label
    ai = c.post(f"{API}/ai/ask", headers=h, json={"question": "What should I reorder before the next festival?"})
    assert ai.status_code == 200, ai.text
    out = ai.json()
    assert "replenishment" in out["agents"]
    assert "mixed" in str(out["answer"]).lower()
