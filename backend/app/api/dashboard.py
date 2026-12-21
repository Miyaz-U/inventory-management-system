from fastapi import APIRouter

from app.core.deps import DB, CurrentUser, ManagerUser, StoreScope
from app.schemas.dashboard import DashboardOut
from app.services.demo_data import data_status
from app.services.queries import dashboard

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard", response_model=DashboardOut)
def get_dashboard(_: ManagerUser, scope: StoreScope, db: DB):
    """The active store's figures; administrators can ask for every store combined (?all_stores=true)."""
    return dashboard(db, scope)


@router.get("/demo-data")
def get_demo_data(_: CurrentUser, db: DB):
    """Whether the store's data is simulated demo data, mixed (demo + real sales) or actual. Read-only."""
    return data_status(db)
