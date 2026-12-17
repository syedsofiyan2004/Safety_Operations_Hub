from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SOH_", extra="ignore")

    database_url: str = Field(description="Runtime (least-privilege) database URL")
    owner_database_url: str | None = Field(default=None, description="Migration/owner URL; not used at runtime")
    app_db_role: str = "soh_app"

    session_hours: int = 8
    cookie_secure: bool = False
    max_upload_bytes: int = 5 * 1024 * 1024
    max_rows_per_batch: int = 20000
    reauth_max_failures: int = 5

    pilot_timezone: str = "Europe/Zurich"

    # Extraction: fixture (local rules, no network), external_dev (synthetic-only development test
    # against an unverified provider) or approved (requires provider verification flag).
    # Provider, model and base URL seed the controlled extraction configuration at first bootstrap;
    # afterwards they change only through change control. The key is read from SOH_LLM_API_KEY (or the
    # provider's conventional variable) in the worker only.
    extraction_mode: str = "fixture"
    llm_provider: str = "anthropic"
    llm_model: str = ""
    llm_base_url: str = ""
    llm_timeout_seconds: float = 30.0
    llm_provider_verified_for_client: bool = False

    simulator_url: str = "http://simulator:8100"
    worker_interval_seconds: float = 5.0
    alert_interval_seconds: float = 30.0
    import_budget_seconds: float = 15.0
    extraction_budget_seconds: float = 20.0
    gateway_max_auto_retries: int = 3
    gateway_retry_backoff_minutes: list[int] = [1, 5, 15]
    gateway_sending_stale_seconds: int = 60

    demo_credentials_path: str = "/local/demo-credentials.txt"


@lru_cache
def get_settings() -> Settings:
    return Settings()
