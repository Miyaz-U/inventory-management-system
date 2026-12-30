from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SECRET = "dev-only-insecure-secret-key-change-in-production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"
    database_url: str = "sqlite:///./retail.db"
    secret_key: str = DEFAULT_SECRET
    access_token_minutes: int = 480
    cors_origins: list[str] = ["http://localhost:5173"]
    frontend_dist: str = "../frontend/dist"
    login_rate_limit_per_minute: int = 5

    # AI / LLM: zero cost. "none" (default) = built-in analysis; "ollama" = a local model you pulled yourself.
    # Paid cloud providers are not supported.
    llm_provider: str = "none"  # none | ollama
    llm_model: str = ""  # e.g. qwen2.5:3b (must already be downloaded with `ollama pull`)
    llm_base_url: str = "http://localhost:11434"  # local Ollama server only
    llm_max_output_tokens: int = 600
    # AI engine: "legacy" (the four-agent graph, default) or "unified" (one assistant over the same tools).
    # Any other value fails at start-up, so an unintended engine is never selected silently.
    ai_engine: Literal["legacy", "unified"] = "legacy"
    ai_max_tool_calls: int = 4
    ai_timeout_seconds: int = 30
    ai_daily_token_limit: int = 20000
    ai_daily_request_limit: int = 30
    ai_max_question_chars: int = 500
    ai_max_llm_calls: int = 6  # per question, across supervisor and agents
    ai_max_run_tokens: int = 6000  # per question (input + output)


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.environment == "production" and s.secret_key == DEFAULT_SECRET:
        raise RuntimeError("SECRET_KEY must be set in production")
    return s
