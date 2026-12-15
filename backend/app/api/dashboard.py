from fastapi import APIRouter

from app.core.deps import DB, CurrentUser, ManagerUser
from app.schemas.dashboard import DashboardOut
from app.services.demo_data import data_status
from app.services.queries import dashboard

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard", response_model=DashboardOut)
def get_dashboard(_: ManagerUser, db: DB):
    return dashboard(db)


@router.get("/demo-data")
def get_demo_data(_: CurrentUser, db: DB):
    """Whether the store's data is simulated demo data, mixed (demo + real sales) or actual. Read-only."""
    return data_status(db)
