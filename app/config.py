"""Application configuration loaded from environment variables."""

from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized settings validated by Pydantic."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "incident-metrics-api"
    app_env: str = "development"
    log_level: str = "INFO"

    # Security & Networking
    api_key: str = "dev-key"
    cors_origins: list[str] = [
        "http://localhost:3000",
        "http://localhost:8000",
        "http://localhost:8080",
    ]
    # Controls whether in-process SlidingWindowRateLimiter runs.
    # Enabled by default for standalone deployments; disabled when fronted by an API Gateway (Kong).
    rate_limit_enabled: bool = True
    rate_limit_per_minute: int = 120

    # Database
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/incident_metrics"

    # OpenTelemetry
    otel_service_name: str = "incident-metrics-api"
    otel_exporter_otlp_endpoint: str = ""
    otel_console_fallback: bool = False

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                import json

                return json.loads(stripped)
            return [origin.strip() for origin in stripped.split(",") if origin.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
