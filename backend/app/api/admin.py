from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, or_, select

from app.api.pagination import PageParams, paginate
from app.core.deps import DB, AdminUser, CurrentUser
from app.core.security import hash_password
from app.models import AuditLog, StoreSettings, User
from app.schemas.auth import AuditOut, SettingsIO, UserCreate, UserOut, UserUpdate
from app.schemas.common import Page
from app.services import audit

router = APIRouter(tags=["admin"])


def get_store_settings(db) -> StoreSettings:
    s = db.get(StoreSettings, 1)
    if s is None:
        s = StoreSettings(id=1)
        db.add(s)
        db.flush()
    return s


@router.get("/users", response_model=list[UserOut])
def list_users(_: AdminUser, db: DB):
    return db.scalars(select(User).order_by(User.username)).all()


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(body: UserCreate, admin: AdminUser, db: DB):
    if db.scalar(select(User).where(func.lower(User.username) == body.username.lower())):
        raise HTTPException(409, "Username already exists")
    user = User(username=body.username, full_name=body.full_name, role=body.role,
                password_hash=hash_password(body.password))
    db.add(user)
    db.flush()
    audit.log(db, admin.id, "create", "user", user.id, username=user.username, role=user.role)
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
    for k, v in changes.items():
        setattr(user, k, v)
    audit.log(db, admin.id, "update", "user", user.id, **changes, password_reset=pw is not None)
    db.commit()
    return user


@router.get("/settings", response_model=SettingsIO)
def read_settings(_: CurrentUser, db: DB):
    s = get_store_settings(db)
    db.commit()
    return s


@router.put("/settings", response_model=SettingsIO)
def update_settings(body: SettingsIO, admin: AdminUser, db: DB):
    s = get_store_settings(db)
    data = body.model_dump()
    if data["state_code"] is None:  # not sent: keep the stored state
        del data["state_code"]
    for k, v in data.items():
        setattr(s, k, v)
    audit.log(db, admin.id, "update", "settings", 1,
              **{k: v for k, v in body.model_dump(mode="json").items() if k in data})
    db.commit()
    db.refresh(s)
    return s


@router.get("/audit-logs", response_model=Page[AuditOut])
def audit_logs(_: AdminUser, db: DB, p: PageParams = Depends()):
    stmt = select(AuditLog).order_by(AuditLog.id.desc())
    if p.q:
        like = f"%{p.q}%"
        stmt = stmt.where(or_(AuditLog.action.ilike(like), AuditLog.entity.ilike(like)))
    return paginate(db, stmt, p)
