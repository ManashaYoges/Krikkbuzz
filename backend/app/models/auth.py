"""Pydantic schemas for authentication, user accounts, and health responses."""

from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

UserRole = Literal["fan", "admin"]

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_ ]+$")


class SignupRequest(BaseModel):
    """Public fan registration payload.

    ``extra="forbid"`` ensures clients cannot sneak in privileged fields such
    as ``role: "admin"``. The server always assigns ``role="fan"``.
    """

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    username: str = Field(..., min_length=3, max_length=30)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3 or len(cleaned) > 30:
            raise ValueError("Username must be between 3 and 30 characters.")
        if not _USERNAME_RE.match(cleaned):
            raise ValueError("Username may only contain letters, numbers, spaces, and underscores.")
        return cleaned

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        if not value or len(value.strip()) < 8:
            raise ValueError("Password must be at least 8 non-whitespace characters.")
        return value


class LoginRequest(BaseModel):
    """Credentials payload for user login."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)


class UserPublic(BaseModel):
    """Public user representation (never includes password_hash)."""

    id: str
    email: EmailStr
    username: str
    role: UserRole


class AuthResponse(BaseModel):
    """JWT authentication response returned by signup and login."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserPublic


class SimulatorHealth(BaseModel):
    """Health status snapshot for the demo match simulator."""

    enabled: bool
    running: bool
    match_id: str
    interval_seconds: float


class HealthResponse(BaseModel):
    """Response schema for GET /api/health."""

    status: Literal["ok", "degraded"]
    service: str
    database: Literal["connected", "disconnected"]
    simulator: SimulatorHealth
    timestamp: datetime
