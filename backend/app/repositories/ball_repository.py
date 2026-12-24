"""Data access layer for the ``balls`` MongoDB collection."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pymongo import ASCENDING, DESCENDING, ReturnDocument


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

    async def get_balls_for_innings(
        self,
        match_id: str,
        cycle: int,
        innings: int,
    ) -> list[dict[str, Any]]:
        """Return all persisted balls strictly matching ``(match_id, cycle, innings)``."""
        cursor = (
            self._collection.find(
                {
                    "match_id": match_id,
                    "cycle": int(cycle),
                    "innings": int(innings),
                }
            )
            .sort([("seq", ASCENDING)])
        )
        return await cursor.to_list(length=1000)

    async def get_latest_ball(self, match_id: str) -> dict[str, Any] | None:
        """Return the highest-``seq`` persisted ball for a match, or ``None``."""
        docs = await self.get_latest_balls(match_id, limit=1)
        return docs[0] if docs else None

    async def get_ball_by_seq(
        self,
        match_id: str,
        seq: int,
        *,
        session: Any = None,
    ) -> dict[str, Any] | None:
        """Return a single persisted ball by ``(match_id, seq)``."""
        return await self._collection.find_one(
            {"match_id": match_id, "seq": int(seq)},
            session=session,
        )

    async def save_commentary_if_incomplete(
        self,
        match_id: str,
        seq: int,
        *,
        commentary: str | None,
        commentary_status: str,
        commentary_source: str | None,
        generated_at: datetime,
    ) -> dict[str, Any] | None:
        """Conditionally persist commentary ONLY if the ball is not yet ``generated``.

        Guarantees each ball receives at most one accepted commentary result and
        supports retrying ``"failed"`` items without overwriting completed ones.
        """
        return await self._collection.find_one_and_update(
            {
                "match_id": match_id,
                "seq": int(seq),
                "commentary_status": {"$in": ["pending", "failed"]},
            },
            {
                "$set": {
                    "commentary": commentary,
                    "commentary_status": commentary_status,
                    "commentary_source": commentary_source,
                    "commentary_generated_at": generated_at,
                }
            },
            return_document=ReturnDocument.AFTER,
        )

    async def find_incomplete_commentary(
        self,
        match_id: str,
        *,
        statuses: list[str] | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Return deliveries awaiting commentary generation ordered ascending by ``seq``."""
        safe_limit = max(1, min(limit, 500))
        target_statuses = statuses if statuses is not None else ["pending"]
        cursor = (
            self._collection.find(
                {
                    "match_id": match_id,
                    "commentary_status": {"$in": target_statuses},
                }
            )
            .sort([("seq", ASCENDING)])
            .limit(safe_limit)
        )
        return await cursor.to_list(length=safe_limit)

    async def get_commentary_history(
        self,
        match_id: str,
        *,
        limit: int = 50,
        cycle: int | None = None,
        innings: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return the most recent ``limit`` deliveries for a match ordered ascending by ``seq``."""
        safe_limit = max(1, min(limit, 200))
        query: dict[str, Any] = {"match_id": match_id}
        if cycle is not None:
            query["cycle"] = int(cycle)
        if innings is not None:
            query["innings"] = int(innings)
        cursor = (
            self._collection.find(query)
            .sort([("seq", DESCENDING)])
            .limit(safe_limit)
        )
        docs = await cursor.to_list(length=safe_limit)
        docs.reverse()
        return docs
