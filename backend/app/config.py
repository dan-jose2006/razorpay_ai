"""Centralized application settings.

All configuration comes from environment variables (or a local .env file).
No secret values are ever returned by the API.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "RecoverAI API"
    app_version: str = "0.1.0"
    environment: str = "development"
    debug: bool = False
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Database
    database_url: str = "sqlite:///./recoverai.db"
    auto_seed: bool = True

    # Machine learning (Phase 3). Empty = backend/ml_artifacts.
    ml_artifact_dir: str = ""

    # Groq AI
    groq_api_key: str = ""
    groq_model: str = ""
    # Optional reasoning effort for reasoning-capable models (e.g. "low").
    # Empty = do not send the parameter.
    groq_reasoning_effort: str = ""
    groq_base_url: str = "https://api.groq.com"
    groq_timeout_seconds: float = 15.0
    # Additional retries after the first attempt (total attempts = 1 + retries).
    groq_max_retries: int = 2
    groq_retry_backoff_seconds: float = 0.5
    groq_model_check_ttl_seconds: int = 600

    # Razorpay (Test Mode by default)
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""
    razorpay_base_url: str = "https://api.razorpay.com"
    razorpay_timeout_seconds: float = 10.0
    # When true (default), live keys (rzp_live_) are blocked and the mock adapter is used.
    razorpay_test_mode: bool = True

    # Recovery policy & bounded agent defaults
    recovery_observation_window_days: int = 7
    recovery_require_approval: bool = True
    recovery_max_retry_recommendations: int = 2
    recovery_max_reminders_per_order: int = 2
    recovery_max_attempts_per_transaction: int = 3
    recovery_max_contacts_per_customer_24h: int = 1
    recovery_max_contacts_per_customer_30d: int = 5
    recovery_auto_action_amount_limit_paise: int = 500000  # INR 5,000
    recovery_confidence_threshold: float = 0.55
    recovery_daily_contact_cap: int = 200
    recovery_daily_budget_cap_paise: int = 5000000  # INR 50,000
    recovery_batch_contact_cap: int = 100
    recovery_batch_budget_cap_paise: int = 2500000  # INR 25,000
    recovery_dry_run: bool = True
    recovery_quiet_hours_start_ist: int = 8   # 08:00 IST
    recovery_quiet_hours_end_ist: int = 19    # 19:00 IST
    recovery_enforce_quiet_hours: bool = False
    recovery_contact_cost_paise: int = 150    # INR 1.50 per outbound contact
    checkout_recovery_delay_minutes: int = 15
    checkout_holdout_ratio: float = 0.10
    data_retention_days: int = 90

    # Phase 2: live payment degradation detector
    degradation_enabled: bool = True
    degradation_window_minutes: int = 30
    degradation_baseline_minutes: int = 1440
    degradation_min_samples: int = 20
    degradation_baseline_min_samples: int = 40
    degradation_drop_threshold_pct: float = 15.0
    degradation_z_threshold: float = 1.96
    degradation_hysteresis_pct: float = 5.0

    # Phase 3: simulated voice recovery
    voice_max_attempts_per_order: int = 2
    voice_max_script_chars: int = 900

    # API Security & Auth
    auth_enabled: bool = False
    api_keys: str = ""  # comma-separated token:role[:actor_id]
    rate_limit_per_minute: int = 180
    max_request_bytes: int = 5_242_880  # 5 MB
    groq_daily_spend_cap_usd: float = 5.0

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    # Configuration status flags only. Never expose the secrets themselves.
    @property
    def groq_configured(self) -> bool:
        return bool(self.groq_api_key and self.groq_model)

    @property
    def razorpay_key_mode(self) -> str:
        key_id = (self.razorpay_key_id or "").strip()
        if not key_id:
            return "not_configured"
        if key_id.startswith("rzp_test_"):
            return "test"
        if key_id.startswith("rzp_live_"):
            return "live"
        return "unknown"

    @property
    def razorpay_live_keys_blocked(self) -> bool:
        return bool(self.razorpay_test_mode and self.razorpay_key_mode == "live")

    @property
    def razorpay_configured(self) -> bool:
        if not (self.razorpay_key_id and self.razorpay_key_secret):
            return False
        return not self.razorpay_live_keys_blocked

    @property
    def razorpay_effective_mode(self) -> str:
        if not self.razorpay_configured:
            return "mock"
        return "razorpay_test" if self.razorpay_test_mode else "razorpay_live"

    @property
    def razorpay_webhook_configured(self) -> bool:
        return bool(self.razorpay_webhook_secret)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
