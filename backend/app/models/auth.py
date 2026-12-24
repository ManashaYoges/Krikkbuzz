"""Pydantic schemas for authentication, user accounts, and health responses."""

from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

UserRole = Literal["fan", "admin"]

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_ ]+$")


class SignupRequest(BaseModel):
    """Public fan registration payload.

    Accepts ``name`` (official competition API field) or ``username`` (backward
    compatibility). ``extra="forbid"`` ensures clients cannot sneak in privileged
    fields such as ``role: "admin"``. The server always assigns ``role="fan"``.
    """

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    name: str | None = Field(default=None, min_length=3, max_length=30)
    username: str | None = Field(default=None, min_length=3, max_length=30)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("name", "username")
    @classmethod
    def validate_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 3 or len(cleaned) > 30:
            raise ValueError("Name must be between 3 and 30 characters.")
        if not _USERNAME_RE.match(cleaned):
            raise ValueError("Name may only contain letters, numbers, spaces, and underscores.")
        return cleaned

    @model_validator(mode="after")
    def reconcile_name_and_username(self) -> "SignupRequest":
        if self.name is None and self.username is None:
            raise ValueError("Either 'name' or 'username' is required.")
        if self.name is not None and self.username is not None and self.name != self.username:
            raise ValueError("'name' and 'username' must match when both are provided.")
        resolved = self.name if self.name is not None else self.username
        self.name = resolved
        self.username = resolved
        return self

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
    name: str = ""
    role: UserRole

    @model_validator(mode="after")
    def populate_name(self) -> "UserPublic":
        if not self.name:
            self.name = self.username
        return self


class AuthResponse(BaseModel):
    """JWT authentication response returned by signup and login."""

    token: str = ""
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserPublic

    @model_validator(mode="after")
    def populate_token(self) -> "AuthResponse":
        if not self.token:
            self.token = self.access_token
        return self


class SimulatorHealth(BaseModel):
    """Health status snapshot for the demo match simulator."""

    enabled: bool
    running: bool
    match_id: str
    interval_seconds: float


class RedisHealth(BaseModel):
    """Health status snapshot for optional Redis Pub/Sub fan-out."""

    enabled: bool
    connected: bool
    instance_id: str


class HealthResponse(BaseModel):
    """Response schema for GET /api/health."""

    status: Literal["ok", "degraded"]
    service: str
    database: Literal["connected", "disconnected"]
    redis: RedisHealth | None = None
    simulator: SimulatorHealth
    timestamp: datetime
