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
    dispatch_sweep_workers: int = Field(default=1, ge=1, le=4)
    dispatch_retry_seconds: float = Field(default=1.0, gt=0)
    rate_limit_per_minute: int = Field(default=2400, ge=0)
    support_rate_limit_per_minute: int = Field(default=30, ge=0)
    # Optional bonuses are off by default: the mandatory nearest-rider path is unchanged.
    bonus_batching_enabled: bool = False
    bonus_batch_max_detour_km: float = Field(default=0.75, gt=0, le=5)
    bonus_batch_min_saving_km: float = Field(default=0.10, ge=0, le=5)
    bonus_surge_enabled: bool = False
    bonus_surge_min_orders: int = Field(default=2, ge=2, le=100)
    bonus_surge_min_ratio: float = Field(default=1.5, ge=1, le=20)
    bonus_surge_radius_multiplier: float = Field(default=1.5, ge=1, le=2)
    bonus_surge_max_radius_km: float = Field(default=8.0, gt=0, le=100)
    bonus_surge_max_wait_seconds: float = Field(default=30.0, gt=0, le=600)
    # Optional; never required for correct status/ETA or the evaluation hook.
    openai_api_key: str = ""
    support_model: str = "gpt-4.1-mini"
    support_model_timeout_seconds: float = Field(default=5, gt=0, le=30)


settings = Settings()
