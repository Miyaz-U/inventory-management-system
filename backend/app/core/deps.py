from collections.abc import Callable
from typing import Annotated

import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import decode_token
from app.models import Store, User

bearer = HTTPBearer(auto_error=False)
DB = Annotated[Session, Depends(get_db)]


def get_current_user(
    db: DB, creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> User:
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated", {"WWW-Authenticate": "Bearer"})
    if creds is None:
        raise unauthorized
    try:
        payload = decode_token(creds.credentials)
        user = db.get(User, int(payload["sub"]))
    except (jwt.PyJWTError, KeyError, ValueError):
        raise unauthorized from None
    if user is None or not user.is_active:
        raise unauthorized
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: str) -> Callable[[User], User]:
    def checker(user: CurrentUser) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission for this action")
        return user

    return checker


AdminUser = Annotated[User, Depends(require_roles("admin"))]
ManagerUser = Annotated[User, Depends(require_roles("admin", "manager"))]


def get_active_store(
    db: DB, user: CurrentUser, x_store_id: Annotated[int | None, Header(alias="X-Store-Id")] = None
) -> Store:
    """The store this request acts on: the X-Store-Id header (checked against the user's store access), or the
    user's only accessible active store when the header is absent."""
    from app.services.stores import resolve_store  # avoid an import cycle with services
    return resolve_store(db, user, x_store_id)


ActiveStore = Annotated[Store, Depends(get_active_store)]


def get_store_scope(
    db: DB, user: CurrentUser, x_store_id: Annotated[int | None, Header(alias="X-Store-Id")] = None,
    all_stores: bool = False,
) -> int | None:
    """For read-only figures: the active store's id, or None for the combined view over every store, which only
    administrators may ask for (?all_stores=true)."""
    if all_stores:
        if user.role != "admin":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only administrators can view all stores combined")
        return None
    from app.services.stores import resolve_store
    return resolve_store(db, user, x_store_id).id


StoreScope = Annotated[int | None, Depends(get_store_scope)]
