"""Data access layer for the ``balls`` MongoDB collection."""

from __future__ import annotations

from typing import Any

from pymongo import ASCENDING, DESCENDING


class BallRepository:
    """Encapsulates persistence and ordered replay queries for ``balls``."""

    def __init__(self, db: Any) -> None:
        self._collection = db.balls

    async def insert_ball(self, document: dict[str, Any], *, session: Any = None) -> dict[str, Any]:
        """Insert a ball document; unique index ``(match_id, seq)`` prevents duplicates."""
        result = await self._collection.insert_one(document, session=session)
        document["_id"] = result.inserted_id
        return document

    async def get_balls_since(
        self,
        match_id: str,
        since: int = 0,
        *,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Return persisted balls with ``seq > since`` sorted in ascending ``seq`` order."""
        safe_since = max(0, since)
        safe_limit = max(1, min(limit, 500))
        cursor = (
            self._collection.find({"match_id": match_id, "seq": {"$gt": safe_since}})
            .sort([("seq", ASCENDING)])
            .limit(safe_limit)
        )
        return await cursor.to_list(length=safe_limit)

    async def get_latest_balls(
        self,
        match_id: str,
        *,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """Return the most recent ``limit`` balls sorted in ascending ``seq`` order."""
        safe_limit = max(1, min(limit, 500))
        cursor = (
            self._collection.find({"match_id": match_id})
            .sort([("seq", DESCENDING)])
            .limit(safe_limit)
        )
        docs = await cursor.to_list(length=safe_limit)
        docs.reverse()
        return docs

    async def has_delivery_in_over(
        self,
        match_id: str,
        cycle: int,
        innings: int,
        over: int,
        *,
        session: Any = None,
    ) -> bool:
        """Return True if ANY delivery attempt (including wide/no-ball) exists in the over."""
        doc = await self._collection.find_one(
            {
                "match_id": match_id,
                "cycle": cycle,
                "innings": innings,
                "over": over,
            },
            session=session,
        )
        return doc is not None

    async def get_balls_for_over(
        self,
        match_id: str,
        cycle: int,
        innings: int,
        over: int,
        *,
        session: Any = None,
    ) -> list[dict[str, Any]]:
        """Return all deliveries (legal and illegal extras) for a specific over ascending."""
        cursor = (
            self._collection.find(
                {
                    "match_id": match_id,
                    "cycle": cycle,
                    "innings": innings,
                    "over": over,
                },
                session=session,
            )
            .sort([("seq", ASCENDING)])
        )
        return await cursor.to_list(length=500)

    async def get_balls_for_cycle(
        self,
        match_id: str,
        cycle: int,
    ) -> list[dict[str, Any]]:
        """Return all persisted balls for a specific ``cycle`` sorted ascending by ``seq``."""
        cursor = (
            self._collection.find({"match_id": match_id, "cycle": cycle})
            .sort([("seq", ASCENDING)])
        )
        return await cursor.to_list(length=1000)

    async def get_latest_ball(self, match_id: str) -> dict[str, Any] | None:
        """Return the highest-``seq`` persisted ball for a match, or ``None``."""
        docs = await self.get_latest_balls(match_id, limit=1)
        return docs[0] if docs else None
