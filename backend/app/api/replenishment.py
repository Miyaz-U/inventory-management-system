"""Replenishment foundation endpoints (R1): planning settings, festival calendar, supplier price lists.
Managers and administrators only. Plans and recommendations arrive in R2."""

from datetime import date

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.api.pagination import PageParams, paginate
from app.core.deps import DB, ManagerUser
from app.core.errors import NotFound
from app.models import FestivalEvent, Supplier, SupplierPrice
from app.schemas.common import Page
from app.schemas.replenishment import (
    STATE_CODES,
    ConfigOut,
    FestivalIn,
    FestivalOut,
    ReplenishmentConfig,
    SupplierPriceIn,
    SupplierPriceOut,
)
from app.services import planning_data as svc

router = APIRouter(tags=["replenishment"])


# ---------- planning settings (Replenishment page, managers + admins) ----------
def _config_out(cfg: ReplenishmentConfig) -> ConfigOut:
    return ConfigOut(config=cfg, defaults=ReplenishmentConfig(), customised=svc.customised_fields(cfg))


@router.get("/replenishment/settings", response_model=ConfigOut)
def read_planning_settings(_: ManagerUser, db: DB):
    cfg = svc.get_config(db)
    db.commit()
    return _config_out(cfg)


@router.put("/replenishment/settings", response_model=ConfigOut)
def update_planning_settings(body: ReplenishmentConfig, user: ManagerUser, db: DB):
    cfg = svc.update_config(db, body, user)
    db.commit()
    return _config_out(cfg)


@router.get("/replenishment/states")
def list_states(_: ManagerUser) -> list[dict]:
    return [{"code": k, "name": v} for k, v in sorted(STATE_CODES.items(), key=lambda kv: kv[1])]


# ---------- festival calendar (versioned; no delete) ----------
@router.get("/festivals", response_model=Page[FestivalOut])
def list_festivals(_: ManagerUser, db: DB, p: PageParams = Depends(), active: bool | None = None,
                   start: date | None = None, end: date | None = None):
    """Current versions only. start/end return entries overlapping that range."""
    stmt = select(FestivalEvent).where(FestivalEvent.superseded_at.is_(None)).order_by(
        FestivalEvent.start_date, FestivalEvent.name)
    if active is not None:
        stmt = stmt.where(FestivalEvent.is_active.is_(active))
    if start:
        stmt = stmt.where(FestivalEvent.end_date >= start)
    if end:
        stmt = stmt.where(FestivalEvent.start_date <= end)
    if p.q:
        stmt = stmt.where(FestivalEvent.name.ilike(f"%{p.q}%"))
    return paginate(db, stmt, p)


@router.get("/festivals/{lineage_id}/history", response_model=list[FestivalOut])
def festival_history(lineage_id: int, _: ManagerUser, db: DB):
    rows = db.scalars(select(FestivalEvent).where(FestivalEvent.lineage_id == lineage_id)
                      .order_by(FestivalEvent.recorded_at, FestivalEvent.id)).all()
    if not rows:
        raise NotFound("Calendar entry not found")
    return rows


@router.post("/festivals", response_model=FestivalOut, status_code=201)
def create_festival(body: FestivalIn, user: ManagerUser, db: DB):
    f = svc.create_festival(db, body, user)
    db.commit()
    db.refresh(f)
    return f


@router.put("/festivals/{version_id}", response_model=FestivalOut)
def update_festival(version_id: int, body: FestivalIn, user: ManagerUser, db: DB):
    """Saves a new version (deactivate with is_active=false). version_id must be the current version."""
    f = svc.update_festival(db, version_id, body, user)
    db.commit()
    db.refresh(f)
    return f


# ---------- supplier price lists (versioned; no delete) ----------
@router.get("/suppliers/{supplier_id}/prices", response_model=Page[SupplierPriceOut])
def list_supplier_prices(supplier_id: int, _: ManagerUser, db: DB, p: PageParams = Depends(),
                         active: bool | None = None, variant_id: int | None = None, product_id: int | None = None):
    if db.get(Supplier, supplier_id) is None:
        raise NotFound("Supplier not found")
    stmt = (select(SupplierPrice).where(SupplierPrice.supplier_id == supplier_id,
                                        SupplierPrice.superseded_at.is_(None))
            .order_by(SupplierPrice.valid_from.desc(), SupplierPrice.id.desc()))
    if active is not None:
        stmt = stmt.where(SupplierPrice.is_active.is_(active))
    if variant_id:
        stmt = stmt.where(SupplierPrice.variant_id == variant_id)
    if product_id:
        stmt = stmt.where(SupplierPrice.product_id == product_id)
    return paginate(db, stmt, p)


@router.post("/suppliers/{supplier_id}/prices", response_model=SupplierPriceOut, status_code=201)
def create_supplier_price(supplier_id: int, body: SupplierPriceIn, user: ManagerUser, db: DB):
    price = svc.create_price(db, supplier_id, body, user)
    db.commit()
    db.refresh(price)
    return price


@router.put("/supplier-prices/{version_id}", response_model=SupplierPriceOut)
def update_supplier_price(version_id: int, body: SupplierPriceIn, user: ManagerUser, db: DB):
    """Saves a new version (deactivate with is_active=false). version_id must be the current version."""
    price = svc.update_price(db, version_id, body, user)
    db.commit()
    db.refresh(price)
    return price


@router.get("/supplier-prices/{lineage_id}/history", response_model=list[SupplierPriceOut])
def supplier_price_history(lineage_id: int, _: ManagerUser, db: DB):
    rows = db.scalars(select(SupplierPrice).where(SupplierPrice.lineage_id == lineage_id)
                      .order_by(SupplierPrice.recorded_at, SupplierPrice.id)).all()
    if not rows:
        raise NotFound("Supplier price not found")
    return rows
