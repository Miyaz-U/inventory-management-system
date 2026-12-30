"""AI assistant API: read-only answers from the supervisor + specialist agents (incl. Stock Replenishment)."""

from datetime import datetime
from functools import lru_cache
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import select

from app.ai import service
from app.ai.evidence import public
from app.ai.llm import make_llm
from app.ai.schemas import AIAnswer
from app.ai.tools import AGENT_TOOLS, agent_tools
from app.ai.unified.registry import all_tools
from app.core.config import get_settings
from app.core.deps import DB, ActiveStore, ManagerUser
from app.models import AIRun
from app.schemas.common import ORM, In

router = APIRouter(prefix="/ai", tags=["ai"])


@lru_cache
def _provider():
    return make_llm(get_settings())


def get_llm():
    """Dependency (overridden in tests with a fake model). Returns (model | None, note)."""
    return _provider()


LLM = Annotated[tuple, Depends(get_llm)]


class AskIn(In):
    question: str = Field(min_length=1, max_length=2000)


class RunOut(ORM):
    id: int
    question: str
    mode: str
    agents: list[str]
    status: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    created_at: datetime


class AskOut(RunOut):
    answer: AIAnswer
    trace: list[dict[str, Any]]


@router.get("/status")
def status(user: ManagerUser, db: DB, llm: LLM):
    s = get_settings()
    model, note = llm
    return {
        "provider": s.llm_provider, "model": s.llm_model if model else None,
        "mode": "llm" if model else "deterministic", "note": note,
        "engine": s.ai_engine,
        **({"agents": {"assistant": "Trendz AI Assistant"}, "tools": {"assistant": all_tools()}}
           if s.ai_engine == "unified" else
           {"agents": {"supervisor": "Retail Supervisor Agent", "inventory": "Inventory Intelligence Agent",
                       "sales": "Sales Intelligence Agent", "replenishment": "Stock Replenishment Agent"},
            "tools": {a: sorted(agent_tools(a)) for a in AGENT_TOOLS}}),
        "limits": {"daily_requests": s.ai_daily_request_limit, "daily_tokens": s.ai_daily_token_limit,
                   "tokens_per_question": s.ai_max_run_tokens, "llm_calls_per_question": s.ai_max_llm_calls,
                   "tool_calls_per_agent": s.ai_max_tool_calls, "timeout_seconds": s.ai_timeout_seconds,
                   "max_question_chars": s.ai_max_question_chars},
        "usage_today": service.usage_today(db, user),
    }


def _out(run: AIRun) -> dict:
    """A run as the API returns it. Runs saved before internal keys were removed are cleaned here too."""
    return {**RunOut.model_validate(run).model_dump(), "answer": public(run.response), "trace": public(run.trace)}


@router.post("/ask", response_model=AskOut)
def ask(body: AskIn, user: ManagerUser, store: ActiveStore, db: DB, llm: LLM):
    """Answers about the active store: every figure the agents read is that store's."""
    model, note = llm
    db.info["ai_store_id"] = store.id
    run = service.ask(db, user, body.question, model, get_settings(), note)
    return _out(run)


@router.get("/runs", response_model=list[RunOut])
def runs(user: ManagerUser, db: DB, limit: int = 20):
    return db.scalars(select(AIRun).where(AIRun.user_id == user.id).order_by(AIRun.id.desc())
                      .limit(max(1, min(limit, 100)))).all()


@router.get("/runs/{run_id}", response_model=AskOut)
def run_detail(run_id: int, user: ManagerUser, db: DB):
    run = db.get(AIRun, run_id)
    if run is None or (run.user_id != user.id and user.role != "admin") or run.status != "ok":
        from app.core.errors import NotFound
        raise NotFound("AI run not found")
    return _out(run)
