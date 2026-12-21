"""Data access layer for the ``leaderboard`` MongoDB collection."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pymongo import ASCENDING, DESCENDING


class LeaderboardRepository:
    """Encapsulates atomic cumulative leaderboard aggregation and deterministic ranking."""

    def __init__(self, db: Any) -> None:
        self._collection = db.leaderboard

    async def increment_user_score(
        self,
        *,
        match_id: str,
        user_id: str,
        display_name: str,
        points: int,
        is_exact: bool,
        is_partial: bool,
        updated_at: datetime,
        session: Any = None,
    ) -> None:
        """Atomically upsert and increment a user's cumulative match leaderboard row."""
        await self._collection.update_one(
            {"match_id": match_id, "user_id": user_id},
            {
                "$inc": {
                    "total_points": points,
                    "correct_predictions": 1 if is_exact else 0,
                    "partial_predictions": 1 if is_partial else 0,
                    "total_predictions": 1,
                },
                "$set": {
                    "display_name": display_name,
                    "updated_at": updated_at,
                },
                "$setOnInsert": {
                    "match_id": match_id,
                    "user_id": user_id,
                },
            },
            upsert=True,
            session=session,
        )

    async def get_ranked(
        self,
        match_id: str,
        *,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Return deterministically ranked leaderboard entries for ``match_id``.

        Tie-breaking order (strictly deterministic):
        1. ``total_points`` DESC
        2. ``correct_predictions`` DESC
        3. ``partial_predictions`` DESC
        4. ``total_predictions`` ASC
        5. ``updated_at`` ASC
        6. ``display_name`` ASC
        7. ``user_id`` ASC
        """
        safe_limit = max(1, min(limit, 100))
        cursor = (
            self._collection.find({"match_id": match_id})
            .sort(
                [
                    ("total_points", DESCENDING),
                    ("correct_predictions", DESCENDING),
                    ("partial_predictions", DESCENDING),
                    ("total_predictions", ASCENDING),
                    ("updated_at", ASCENDING),
                    ("display_name", ASCENDING),
                    ("user_id", ASCENDING),
                ]
            )
            .limit(safe_limit)
        )
        return await cursor.to_list(length=safe_limit)
