from fastapi import APIRouter

from app.core.deps import DB, ManagerUser
from app.schemas.dashboard import DashboardOut
from app.services.queries import dashboard

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard", response_model=DashboardOut)
def get_dashboard(_: ManagerUser, db: DB):
    return dashboard(db)
