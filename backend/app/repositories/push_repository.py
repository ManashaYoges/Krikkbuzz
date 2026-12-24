"""Data access layer for ``push_subscriptions`` and ``push_notifications_sent`` (B1)."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from typing import Any

from pymongo import DESCENDING
from pymongo.errors import DuplicateKeyError


def hash_endpoint(endpoint: str) -> str:
    """Return a non-reversible SHA-256 hex digest of a push endpoint URL for logs/API."""
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()


class PushSubscriptionRepository:
    """Manages user-scoped Web Push subscriptions and sent-event deduplication records."""

    def __init__(self, db: Any) -> None:
        self._subs = db.push_subscriptions
        self._sent = db.push_notifications_sent

    async def upsert_subscription(
        self,
        *,
        user_id: str,
        endpoint: str,
        keys: dict[str, str],
        match_id: str | None,
    ) -> dict[str, Any]:
        """Insert or update a subscription keyed uniquely by ``endpoint``."""
        now = datetime.now(timezone.utc)
        ep_hash = hash_endpoint(endpoint)
        await self._subs.update_one(
            {"endpoint": endpoint},
            {
                "$set": {
                    "user_id": user_id,
                    "endpoint_hash": ep_hash,
                    "keys": {
                        "p256dh": keys["p256dh"],
                        "auth": keys["auth"],
                    },
                    "match_id": match_id,
                    "updated_at": now,
                },
                "$setOnInsert": {
                    "created_at": now,
                },
            },
            upsert=True,
        )
        doc = await self._subs.find_one({"endpoint": endpoint})
        if doc is None:
            raise RuntimeError("Failed to persist push subscription.")
        return doc

    async def list_for_user(self, user_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        """Return ONLY subscriptions owned by ``user_id``."""
        cursor = (
            self._subs.find({"user_id": user_id})
            .sort([("updated_at", DESCENDING)])
            .limit(max(1, min(limit, 100)))
        )
        return await cursor.to_list(length=limit)

    async def find_targets_for_match(self, match_id: str) -> list[dict[str, Any]]:
        """Return all active subscriptions targeting ``match_id`` or all matches (``None``)."""
        cursor = self._subs.find({"match_id": {"$in": [match_id, None]}})
        return await cursor.to_list(length=1000)

    async def delete_for_user_by_endpoint(self, user_id: str, endpoint: str) -> bool:
        """Delete a subscription ONLY if owned by ``user_id``."""
        result = await self._subs.delete_one({"user_id": user_id, "endpoint": endpoint})
        return result.deleted_count > 0

    async def delete_for_user_by_id(self, user_id: str, subscription_id: Any) -> bool:
        """Delete a subscription by ``_id`` ONLY if owned by ``user_id``."""
        result = await self._subs.delete_one({"user_id": user_id, "_id": subscription_id})
        return result.deleted_count > 0

    async def delete_by_endpoint(self, endpoint: str) -> bool:
        """Remove an expired/invalid subscription reported by a push provider (404/410)."""
        result = await self._subs.delete_one({"endpoint": endpoint})
        return result.deleted_count > 0

    async def try_claim_event(
        self,
        *,
        event_id: str,
        match_id: str,
        seq: int,
    ) -> bool:
        """Atomically claim ``event_id`` to guarantee at-most-once wicket notification fan-out."""
        try:
            await self._sent.insert_one(
                {
                    "event_id": event_id,
                    "match_id": match_id,
                    "seq": int(seq),
                    "created_at": datetime.now(timezone.utc),
                }
            )
            return True
        except DuplicateKeyError:
            return False
