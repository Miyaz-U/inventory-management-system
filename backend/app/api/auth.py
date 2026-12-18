import time
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.deps import DB, CurrentUser
from app.core.security import create_access_token, hash_password, verify_password
from app.models import User
from app.schemas.auth import ChangePasswordIn, LoginIn, ProfileUpdate, TokenOut, UserOut
from app.services import audit

router = APIRouter(prefix="/auth", tags=["auth"])
_attempts: dict[str, deque] = defaultdict(deque)


def _rate_limit(ip: str) -> None:
    now, window = time.monotonic(), 60
    q = _attempts[ip]
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= get_settings().login_rate_limit_per_minute:
        raise HTTPException(429, "Too many login attempts. Try again in a minute.")
    q.append(now)


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, db: DB):
    ip = request.client.host if request.client else "?"
    user = db.scalar(select(User).where(func.lower(User.username) == body.username.lower()))
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        _rate_limit(ip)
        raise HTTPException(401, "Invalid username or password")
    audit.log(db, user.id, "login", "user", user.id)
    db.commit()
    return {"access_token": create_access_token(user.id, user.role), "user": user}


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser):
    return user


@router.patch("/me", response_model=UserOut)
def update_me(body: ProfileUpdate, user: CurrentUser, db: DB):
    """Edit the signed-in user's own username and/or full name. The user is taken from the token only, so no
    request can reach another account; role and active status are not accepted. The token identifies the user by
    id, so the current session stays valid after a username change."""
    changes = {}
    if body.username is not None and body.username != user.username:
        clash = db.scalar(select(User.id).where(func.lower(User.username) == body.username.lower(), User.id != user.id))
        if clash:
            raise HTTPException(409, "Username already exists")
        changes["username"] = {"from": user.username, "to": body.username}
        user.username = body.username
    if body.full_name is not None and body.full_name != user.full_name:
        changes["full_name"] = {"from": user.full_name, "to": body.full_name}
        user.full_name = body.full_name
    if not changes:
        return user
    audit.log(db, user.id, "update_profile", "user", user.id, **changes)
    try:
        db.commit()
    except IntegrityError:  # a concurrent request took the same username first
        db.rollback()
        raise HTTPException(409, "Username already exists") from None
    db.refresh(user)
    return user


@router.post("/change-password", status_code=204)
def change_password(body: ChangePasswordIn, user: CurrentUser, db: DB):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    audit.log(db, user.id, "change_password", "user", user.id)
    db.commit()
