from sqlalchemy.orm import Session

from app.models import AuditLog


def log(db: Session, user_id: int | None, action: str, entity: str, entity_id: int | None = None, **details) -> None:
    """Append an audit record in the caller's transaction."""
    plain = (int, float, str, bool, type(None), list, dict)
    clean = {k: (v if isinstance(v, plain) else str(v)) for k, v in details.items()}
    db.add(AuditLog(user_id=user_id, action=action, entity=entity, entity_id=entity_id, details=clean))
