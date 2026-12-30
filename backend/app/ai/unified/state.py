"""State and structured output of the unified assistant."""

import operator
from typing import Annotated, TypedDict

from pydantic import BaseModel, Field

from app.ai.schemas import AgentName, ToolCall

ASSISTANT = "assistant"  # the one name the unified engine answers as (agents_used, saved runs)
CAPABILITIES = ("inventory", "sales", "replenishment")  # execution order: replenishment uses the other two


class UnifiedPlan(BaseModel):
    """The model's plan: which capabilities answer, why, and (outside replenishment) which tools to call."""
    capabilities: list[AgentName] = Field(min_length=1, max_length=3)
    reason: str = Field(max_length=300)
    calls: list[ToolCall] = Field(default_factory=list, max_length=12)


class UnifiedState(TypedDict, total=False):
    question: str
    capabilities: list[str]  # inventory / sales / replenishment, in CAPABILITIES order
    reason: str
    scope: dict  # store_scope: the selected store and any other store named in the question
    plans: dict  # capability -> tool calls (each {"name", "args"})
    denied: list  # model-chosen calls outside the plan (traced as denied, never run)
    intent: dict  # what the answer must respect: exclude_sales, exclude_recommendations, focused, all_stores
    # (+ store_name and can_switch for a cross-store question)
    results: list[dict]  # AgentResult dicts, one per capability (supporting data stays grouped)
    trace: Annotated[list[dict], operator.add]
    limitations: Annotated[list[str], operator.add]
    fallbacks: Annotated[list[str], operator.add]
    answer: dict
