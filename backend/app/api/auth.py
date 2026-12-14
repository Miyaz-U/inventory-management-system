import time
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.deps import DB, CurrentUser
from app.core.security import create_access_token, hash_password, verify_password
from app.models import User
from app.schemas.auth import ChangePasswordIn, LoginIn, TokenOut, UserOut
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


@router.post("/change-password", status_code=204)
def change_password(body: ChangePasswordIn, user: CurrentUser, db: DB):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    audit.log(db, user.id, "change_password", "user", user.id)
    db.commit()
