"""Gap-free document numbers allocated inside the caller's transaction."""

from datetime import date

from sqlalchemy.orm import Session

from app.models import Counter


def fiscal_year(d: date) -> str:
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start % 100:02d}{(start + 1) % 100:02d}"


def next_number(db: Session, prefix: str, on: date) -> str:
    fy = fiscal_year(on)
    key = f"{prefix}:{fy}"
    counter = db.get(Counter, key, with_for_update=True)
    if counter is None:
        counter = Counter(name=key, value=0)
        db.add(counter)
    counter.value += 1
    db.flush()
    return f"{prefix}/{fy}/{counter.value:06d}"
