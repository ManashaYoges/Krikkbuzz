"""Data access layer for ``chat_messages`` and atomic rolling-window rate limiting."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pymongo import DESCENDING


class ChatRepository:
    """Encapsulates persistence for accepted chat messages and rate-limit windows."""

    def __init__(self, db: Any) -> None:
        self._messages = db.chat_messages
        self._rate_limits = db.chat_rate_limits

    async def insert_message(
        self,
        document: dict[str, Any],
        *,
        session: Any = None,
    ) -> dict[str, Any]:
        """Persist an accepted (moderated) chat message."""
        result = await self._messages.insert_one(document, session=session)
        document["_id"] = result.inserted_id
        return document

    async def get_recent_messages(
        self,
        match_id: str,
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Return recent accepted messages for a match in ascending chronological order."""
        safe_limit = max(1, min(limit, 200))
        cursor = (
            self._messages.find({"match_id": match_id})
            .sort([("created_at", DESCENDING)])
            .limit(safe_limit)
        )
        docs = await cursor.to_list(length=safe_limit)
        docs.reverse()
        return docs

    async def get_recent_timestamps(
        self,
        match_id: str,
        user_id: str,
        *,
        since: datetime,
        session: Any = None,
    ) -> list[datetime]:
        """Return accepted message timestamps within ``[since, now]`` for ``(match_id, user_id)``."""
        bucket_id = f"{match_id}:{user_id}"
        doc = await self._rate_limits.find_one({"_id": bucket_id}, session=session)
        if doc is None:
            return []
        cutoff = since if since.tzinfo is not None else since.replace(tzinfo=timezone.utc)
        recent: list[datetime] = []
        for ts in doc.get("timestamps", ()):
            if isinstance(ts, datetime):
                ts_utc = ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
                if ts_utc >= cutoff:
                    recent.append(ts_utc)
        recent.sort()
        return recent

    async def save_rate_limit_window(
        self,
        match_id: str,
        user_id: str,
        timestamps: list[datetime],
        *,
        updated_at: datetime,
        session: Any = None,
    ) -> None:
        """Persist the pruned rolling-window timestamps atomically with the chat insert."""
        bucket_id = f"{match_id}:{user_id}"
        await self._rate_limits.update_one(
            {"_id": bucket_id},
            {
                "$set": {
                    "match_id": match_id,
                    "user_id": user_id,
                    "timestamps": timestamps,
                    "updated_at": updated_at,
                }
            },
            upsert=True,
            session=session,
        )
