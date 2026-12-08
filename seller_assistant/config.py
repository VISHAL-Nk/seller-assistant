"""Settings, loaded from environment variables (and `.env`)."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8",
                                      case_sensitive=False, extra="ignore")

    # Server
    host: str = "0.0.0.0"
    port: int = 8006
    debug: bool = False
    cors_origins: str = "http://localhost:3000"
    log_level: str = "INFO"

    # MongoDB (shared with the Deligo app; read-only except listing_suggestions)
    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_db_name: str = "test"

    # Identity: tokens minted by Deligo's GET /api/seller-assistant/token
    seller_assistant_jwt_secret: str = ""
    seller_assistant_jwt_issuer: str = "deligo"
    seller_assistant_jwt_audience: str = "deligo-seller-assistant"

    # Anthropic
    anthropic_api_key: str = ""
    listing_model: str = "claude-opus-5-5"
    listing_effort: str = "medium"
    # Cheaper model for category picking and the claim check.
    helper_model: str = "claude-haiku-5-5"
    # Server-side fallback when the listing model declines a request (beta).
    refusal_fallback: bool = True

    # Pricing rules
    min_margin_percent: float = 10.0
    min_comparables: int = 5
    max_comparables: int = 30
    min_similarity: float = 0.2
    max_category_scan: int = 3000
    category_bounds_min_products: int = 20
    global_min_price: float = 1.0
    global_max_price: float = 1_000_000.0
    category_cache_seconds: int = 300

    # Confidence
    high_confidence: int = 75
    medium_confidence: int = 50

    # Limits
    rate_limit_per_minute: int = 10
    rate_limit_per_day: int = 200
    price_check_rate_limit_per_minute: int = 60
    suggestion_ttl_days: int = 180

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def min_margin(self) -> float:
        return self.min_margin_percent / 100


@lru_cache
def get_settings() -> Settings:
    return Settings()
