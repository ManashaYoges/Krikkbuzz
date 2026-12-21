"""Pydantic schemas for live match chat and structured AI moderation."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_CHAT_MESSAGE_LENGTH = 300

ModerationReason = Literal[
    "abusive_content",
    "hate_speech",
    "harassment",
    "threat",
    "sexual_content",
    "self_harm",
    "spam",
    "profanity",
    "other_prohibited",
]


class ModerationDecision(BaseModel):
    """Structured decision returned by the AI moderation service."""

    allowed: bool
    reason: str | None = None


class ChatMessageCreateRequest(BaseModel):
    """Request payload for ``POST /api/matches/{id}/chat``.

    ``extra="forbid"`` rejects unexpected or spoofed fields such as ``user_id``,
    ``role``, or ``display_name``.
    """

    model_config = ConfigDict(extra="forbid")

    text: str = Field(..., min_length=1, max_length=MAX_CHAT_MESSAGE_LENGTH)

    @field_validator("text")
    @classmethod
    def validate_non_empty_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message text must not be empty or whitespace-only.")
        if len(cleaned) > MAX_CHAT_MESSAGE_LENGTH:
            raise ValueError(f"Message text must be at most {MAX_CHAT_MESSAGE_LENGTH} characters.")
        return cleaned


class ChatMessagePublic(BaseModel):
    """Public representation of an accepted chat message.

    Never includes email, password_hash, JWT, or role.
    """

    id: str
    match_id: str
    user_id: str
    display_name: str
    text: str
    moderation_source: str = "gemini"
    created_at: datetime


class ChatMessageCreateResponse(BaseModel):
    """Response schema for ``POST /api/matches/{id}/chat``."""

    message: ChatMessagePublic
