"""Simulated demo data: the marker written by the demo seed and the store-wide data label.

`store_settings.demo_data_info` is set only by `app.seed` when it creates demo data:
    {"simulated": true, "kind": "default" | "extended", "days": 30 | 400, "seeded_at": ISO-8601 UTC,
     "label": "Simulated demo data", ...}
Sales recorded at or after `seeded_at` are real business data. The label is therefore:
    actual    – no demo marker (all data is real)
    simulated – demo marker and no sale since seeding
    mixed     – demo marker and at least one real sale since seeding
This is the same rule the planning engine uses point-in-time (`History.data_label`).
"""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Sale, StoreSettings
from app.services.queries import as_utc

DEMO_LABEL = "Simulated demo data"


def demo_info(db: Session) -> dict | None:
    st = db.get(StoreSettings, 1)
    info = st.demo_data_info if st else None
    return info if info and info.get("simulated") else None


def _seeded_at(info: dict) -> datetime | None:
    s = info.get("seeded_at")
    return as_utc(datetime.fromisoformat(s)) if s else None


def real_sales_count(db: Session) -> int:
    """Sales that are real business data: all sales without a demo marker, else those recorded since seeding."""
    info = demo_info(db)
    if info is None:
        return db.scalar(select(func.count()).select_from(Sale)) or 0
    cut = _seeded_at(info)
    if cut is None:  # marker without a time: cannot tell demo from real, so treat every sale as real
        return db.scalar(select(func.count()).select_from(Sale)) or 0
    return sum(1 for (ts,) in db.execute(select(Sale.created_at)) if as_utc(ts) >= cut)


def data_status(db: Session) -> dict:
    """Store-wide label for the data as it is now (shown on every page while demo data is present)."""
    info = demo_info(db)
    if info is None:
        return {"label": "actual", "kind": None, "days": None, "seeded_at": None, "real_sales": None}
    real = real_sales_count(db)
    return {"label": "mixed" if real else "simulated", "kind": info.get("kind"), "days": info.get("days"),
            "seeded_at": info.get("seeded_at"), "real_sales": real}
