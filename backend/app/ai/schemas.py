"""Pydantic structured outputs for the agents (ARCHITECTURE §6)."""

from typing import Any, Literal

from pydantic import BaseModel, Field

AgentName = Literal["inventory", "sales", "replenishment"]
# Who answered: the four-agent graph lists its specialists; the unified engine answers as "assistant".
AnswerAgent = Literal["inventory", "sales", "replenishment", "assistant"]


class Route(BaseModel):
    """Supervisor decision: which specialists should answer."""
    agents: list[AgentName] = Field(min_length=1, max_length=3)
    reason: str = Field(max_length=300)


class ToolCall(BaseModel):
    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class ToolPlan(BaseModel):
    """A specialist's choice of read-only tools to call."""
    calls: list[ToolCall] = Field(min_length=1)


class AgentResult(BaseModel):
    agent: AgentName
    summary: str = Field(max_length=1500)
    key_figures: dict[str, str] = Field(default_factory=dict)
    findings: list[str] = Field(default_factory=list, max_length=10)
    recommendations: list[str] = Field(default_factory=list, max_length=6)
    data: dict[str, Any] = Field(default_factory=dict, description="Raw tool outputs (supporting data)")


class AgentSummary(BaseModel):
    """What the LLM writes for a specialist from tool data (figures stay from the tools)."""
    summary: str = Field(max_length=1500)
    findings: list[str] = Field(default_factory=list, max_length=10)
    recommendations: list[str] = Field(default_factory=list, max_length=6)


class FinalAnswer(BaseModel):
    answer: str = Field(max_length=3000)
    reasoning_summary: str = Field(max_length=800)


class AIAnswer(BaseModel):
    answer: str
    agents_used: list[AnswerAgent]
    route_reason: str
    key_figures: dict[str, str]
    findings: list[str]
    recommendations: list[str]
    reasoning_summary: str
    mode: Literal["deterministic", "llm", "fallback"]
    limitations: list[str]
    agent_results: list[AgentResult]
