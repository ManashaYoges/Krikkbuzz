"""Pydantic schemas for Web Push subscriptions and VAPID public config (B1)."""

from __future__ import annotations

from datetime import datetime
import re
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator

_BASE64URL_RE = re.compile(r"^[A-Za-z0-9\-_+=]+$")


class PushSubscriptionKeys(BaseModel):
    """Browser-generated Web Push encryption keys (never echoed in responses or logs)."""

    model_config = ConfigDict(extra="forbid")

    p256dh: str = Field(..., min_length=16, max_length=256)
    auth: str = Field(..., min_length=8, max_length=128)

    @field_validator("p256dh", "auth")
    @classmethod
    def validate_base64url(cls, value: str) -> str:
        cleaned = value.strip()
        if not _BASE64URL_RE.match(cleaned):
            raise ValueError("Push subscription key contains invalid characters.")
        return cleaned


class PushSubscriptionRequest(BaseModel):
    """Payload submitted by authenticated users to register a Web Push subscription."""

    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(..., min_length=12, max_length=2048)
    keys: PushSubscriptionKeys
    match_id: str | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("endpoint")
    @classmethod
    def validate_https_endpoint(cls, value: str) -> str:
        cleaned = value.strip()
        parsed = urlparse(cleaned)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("Push subscription endpoint must use a valid https:// URL.")
        return cleaned

    @field_validator("match_id")
    @classmethod
    def strip_match_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class PushDeleteRequest(BaseModel):
    """Payload submitted by authenticated users to remove their own subscription."""

    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(..., min_length=12, max_length=2048)

    @field_validator("endpoint")
    @classmethod
    def strip_endpoint(cls, value: str) -> str:
        return value.strip()


class PushConfigResponse(BaseModel):
    """Public Web Push configuration (exposes VAPID public key only — never private key)."""

    enabled: bool
    vapid_public_key: str | None = None


class PushSubscriptionPublic(BaseModel):
    """Safe public representation of a user's own push subscription (no raw secrets)."""

    id: str
    endpoint_hash: str
    match_id: str | None = None
    created_at: datetime
    updated_at: datetime


class PushSubscriptionStatusResponse(BaseModel):
    """Response returned when registering a push subscription."""

    subscribed: bool
    id: str
    endpoint_hash: str
    match_id: str | None = None


class PushSubscriptionListResponse(BaseModel):
    """Response returned when listing the authenticated user's own subscriptions."""

    count: int
    subscriptions: list[PushSubscriptionPublic]


class PushDeleteResponse(BaseModel):
    """Response returned when removing a push subscription."""

    removed: bool
