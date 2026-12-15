"""Append-only versions for point-in-time data (supplier prices, festival calendar).

A version is valid at time T when recorded_at < T and (superseded_at is NULL or superseded_at >= T).
Edits never change a stored version: the current one is stamped superseded_at and a new version is added with
the same lineage_id and recorded_at equal to that stamp, so there is never a gap or an overlap.
"""

from datetime import datetime

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.models import utcnow


def add_first(db: Session, obj) -> None:
    obj.recorded_at = utcnow()
    db.add(obj)
    db.flush()
    obj.lineage_id = obj.id
    db.flush()


def add_next(db: Session, current, new) -> None:
    """Supersede `current` (must still be the live version) and add `new` to the same lineage."""
    now: datetime = utcnow()
    model = type(current)
    done = db.execute(update(model).where(model.id == current.id, model.superseded_at.is_(None))
                      .values(superseded_at=now).execution_options(synchronize_session="fetch"))
    if done.rowcount != 1:
        raise Conflict("This entry was changed by someone else. Reload it and try again.", "stale_version")
    new.lineage_id = current.lineage_id
    new.recorded_at = now
    db.add(new)
    db.flush()
