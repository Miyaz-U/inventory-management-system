"""Zero-cost LLM provider + budget-guarded structured calls.

`LLM_PROVIDER=none` (default): no model, no network, no cost — built-in deterministic analysis.
`LLM_PROVIDER=ollama`: a model running on this computer through Ollama. The app only connects to a
loopback address and never downloads models; you pull a model yourself once (`ollama pull <model>`).
If Ollama is not installed, not running or the model is missing, answers fall back to built-in analysis.
Paid cloud providers are intentionally not supported.
"""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from urllib.parse import urlparse

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ValidationError

from app.core.config import Settings


class LLMError(RuntimeError):
    """Provider unavailable, failed, timed out, returned bad output or a budget was exhausted."""


PROVIDERS = ("none", "ollama")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
DEFAULT_OLLAMA_URL = "http://localhost:11434"


def make_llm(s: Settings) -> tuple[BaseChatModel | None, str]:
    """Return (model or None, note). Never raises and never contacts a server or downloads a model."""
    provider = s.llm_provider.strip().lower()
    if provider in ("", "none"):
        return None, ""
    if provider not in PROVIDERS:
        return None, (f"LLM provider '{provider}' is not supported (only 'ollama' running locally); "
                      "using built-in analysis")
    if not s.llm_model.strip():
        return None, "LLM_MODEL is not set (e.g. qwen2.5:3b); using built-in analysis"
    url = (s.llm_base_url or DEFAULT_OLLAMA_URL).strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in LOCAL_HOSTS:
        return None, (f"LLM_BASE_URL must point to Ollama on this computer (e.g. {DEFAULT_OLLAMA_URL}); "
                      "using built-in analysis")
    try:
        from langchain_ollama import ChatOllama
    except ImportError:
        return None, "The langchain-ollama package is not installed; using built-in analysis"
    # format="json" is the default; structured() sends each schema as `format` per call (constrained output).
    # No pull/validation happens here (models are never downloaded).
    return ChatOllama(model=s.llm_model.strip(), base_url=url, num_predict=s.llm_max_output_tokens,
                      temperature=0, format="json", validate_model_on_init=False), ""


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


def _explain(e: Exception, llm: BaseChatModel) -> str:
    """Turn provider errors into a short, actionable note (no secrets, no stack traces)."""
    name, text = type(e).__name__, str(e).lower()
    if "connect" in name.lower() or "connection refused" in text:
        return "Ollama is not running or not reachable at LLM_BASE_URL (start the Ollama app)"
    if "not found" in text and "model" in text:
        return f"Model '{getattr(llm, 'model', '?')}' is not in Ollama (download it with: ollama pull <model>)"
    return f"The AI provider failed: {name}"


def _json_block(text: str) -> str:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        raise LLMError("Model did not return JSON")
    return text[start:end + 1]


def _field_hint(schema: type[BaseModel]) -> str:
    """Short plain-text description of the expected fields.

    Small local models given the raw JSON schema often answer with a copy of the schema (``{"properties": ...}``)
    instead of an instance, which then fails validation with "Field required". A field list avoids that and also
    keeps the prompt small (it counts against the per-question token budget).
    """
    js = schema.model_json_schema()
    defs, required = js.get("$defs", {}), set(js.get("required", []))

    def kind(p: dict) -> str:
        if "$ref" in p:
            sub = defs.get(p["$ref"].split("/")[-1], {})
            return "object {" + ", ".join(f'"{k}"' for k in sub.get("properties", {})) + "}"
        if "enum" in p:
            return " | ".join(json.dumps(v) for v in p["enum"])
        if "anyOf" in p:
            return " or ".join(kind(x) for x in p["anyOf"])
        if p.get("type") == "array":
            return f"list of {kind(p.get('items', {}))}"
        return p.get("type", "value")

    return "\n".join(f'- "{name}": {kind(p)}' + (" (required)" if name in required else " (optional)")
                     for name, p in js.get("properties", {}).items())


def _unwrap(obj, schema: type[BaseModel]):
    """Accept {"Route": {...}} / {"properties": {...}} wrappers some small models add; nothing else is relaxed."""
    fields = set(schema.model_fields)
    if isinstance(obj, dict) and len(obj) == 1 and not fields & set(obj):
        (key, inner), = obj.items()
        if isinstance(inner, dict) and key.lower() in {schema.__name__.lower(), "properties", "data", "output",
                                                       "result", "response"}:
            return inner
    return obj


def _is_ollama(llm: BaseChatModel) -> bool:
    return type(llm).__name__ == "ChatOllama"


def _invoke(llm: BaseChatModel, messages: list, schema: type[BaseModel]):
    """Call the model. With Ollama, pass the JSON schema as `format` so decoding is constrained to the schema
    (Ollama 0.5+). Older Ollama versions reject a schema `format`; then plain JSON mode is used instead."""
    if not _is_ollama(llm):
        return llm.invoke(messages)
    try:
        return llm.invoke(messages, format=schema.model_json_schema())
    except Exception as e:  # noqa: BLE001 — only a rejected `format` is retried, anything else is re-raised
        if "format" not in str(e).lower():
            raise
        return llm.invoke(messages, format="json")


def structured[T: BaseModel](llm: BaseChatModel, budget: Budget, system: str, user: str, schema: type[T]) -> T:
    """Ask the model for a JSON object matching `schema`, within the budget. Raises LLMError."""
    budget.check()
    budget.calls += 1
    prompt = (f"{system}\n\nReply with ONLY one JSON object (no prose, not a schema) with these fields:\n"
              f"{_field_hint(schema)}")
    messages = [SystemMessage(prompt), HumanMessage(user)]
    future = _pool.submit(_invoke, llm, messages, schema)
    try:
        resp = future.result(timeout=max(0.1, budget.remaining_time()))
    except FutureTimeout:
        future.cancel()
        raise LLMError("The AI provider timed out") from None
    except Exception as e:  # provider/network errors
        raise LLMError(_explain(e, llm)) from None
    text = resp.content if isinstance(resp.content, str) else "".join(
        p.get("text", "") if isinstance(p, dict) else str(p) for p in resp.content)
    usage = getattr(resp, "usage_metadata", None) or {}
    budget.input_tokens += int(usage.get("input_tokens") or (len(prompt) + len(user)) // 4)
    budget.output_tokens += int(usage.get("output_tokens") or len(text) // 4)
    try:
        obj = json.loads(_json_block(text))
    except json.JSONDecodeError:
        raise LLMError(f"Model output for {schema.__name__} was not valid JSON") from None
    try:
        return schema.model_validate(_unwrap(obj, schema))
    except ValidationError as e:
        err = e.errors()[0]
        where = ".".join(str(x) for x in err["loc"])
        raise LLMError(f"Model output did not match {schema.__name__}: "
                       f"{where + ': ' if where else ''}{err['msg']}") from None
