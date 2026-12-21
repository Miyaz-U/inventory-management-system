from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm.exc import StaleDataError

from app.api import (
    admin,
    ai,
    auth,
    catalog,
    dashboard,
    inventory,
    pos,
    purchase_orders,
    purchasing,
    replenishment,
    replenishment_plans,
    reports,
    stores,
    transfers,
)
from app.core.config import get_settings
from app.core.errors import DomainError, domain_error_handler


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="Fashion Retail IMS & POS", version="0.1.0",
                  docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
    app.add_exception_handler(DomainError, domain_error_handler)

    @app.exception_handler(StaleDataError)
    async def stale(_, __):
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=409, content={"detail": {"code": "conflict",
                            "message": "This record was changed by someone else. Please retry."}})
    if s.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=False,
                           allow_methods=["*"], allow_headers=["*"])

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    api = APIRouter(prefix="/api/v1")

    @api.get("/health", tags=["system"])
    def health():
        return {"status": "ok"}

    for r in (auth.router, admin.router, dashboard.router, catalog.router, inventory.router, purchasing.router,
              purchase_orders.router, replenishment.router, replenishment_plans.router, pos.router, reports.router,
              ai.router, stores.router, transfers.router):
        api.include_router(r)
    app.include_router(api)

    dist = Path(s.frontend_dist).resolve()
    if (dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path == "api" or path.startswith("api/"):
                # Unknown API paths stay JSON 404s; the app page is only for browser routes.
                raise HTTPException(404, "Not Found")
            f = dist / path
            return FileResponse(f if path and f.is_file() and dist in f.resolve().parents else dist / "index.html")

    return app


app = create_app()
