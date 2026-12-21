"""Data access layer for the ``predictions`` MongoDB collection."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pymongo import ASCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError


class DuplicatePredictionError(Exception):
    """Raised when a user submits a duplicate prediction for the same over."""


class PredictionRepository:
    """Encapsulates persistence, conditional settlement, and voiding for ``predictions``."""

    def __init__(self, db: Any) -> None:
        self._collection = db.predictions

    async def insert_prediction(
        self,
        document: dict[str, Any],
        *,
        session: Any = None,
    ) -> dict[str, Any]:
        """Insert a prediction; unique index enforces one per (match, cycle, innings, over, user)."""
        try:
            result = await self._collection.insert_one(document, session=session)
        except DuplicateKeyError as exc:
            raise DuplicatePredictionError("Prediction already exists for this over.") from exc
        document["_id"] = result.inserted_id
        return document

    async def find_pending_for_over(
        self,
        match_id: str,
        cycle: int,
        innings: int,
        over: int,
        *,
        session: Any = None,
    ) -> list[dict[str, Any]]:
        """Return all ``pending`` predictions for a specific ``(match, cycle, innings, over)``."""
        cursor = (
            self._collection.find(
                {
                    "match_id": match_id,
                    "cycle": cycle,
                    "innings": innings,
                    "over": over,
                    "status": "pending",
                },
                session=session,
            )
            .sort([("created_at", ASCENDING)])
        )
        return await cursor.to_list(length=5000)

    async def find_pending_for_match(
        self,
        match_id: str,
        *,
        session: Any = None,
    ) -> list[dict[str, Any]]:
        """Return all ``pending`` predictions for a match (used during startup reconciliation)."""
        cursor = (
            self._collection.find(
                {"match_id": match_id, "status": "pending"},
                session=session,
            )
            .sort([("cycle", ASCENDING), ("innings", ASCENDING), ("over", ASCENDING)])
        )
        return await cursor.to_list(length=5000)

    async def find_pending_after_over_in_cycle(
        self,
        match_id: str,
        cycle: int,
        innings: int,
        after_over: int,
        *,
        session: Any = None,
    ) -> list[dict[str, Any]]:
        """Return pending predictions for unstarted future overs in an ended cycle."""
        cursor = self._collection.find(
            {
                "match_id": match_id,
                "cycle": cycle,
                "innings": innings,
                "over": {"$gt": after_over},
                "status": "pending",
            },
            session=session,
        )
        return await cursor.to_list(length=5000)

    async def mark_scored(
        self,
        prediction_id: Any,
        *,
        actual_runs: int,
        actual_bucket: str,
        result: str,
        points: int,
        scored_at: datetime,
        session: Any = None,
    ) -> dict[str, Any] | None:
        """Atomically transition ``status: "pending" -> "scored"``.

        Returns the updated document only if THIS caller won the transition;
        returns ``None`` if the prediction was already scored or voided.
        """
        return await self._collection.find_one_and_update(
            {"_id": prediction_id, "status": "pending"},
            {
                "$set": {
                    "status": "scored",
                    "actual_runs": actual_runs,
                    "actual_bucket": actual_bucket,
                    "result": result,
                    "points": points,
                    "scored_at": scored_at,
                }
            },
            return_document=ReturnDocument.AFTER,
            session=session,
        )

    async def mark_void(
        self,
        prediction_id: Any,
        *,
        scored_at: datetime,
        session: Any = None,
    ) -> dict[str, Any] | None:
        """Atomically transition ``status: "pending" -> "void"`` for unstarted ended overs."""
        return await self._collection.find_one_and_update(
            {"_id": prediction_id, "status": "pending"},
            {
                "$set": {
                    "status": "void",
                    "actual_runs": None,
                    "actual_bucket": None,
                    "result": None,
                    "points": 0,
                    "scored_at": scored_at,
                }
            },
            return_document=ReturnDocument.AFTER,
            session=session,
        )
