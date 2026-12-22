from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, or_, select

from app.api.pagination import PageParams, paginate
from app.core.deps import DB, AdminUser, CurrentUser
from app.core.errors import DomainError
from app.core.security import hash_password
from app.models import AuditLog, Store, StoreSettings, User, UserStoreAccess
from app.schemas.auth import AuditOut, SettingsIO, UserCreate, UserOut, UserUpdate
from app.schemas.common import Page
from app.services import audit, stores

router = APIRouter(tags=["admin"])


def get_store_settings(db) -> StoreSettings:
    s = db.get(StoreSettings, 1)
    if s is None:
        s = StoreSettings(id=1)
        db.add(s)
        db.flush()
    return s


STORE_FIELDS = ("store_name", "address", "phone", "gstin", "invoice_prefix", "upi_id", "state_code")


def _check_store_ids(db, role: str, store_ids: list[int] | None, current: list[int] | None = None) -> list[int]:
    """The stores to assign for a role: cashiers exactly one, managers at least one, administrators none."""
    if role == "admin":
        return []
    ids = current if store_ids is None else sorted(set(store_ids))
    if ids is None or (store_ids is None and not ids):
        active = list(db.scalars(select(Store.id).where(Store.is_active.is_(True))))
        if len(active) != 1:
            raise DomainError("Choose the store(s) this user works in", "store_required")
        ids = active
    if not ids:
        raise DomainError("Assign at least one store", "store_required")
    if role == "cashier" and len(ids) != 1:
        raise DomainError("A cashier must be assigned to exactly one store", "cashier_one_store")
    found = set(db.scalars(select(Store.id).where(Store.id.in_(ids))))
    if missing := sorted(set(ids) - found):
        raise DomainError(f"Store(s) not found: {missing}", "store_not_found")
    return ids


def _set_stores(db, user: User, ids: list[int]) -> None:
    """Replace the user's store access through the relationship: rows for stores that stay are kept, new ones are
    added and dropped ones are deleted by the delete-orphan cascade, so the session never holds two objects for one
    (user, store) key."""
    keep = {a.store_id: a for a in user.store_access}
    user.store_access = [keep.get(sid) or UserStoreAccess(user_id=user.id, store_id=sid) for sid in ids]
    db.flush()
    db.expire(user, ["store_access"])


@router.get("/users", response_model=list[UserOut])
def list_users(_: AdminUser, db: DB):
    return db.scalars(select(User).order_by(User.username)).all()


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(body: UserCreate, admin: AdminUser, db: DB):
    if db.scalar(select(User).where(func.lower(User.username) == body.username.lower())):
        raise HTTPException(409, "Username already exists")
    ids = _check_store_ids(db, body.role, body.store_ids)
    user = User(username=body.username, full_name=body.full_name, role=body.role,
                password_hash=hash_password(body.password))
    db.add(user)
    db.flush()
    _set_stores(db, user, ids)
    audit.log(db, admin.id, "create", "user", user.id, username=user.username, role=user.role, store_ids=ids)
    db.commit()
    return user


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserUpdate, admin: AdminUser, db: DB):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    if user.id == admin.id and (body.is_active is False or (body.role and body.role != "admin")):
        raise HTTPException(400, "You cannot deactivate or demote yourself")
    changes = body.model_dump(exclude_unset=True)
    if (pw := changes.pop("password", None)) is not None:
        user.password_hash = hash_password(pw)
    store_ids = changes.pop("store_ids", None)
    role = changes.get("role") or user.role
    if store_ids is not None or role != user.role:
        ids = _check_store_ids(db, role, store_ids, user.store_ids)
        if ids != user.store_ids:
            _set_stores(db, user, ids)
            changes["store_ids"] = ids
    for k, v in changes.items():
        if k != "store_ids":
            setattr(user, k, v)
    audit.log(db, admin.id, "update", "user", user.id, **changes, password_reset=pw is not None)
    db.commit()
    return user


def _settings_out(db, s: StoreSettings) -> dict:
    """Business-wide rules from store_settings; the store details (name, address, GSTIN, UPI, invoice prefix, state)
    from the first store, which this compatibility endpoint edits. Other stores are edited on the Stores page."""
    main = stores.primary_store(db)
    out = {c.name: getattr(s, c.name) for c in StoreSettings.__table__.columns}
    out |= {"store_name": main.name, "address": main.address, "phone": main.phone, "gstin": main.gstin,
            "invoice_prefix": main.invoice_prefix, "upi_id": main.upi_id, "state_code": main.state_code}
    return out


@router.get("/settings", response_model=SettingsIO)
def read_settings(_: CurrentUser, db: DB):
    s = get_store_settings(db)
    out = _settings_out(db, s)
    db.commit()
    return out


@router.put("/settings", response_model=SettingsIO)
def update_settings(body: SettingsIO, admin: AdminUser, db: DB):
    s = get_store_settings(db)
    data = body.model_dump()
    if data["state_code"] is None:  # not sent: keep the stored state
        del data["state_code"]
    main = stores.primary_store(db)
    for k, v in data.items():
        setattr(s, k, v)  # legacy copy of the store fields is kept in step but no longer read
        if k in STORE_FIELDS:
            setattr(main, "name" if k == "store_name" else k, v)
    audit.log(db, admin.id, "update", "settings", 1,
              **{k: v for k, v in body.model_dump(mode="json").items() if k in data})
    db.commit()
    db.refresh(s)
    return _settings_out(db, s)


@router.get("/audit-logs", response_model=Page[AuditOut])
def audit_logs(_: AdminUser, db: DB, p: PageParams = Depends()):
    stmt = select(AuditLog).order_by(AuditLog.id.desc())
    if p.q:
        like = f"%{p.q}%"
        stmt = stmt.where(or_(AuditLog.action.ilike(like), AuditLog.entity.ilike(like)))
    return paginate(db, stmt, p)
