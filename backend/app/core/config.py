"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "0.0.0.0", "::1", "[::1]"})


class Settings(BaseSettings):
    """Runtime settings for Krikbuzz Live backend.

    All secrets must be supplied via environment variables or ``backend/.env``.
    No hardcoded production secrets are permitted.
    """

    model_config = SettingsConfigDict(
        env_file=BACKEND_ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # Application
    APP_ENV: Literal["development", "test", "staging", "production"] = "development"
    APP_NAME: str = "krikbuzz-live"
    PORT: int = Field(default=8000, ge=1, le=65535)
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    CORS_ORIGINS: str = "http://localhost:5173"
    TRUST_PROXY_HEADERS: bool = False

    # MongoDB
    MONGODB_URI: str = "mongodb://localhost:27017"
    MONGODB_DB_NAME: str = "krikbuzz_live"

    # Redis Pub/Sub (G1 cross-instance WebSocket fan-out; optional for single-instance fallback)
    REDIS_URL: str = ""
    REDIS_CHANNEL_PREFIX: str = "krikbuzz:events"
    REDIS_CONNECT_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0, le=30.0)
    REDIS_SOCKET_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0, le=30.0)
    REDIS_RECONNECT_MIN_SECONDS: float = Field(default=0.5, gt=0, le=30.0)
    REDIS_RECONNECT_MAX_SECONDS: float = Field(default=15.0, gt=0, le=120.0)
    INSTANCE_ID: str = ""

    # JWT Authentication (HS256 strictly enforced)
    JWT_SECRET_KEY: str = Field(..., min_length=32)
    JWT_ALGORITHM: Literal["HS256"] = "HS256"
    JWT_EXPIRE_MINUTES: int = Field(default=1440, ge=1, le=10080)

    # WebSocket security
    WS_AUTH_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0, le=30.0)

    # Endpoint rate limits
    AUTH_SIGNUP_RATE_LIMIT: int = Field(default=10, ge=1, le=1000)
    AUTH_SIGNUP_WINDOW_SECONDS: float = Field(default=60.0, gt=0)
    AUTH_LOGIN_RATE_LIMIT: int = Field(default=15, ge=1, le=1000)
    AUTH_LOGIN_WINDOW_SECONDS: float = Field(default=60.0, gt=0)
    ASK_RATE_LIMIT: int = Field(default=10, ge=1, le=1000)
    ASK_RATE_WINDOW_SECONDS: float = Field(default=60.0, gt=0)

    # Google Gemini API (used in Phases 5 & 6)
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    GEMINI_TIMEOUT_SECONDS: float = Field(default=12.0, gt=0)
    MODERATION_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0)
    # Chat moderation is strictly fail-closed and cannot be disabled.
    MODERATION_FAIL_CLOSED: Literal[True] = True
    COMMENTARY_ENABLED: bool = True
    COMMENTARY_QUEUE_MAXSIZE: int = Field(default=200, ge=1, le=2000)

    # Demo Match Simulator (used in Phase 3)
    SIMULATOR_ENABLED: bool = True
    SIMULATOR_INTERVAL_SECONDS: float = Field(default=3.0, gt=0, le=3.0)

    # Optional initial admin account seed (never hardcoded)
    SEED_ADMIN_EMAIL: str = ""
    SEED_ADMIN_PASSWORD: str = ""

    # Web Push / VAPID notifications (B1; private key is backend-only)
    PUSH_ENABLED: bool = True
    VAPID_PUBLIC_KEY: str = ""
    VAPID_PRIVATE_KEY: str = ""
    VAPID_SUBJECT: str = "mailto:notifications@krikbuzz.example"
    PUSH_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0, le=30.0)
    PUSH_QUEUE_MAXSIZE: int = Field(default=200, ge=1, le=2000)

    @field_validator(
        "SEED_ADMIN_EMAIL",
        "SEED_ADMIN_PASSWORD",
        "GEMINI_API_KEY",
        "REDIS_URL",
        "REDIS_CHANNEL_PREFIX",
        "INSTANCE_ID",
        "VAPID_PUBLIC_KEY",
        "VAPID_PRIVATE_KEY",
        "VAPID_SUBJECT",
        mode="before",
    )
    @classmethod
    def strip_strings(cls, value: object) -> str:
        if value is None:
            return ""
        return str(value).strip()

    @field_validator("MODERATION_FAIL_CLOSED", mode="before")
    @classmethod
    def enforce_fail_closed(cls, value: object) -> bool:
        if value is True:
            return True
        if isinstance(value, str) and value.strip().lower() in ("true", "1", "yes"):
            return True
        raise ValueError("MODERATION_FAIL_CLOSED must remain true; fail-open chat moderation is not permitted.")

    @field_validator("JWT_SECRET_KEY")
    @classmethod
    def reject_placeholder_secret(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters long.")
        if cleaned.lower().startswith("replace-with-"):
            raise ValueError("JWT_SECRET_KEY must not use the placeholder value from .env.example.")
        return cleaned

    @field_validator("SEED_ADMIN_PASSWORD")
    @classmethod
    def validate_seed_password(cls, value: str) -> str:
        if value and len(value) < 8:
            raise ValueError("SEED_ADMIN_PASSWORD must be at least 8 characters long when set.")
        return value

    @model_validator(mode="after")
    def validate_production_cors(self) -> "Settings":
        origins = self.cors_origins_list
        if self.APP_ENV == "production":
            if not origins:
                raise ValueError("CORS_ORIGINS must specify at least one explicit HTTPS origin in production.")
            for origin in origins:
                if "*" in origin:
                    raise ValueError("Wildcard CORS origins are forbidden in production.")
                parsed = urlparse(origin)
                if parsed.scheme != "https" or not parsed.hostname:
                    raise ValueError(
                        f"Production CORS origin '{origin}' must use explicit https:// scheme."
                    )
                if parsed.hostname.lower() in _LOCAL_HOSTS or parsed.hostname.lower().endswith(".localhost"):
                    raise ValueError(
                        f"Localhost CORS origin '{origin}' is forbidden in production."
                    )
        return self

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @property
    def jwt_expire_seconds(self) -> int:
        return self.JWT_EXPIRE_MINUTES * 60


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime settings loaded from environment."""
    return Settings()  # type: ignore[call-arg]
