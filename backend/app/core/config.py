"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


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

    # MongoDB
    MONGODB_URI: str = "mongodb://localhost:27017"
    MONGODB_DB_NAME: str = "krikbuzz_live"

    # JWT Authentication (HS256 strictly enforced)
    JWT_SECRET_KEY: str = Field(..., min_length=32)
    JWT_ALGORITHM: Literal["HS256"] = "HS256"
    JWT_EXPIRE_MINUTES: int = Field(default=1440, ge=1, le=10080)

    # Google Gemini API (used in Phases 5 & 6)
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.5-flash"
    GEMINI_TIMEOUT_SECONDS: float = Field(default=8.0, gt=0)
    MODERATION_TIMEOUT_SECONDS: float = Field(default=4.0, gt=0)
    MODERATION_FAIL_CLOSED: bool = True
    COMMENTARY_ENABLED: bool = True
    COMMENTARY_QUEUE_MAXSIZE: int = Field(default=200, ge=1, le=2000)

    # Demo Match Simulator (used in Phase 3)
    SIMULATOR_ENABLED: bool = True
    SIMULATOR_INTERVAL_SECONDS: float = Field(default=3.0, gt=0, le=3.0)

    # Optional initial admin account seed (never hardcoded)
    SEED_ADMIN_EMAIL: str = ""
    SEED_ADMIN_PASSWORD: str = ""

    @field_validator("SEED_ADMIN_EMAIL", "SEED_ADMIN_PASSWORD", "GEMINI_API_KEY", mode="before")
    @classmethod
    def strip_strings(cls, value: object) -> str:
        if value is None:
            return ""
        return str(value).strip()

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
