from __future__ import annotations

from functools import lru_cache

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://durable:durable@localhost:5432/durable"
    temporal_address: str = "localhost:7233"
    temporal_namespace: str = "default"
    task_queue: str = "purchase-requests"

    # LLM. Without a key the agent uses a deterministic rule-based model, so everything runs offline.
    openai_api_key: SecretStr | None = None
    llm_model: str = "gpt-4o-mini"
    embedding_model: str = "text-embedding-3-small"
    demo_mode: bool = False

    # Approval policy (USD).
    auto_approve_limit: float = 500.0
    manager_limit: float = 5000.0
    # Human-wait timers, in seconds. Production defaults: remind daily, escalate after 3 days, expire after 14.
    reminder_after_s: int = 86_400
    escalate_after_s: int = 259_200
    expire_after_s: int = 1_209_600

    # Fault injection for demos and drills: fail the first N attempts of an activity.
    chaos_notify_failures: int = 0
    chaos_po_failures: int = 0

    api_key: SecretStr | None = None
    cors_origins: str = "http://localhost:5173"
    log_level: str = "INFO"

    @field_validator("openai_api_key", "api_key", mode="before")
    @classmethod
    def _blank_is_none(cls, v):
        return None if v in ("", None) else v

    @property
    def use_real_llm(self) -> bool:
        return self.openai_api_key is not None and not self.demo_mode


@lru_cache
def get_settings() -> Settings:
    return Settings()
