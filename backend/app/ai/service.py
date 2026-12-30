"""Run the assistant for one question: limits → read-only graph run → `ai_runs` record."""

import time
from datetime import datetime

from langchain_core.language_models import BaseChatModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.evidence import public
from app.ai.graph import GRAPH
from app.ai.llm import Budget
from app.ai.replenishment_tools import RunContext
from app.ai.schemas import AIAnswer
from app.ai.tools import read_only_session
from app.ai.unified import UNIFIED_GRAPH
from app.core.config import Settings
from app.core.errors import DomainError
from app.models import AIRun, User
from app.services.queries import day_start_utc, today_local


class UsageLimit(DomainError):
    status_code = 429
    code = "ai_limit"


class AIFailure(DomainError):
    status_code = 503
    code = "ai_error"


def usage_today(db: Session, user: User) -> dict:
    since: datetime = day_start_utc(today_local())
    n, tin, tout = db.execute(
        select(func.count(AIRun.id), func.coalesce(func.sum(AIRun.input_tokens), 0),
               func.coalesce(func.sum(AIRun.output_tokens), 0))
        .where(AIRun.user_id == user.id, AIRun.created_at >= since)).one()
    return {"requests": n, "tokens": int(tin) + int(tout)}


def graph_for(s: Settings):
    """The configured engine (validated by Settings): the four-agent graph unless AI_ENGINE=unified."""
    return UNIFIED_GRAPH if s.ai_engine == "unified" else GRAPH


def ask(db: Session, user: User, question: str, llm: BaseChatModel | None, s: Settings,
        provider_note: str = "") -> AIRun:
    question = " ".join(question.split())
    if not question:
        raise DomainError("Please type a question", "invalid_question")
    if len(question) > s.ai_max_question_chars:
        raise DomainError(f"Questions are limited to {s.ai_max_question_chars} characters", "invalid_question")
    used = usage_today(db, user)
    if used["requests"] >= s.ai_daily_request_limit:
        raise UsageLimit(f"Daily limit of {s.ai_daily_request_limit} AI questions reached; try again tomorrow")
    limitations = [provider_note] if provider_note else []
    token_room = s.ai_daily_token_limit - used["tokens"]
    if llm is not None and token_room <= 0:
        llm = None
        limitations.append(f"Daily AI token budget ({s.ai_daily_token_limit}) used up; answered with built-in analysis")
    budget = Budget(max_calls=s.ai_max_llm_calls, max_tokens=max(0, min(s.ai_max_run_tokens, token_room)),
                    timeout_s=s.ai_timeout_seconds)

    t0 = time.monotonic()
    bind = db.get_bind()
    store_id = db.info.get("ai_store_id")
    run_ctx = RunContext()  # one instant T and one shared replenishment snapshot for every agent in this run

    def make_db() -> Session:
        session = read_only_session(Session(bind=bind))
        session.info["ai_run"] = run_ctx
        session.info["ai_store_id"] = store_id  # every agent reads the same store's figures
        session.info["ai_user_id"] = user.id  # the signed-in user (server side): store access is checked for them
        return session

    run = AIRun(user_id=user.id, question=question[:500], mode="deterministic", agents=[], status="ok",
                response={}, trace=[], error="")
    try:
        state = graph_for(s).invoke(
            {"question": question},
            config={"configurable": {"make_db": make_db, "llm": llm,
                                     "budget": budget, "settings": s},
                    "recursion_limit": 10},
        )
        fallbacks = state.get("fallbacks", [])
        mode = "deterministic" if llm is None else ("fallback" if fallbacks else "llm")
        if fallbacks:
            limitations.append("The AI provider could not complete every step (" + "; ".join(fallbacks)[:300]
                               + "); those parts use built-in analysis of the same data.")
        # Internal evidence sets (keys starting with "_", e.g. `_skus`, `_stores`) are for the checks inside the
        # graph only: they never leave it, so they are not returned or saved.
        answer = AIAnswer(**public(state["answer"]), mode=mode,
                          limitations=limitations + state.get("limitations", []))
        run.mode, run.agents = mode, answer.agents_used
        run.response = answer.model_dump()
        run.trace = public(state.get("trace", []))
    except Exception as e:  # unexpected: keep a record, report a clean error
        run.status, run.error = "error", f"{type(e).__name__}: {e}"[:500]
    run.input_tokens, run.output_tokens = budget.input_tokens, budget.output_tokens
    run.latency_ms = int((time.monotonic() - t0) * 1000)
    db.add(run)
    db.commit()
    if run.status == "error":
        raise AIFailure("The assistant could not answer this question. The error has been logged.")
    db.refresh(run)
    return run
