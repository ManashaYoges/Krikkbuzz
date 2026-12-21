"""Live match chat service with atomic 5/10s rate limiting and fail-closed AI moderation."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import logging
import math
from typing import Any

from fastapi import status
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from app.core.exceptions import AppError
from app.models.auth import UserPublic
from app.models.chat import (
    ChatMessageCreateRequest,
    ChatMessageCreateResponse,
    ChatMessagePublic,
)
from app.repositories.chat_repository import ChatRepository
from app.repositories.match_repository import MatchRepository
from app.services.moderation_service import ModerationProvider, ModerationUnavailableError
from app.ws.manager import ConnectionManager

logger = logging.getLogger(__name__)

RATE_LIMIT_MAX_MESSAGES = 5
RATE_LIMIT_WINDOW_SECONDS = 10.0


def _chat_doc_to_public(doc: dict[str, Any]) -> ChatMessagePublic:
    return ChatMessagePublic(
        id=str(doc["_id"]),
        match_id=str(doc["match_id"]),
        user_id=str(doc["user_id"]),
        display_name=str(doc.get("display_name", "")),
        text=str(doc["text"]),
        moderation_source=str(doc.get("moderation_source", "gemini")),
        created_at=doc["created_at"],
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ChatService:
    """Coordinates match chat authorization, rate limiting, AI moderation, and WS fan-out.

    Policy & guarantees:
    - Role policy: both authenticated ``fan`` and ``admin`` users may chat
      (unauthenticated requests fail with HTTP 401).
    - Rate-limit policy: maximum **5 accepted messages per user per match** in any
      rolling **10-second window**. Rejected (422) and moderation-unavailable (503)
      requests are NOT persisted and do NOT consume a rate-limit slot.
    - Concurrency: a per-``(match_id, user_id)`` ``asyncio.Lock`` serializes requests
      within the single-worker process, and a MongoDB ACID transaction updates the
      ``chat_rate_limits`` rolling-window document together with ``chat_messages``
      so concurrent requests cannot exceed the cap or leave partial writes.
    - AI moderation: runs BEFORE persistence or broadcast. Fails closed with
      HTTP 503 if the moderation service cannot safely return a decision.
    - Persist before broadcast: ``chat_message`` is emitted to the match's room
      strictly AFTER commit.
    """

    def __init__(
        self,
        match_repo: MatchRepository,
        chat_repo: ChatRepository,
        moderation_service: ModerationProvider,
        *,
        ws_manager: ConnectionManager | None = None,
        match_service: Any = None,
        client: Any = None,
        now_fn: Callable[[], datetime] | None = None,
        max_messages: int = RATE_LIMIT_MAX_MESSAGES,
        window_seconds: float = RATE_LIMIT_WINDOW_SECONDS,
    ) -> None:
        self._match_repo = match_repo
        self._chat_repo = chat_repo
        self._moderation = moderation_service
        self._ws_manager = ws_manager
        self._match_service = match_service
        self._client = client if client is not None else self._infer_client(match_repo)
        self._now_fn = now_fn if now_fn is not None else _utc_now
        self._max_messages = max_messages
        self._window_seconds = window_seconds
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}

    @staticmethod
    def _infer_client(match_repo: MatchRepository) -> Any:
        collection = getattr(match_repo, "_collection", None)
        database = getattr(collection, "database", None)
        return getattr(database, "client", None)

    def _lock_for(self, match_id: str, user_id: str) -> asyncio.Lock:
        key = (match_id, user_id)
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    async def _supports_transactions(self) -> bool:
        if self._match_service is not None and hasattr(self._match_service, "supports_transactions"):
            return await self._match_service.supports_transactions()
        if self._client is None or not hasattr(self._client, "start_session"):
            return False
        database = getattr(getattr(self._match_repo, "_collection", None), "database", None)
        if database is None or not hasattr(database, "command"):
            return False
        try:
            hello = await database.command("hello")
            return bool(hello.get("setName") or hello.get("msg") == "isdbgrid")
        except Exception:
            return False

    def _raise_rate_limited(self, oldest_ts: datetime, now: datetime) -> None:
        oldest_utc = oldest_ts if oldest_ts.tzinfo is not None else oldest_ts.replace(tzinfo=timezone.utc)
        elapsed = (now - oldest_utc).total_seconds()
        retry_after = max(0.1, round(self._window_seconds - elapsed, 2))
        retry_header = str(max(1, math.ceil(retry_after)))
        raise AppError(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Maximum 5 messages per 10 seconds per match.",
            code="CHAT_RATE_LIMITED",
            extra={"retry_after_seconds": retry_after},
            headers={"Retry-After": retry_header},
        )

    async def _enforce_rate_limit_check(
        self,
        match_id: str,
        user_id: str,
        now: datetime,
        *,
        session: Any = None,
    ) -> list[datetime]:
        since = now - timedelta(seconds=self._window_seconds)
        recent = await self._chat_repo.get_recent_timestamps(
            match_id,
            user_id,
            since=since,
            session=session,
        )
        if len(recent) >= self._max_messages:
            self._raise_rate_limited(recent[0], now)
        return recent

    async def _persist_approved_message(
        self,
        match_id: str,
        current_user: UserPublic,
        text: str,
        moderation_source: str,
        now: datetime,
        *,
        session: Any = None,
    ) -> dict[str, Any]:
        recent = await self._enforce_rate_limit_check(
            match_id,
            current_user.id,
            now,
            session=session,
        )
        display_name = current_user.name or current_user.username
        doc: dict[str, Any] = {
            "match_id": match_id,
            "user_id": current_user.id,
            "display_name": display_name,
            "text": text,
            "moderation_source": moderation_source,
            "created_at": now,
        }
        # Persist the message and updated rolling-window document inside the same transaction.
        persisted = await self._chat_repo.insert_message(doc, session=session)
        updated_timestamps = [*recent, now]
        await self._chat_repo.save_rate_limit_window(
            match_id,
            current_user.id,
            updated_timestamps,
            updated_at=now,
            session=session,
        )
        return persisted

    async def send_message(
        self,
        match_id: str,
        payload: ChatMessageCreateRequest,
        current_user: UserPublic,
    ) -> ChatMessageCreateResponse:
        """Validate, rate-limit, moderate via Gemini, persist atomically, and broadcast."""
        match_doc = await self._match_repo.find_by_id(match_id)
        if match_doc is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Match '{match_id}' was not found.",
                code="MATCH_NOT_FOUND",
            )

        if current_user.role not in ("fan", "admin"):
            raise AppError(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to send chat messages.",
                code="FORBIDDEN",
            )

        async with self._lock_for(match_id, current_user.id):
            now = self._now_fn()
            # Pre-check rate limit before calling Gemini so floods never burn AI quota.
            await self._enforce_rate_limit_check(match_id, current_user.id, now)

            # Mandatory AI moderation BEFORE saving or broadcasting (fails closed with 503).
            try:
                decision = await self._moderation.evaluate_message(payload.text)
            except ModerationUnavailableError as exc:
                raise AppError(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Chat moderation service is temporarily unavailable. Please try again shortly.",
                    code="CHAT_MODERATION_UNAVAILABLE",
                ) from exc

            if not decision.allowed:
                raise AppError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Message blocked by moderation: prohibited content detected.",
                    code="CHAT_MODERATION_BLOCKED",
                    extra={"reason": decision.reason or "abusive_content"},
                )

            moderation_source = getattr(self._moderation, "provider_name", "gemini")
            commit_time = self._now_fn()

            if await self._supports_transactions():
                async with await self._client.start_session() as session:
                    async def _txn(active_session: Any) -> dict[str, Any]:
                        return await self._persist_approved_message(
                            match_id,
                            current_user,
                            payload.text,
                            moderation_source,
                            commit_time,
                            session=active_session,
                        )

                    persisted = await session.with_transaction(
                        _txn,
                        read_concern=ReadConcern("snapshot"),
                        write_concern=WriteConcern("majority"),
                    )
            else:
                persisted = await self._persist_approved_message(
                    match_id,
                    current_user,
                    payload.text,
                    moderation_source,
                    commit_time,
                    session=None,
                )

        public_msg = _chat_doc_to_public(persisted)

        # Broadcast strictly AFTER successful persistence; WS errors never roll back DB.
        if self._ws_manager is not None:
            try:
                await self._ws_manager.broadcast_chat_message(
                    match_id,
                    public_msg.model_dump(mode="json"),
                )
            except Exception as exc:
                logger.warning(
                    "WebSocket chat broadcast failed for match '%s': %s",
                    match_id,
                    type(exc).__name__,
                )

        return ChatMessageCreateResponse(message=public_msg)
