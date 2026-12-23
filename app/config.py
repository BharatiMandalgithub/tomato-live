from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    db_pool_size: int = Field(default=20, gt=0)
    db_max_overflow: int = Field(default=20, ge=0)
    redis_max_connections: int | None = Field(default=None, gt=0)
    celery_broker_pool_limit: int = Field(default=10, gt=0)
    database_url: str = "sqlite:///./tomato.db"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = "local-development-only-change-this-long-secret"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 1440
    eval_enabled: bool = False
    webhook_secret: str = "whsec_aiopen_r2_test"
    dispatch_radius_km: float = Field(default=5.0, gt=0, le=100)
    offer_timeout_seconds: int = Field(default=30, gt=0)
    location_offline_seconds: int = Field(default=60, gt=0)
    dispatch_queue_name: str = "tomato.dispatch"
    dispatch_poll_seconds: float = Field(default=0.5, gt=0)
    dispatch_retry_seconds: float = Field(default=1.0, gt=0)
    rate_limit_per_minute: int = Field(default=2400, ge=0)
    support_rate_limit_per_minute: int = Field(default=30, ge=0)
    # Optional; never required for correct status/ETA or the evaluation hook.
    openai_api_key: str = ""
    support_model: str = "gpt-4.1-mini"
    support_model_timeout_seconds: float = Field(default=5, gt=0, le=30)


settings = Settings()
