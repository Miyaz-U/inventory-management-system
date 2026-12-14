from typing import Annotated

from fastapi import Query
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session


class PageParams:
    def __init__(
        self,
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=200)] = 25,
        q: Annotated[str | None, Query(max_length=100)] = None,
    ):
        self.page, self.page_size, self.q = page, page_size, (q or "").strip() or None


def paginate(db: Session, stmt: Select, p: PageParams) -> dict:
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = db.scalars(stmt.offset((p.page - 1) * p.page_size).limit(p.page_size)).unique().all()
    return {"items": rows, "total": total, "page": p.page, "page_size": p.page_size}
