"""Configurable LLM provider + budget-guarded structured calls.

`LLM_PROVIDER=none` (default) means no model and no cost. Provider packages are optional and imported
lazily; a missing package, key or failure makes the run fall back to deterministic analysis.
API keys come from the environment only and are never logged or stored.
"""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ValidationError

from app.core.config import Settings


class LLMError(RuntimeError):
    """Provider unavailable, failed, timed out, returned bad output or a budget was exhausted."""


PROVIDERS = ("none", "anthropic", "openai", "ollama")


def make_llm(s: Settings) -> tuple[BaseChatModel | None, str]:
    """Return (model or None, note). Never raises: problems become a note and deterministic mode."""
    provider = s.llm_provider.strip().lower()
    if provider in ("", "none"):
        return None, ""
    if provider not in PROVIDERS:
        return None, f"Unknown LLM provider '{provider}'"
    if provider in ("anthropic", "openai") and not s.llm_api_key:
        return None, f"LLM_API_KEY is not set for provider '{provider}'"
    if not s.llm_model:
        return None, "LLM_MODEL is not set"
    try:
        if provider == "anthropic":
            from langchain_anthropic import ChatAnthropic
            return ChatAnthropic(model=s.llm_model, api_key=s.llm_api_key, max_tokens=s.llm_max_output_tokens,
                                 timeout=s.ai_timeout_seconds, max_retries=0), ""
        if provider == "openai":
            from langchain_openai import ChatOpenAI
            return ChatOpenAI(model=s.llm_model, api_key=s.llm_api_key, base_url=s.llm_base_url or None,
                              max_tokens=s.llm_max_output_tokens, timeout=s.ai_timeout_seconds, max_retries=0), ""
        from langchain_ollama import ChatOllama
        return ChatOllama(model=s.llm_model, base_url=s.llm_base_url or "http://localhost:11434",
                          num_predict=s.llm_max_output_tokens), ""
    except ImportError:
        return None, f"The package for provider '{provider}' is not installed"


@dataclass
class Budget:
    """Per-question limits: LLM calls, tokens and wall-clock time."""
    max_calls: int
    max_tokens: int
    timeout_s: float
    started: float = field(default_factory=time.monotonic)
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def remaining_time(self) -> float:
        return self.timeout_s - (time.monotonic() - self.started)

    def check(self) -> None:
        if self.calls >= self.max_calls:
            raise LLMError(f"LLM call limit reached ({self.max_calls} per question)")
        if self.tokens >= self.max_tokens:
            raise LLMError(f"Token budget reached ({self.max_tokens} per question)")
        if self.remaining_time() <= 0:
            raise LLMError(f"Time limit reached ({self.timeout_s:g}s per question)")


_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="llm")


def _json_block(text: str) -> str:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        raise LLMError("Model did not return JSON")
    return text[start:end + 1]


def structured[T: BaseModel](llm: BaseChatModel, budget: Budget, system: str, user: str, schema: type[T]) -> T:
    """Ask the model for a JSON object matching `schema`, within the budget. Raises LLMError."""
    budget.check()
    budget.calls += 1
    prompt = (f"{system}\n\nReply with ONLY a JSON object (no prose) matching this JSON schema:\n"
              f"{json.dumps(schema.model_json_schema(), separators=(',', ':'))}")
    messages = [SystemMessage(prompt), HumanMessage(user)]
    future = _pool.submit(llm.invoke, messages)
    try:
        resp = future.result(timeout=max(0.1, budget.remaining_time()))
    except FutureTimeout:
        future.cancel()
        raise LLMError("The AI provider timed out") from None
    except Exception as e:  # provider/network errors
        raise LLMError(f"The AI provider failed: {type(e).__name__}") from None
    text = resp.content if isinstance(resp.content, str) else "".join(
        p.get("text", "") if isinstance(p, dict) else str(p) for p in resp.content)
    usage = getattr(resp, "usage_metadata", None) or {}
    budget.input_tokens += int(usage.get("input_tokens") or (len(prompt) + len(user)) // 4)
    budget.output_tokens += int(usage.get("output_tokens") or len(text) // 4)
    try:
        return schema.model_validate_json(_json_block(text))
    except ValidationError as e:
        raise LLMError(f"Model output did not match {schema.__name__}: {e.errors()[0]['msg']}") from None
