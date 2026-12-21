"""Data access layer for the ``matches`` MongoDB collection."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.services.cricket_rules import (
    DEFAULT_MAX_OVERS,
    DEMO_MATCH_ID,
    build_initial_scoreboard,
)


def build_default_demo_match(now: datetime | None = None) -> dict[str, Any]:
    """Construct the initial persistent document for the ``demo`` match."""
    ts = now if now is not None else datetime.now(timezone.utc)
    return {
        "_id": DEMO_MATCH_ID,
        "title": "India vs Australia — Demo T20",
        "format": "T20",
        "status": "live",
        "venue": "Krikbuzz Arena (Simulated)",
        "max_overs": DEFAULT_MAX_OVERS,
        "teams": {
            "batting": {"code": "IND", "name": "India"},
            "bowling": {"code": "AUS", "name": "Australia"},
        },
        "cycle": 1,
        "innings": 1,
        "last_seq": 0,
        "scoreboard": build_initial_scoreboard("IND", "AUS"),
        "is_demo": True,
        "created_at": ts,
        "updated_at": ts,
    }


_UNSET: Any = object()


class MatchRepository:
    """Encapsulates atomic queries and updates against the ``matches`` collection."""

    def __init__(self, db: Any) -> None:
        self._collection = db.matches

    async def find_by_id(self, match_id: str, *, session: Any = None) -> dict[str, Any] | None:
        return await self._collection.find_one({"_id": match_id}, session=session)

    async def list_matches(self) -> list[dict[str, Any]]:
        cursor = self._collection.find({}).sort([("is_demo", DESCENDING), ("updated_at", DESCENDING), ("_id", ASCENDING)])
        return await cursor.to_list(length=100)

    async def create_match(self, document: dict[str, Any]) -> dict[str, Any]:
        """Insert a match document idempotently if it does not already exist."""
        try:
            await self._collection.insert_one(document)
            return document
        except DuplicateKeyError:
            existing = await self.find_by_id(str(document["_id"]))
            if existing is None:
                raise
            return existing

    async def ensure_demo_match(self) -> dict[str, Any]:
        """Ensure the ``demo`` match exists without duplicating or resetting state."""
        existing = await self.find_by_id(DEMO_MATCH_ID)
        if existing is not None:
            return existing
        return await self.create_match(build_default_demo_match())

    async def allocate_next_seq(
        self,
        match_id: str,
        now: datetime,
        *,
        session: Any = None,
    ) -> dict[str, Any] | None:
        """Atomically increment and return the match document with the new ``last_seq``."""
        return await self._collection.find_one_and_update(
            {"_id": match_id},
            {
                "$inc": {"last_seq": 1},
                "$set": {"updated_at": now},
            },
            return_document=ReturnDocument.AFTER,
            session=session,
        )

    async def commit_ball_state(
        self,
        match_id: str,
        *,
        expected_last_seq: int,
        new_seq: int,
        scoreboard: dict[str, Any],
        cycle: int,
        innings: int,
        status: str,
        teams: dict[str, Any],
        updated_at: datetime,
        previous_innings: Any = _UNSET,
        session: Any = None,
    ) -> dict[str, Any] | None:
        """Conditionally advance ``last_seq`` and persist scoreboard/innings atomically.

        The ``last_seq == expected_last_seq`` precondition prevents stale or concurrent
        writers from ever issuing duplicate sequence numbers or overwriting newer state.
        """
        fields: dict[str, Any] = {
            "last_seq": new_seq,
            "scoreboard": scoreboard,
            "cycle": cycle,
            "innings": innings,
            "status": status,
            "teams": teams,
            "updated_at": updated_at,
        }
        if previous_innings is not _UNSET:
            fields["previous_innings"] = previous_innings
        return await self._collection.find_one_and_update(
            {"_id": match_id, "last_seq": expected_last_seq},
            {"$set": fields},
            return_document=ReturnDocument.AFTER,
            session=session,
        )

    async def update_state(
        self,
        match_id: str,
        *,
        scoreboard: dict[str, Any],
        cycle: int,
        innings: int,
        status: str,
        teams: dict[str, Any],
        updated_at: datetime,
        last_seq: int | None = None,
        previous_innings: Any = _UNSET,
    ) -> dict[str, Any] | None:
        """Persist updated scoreboard, innings/cycle, and status for a match."""
        fields: dict[str, Any] = {
            "scoreboard": scoreboard,
            "cycle": cycle,
            "innings": innings,
            "status": status,
            "teams": teams,
            "updated_at": updated_at,
        }
        if last_seq is not None:
            fields["last_seq"] = last_seq
        if previous_innings is not _UNSET:
            fields["previous_innings"] = previous_innings
        return await self._collection.find_one_and_update(
            {"_id": match_id},
            {"$set": fields},
            return_document=ReturnDocument.AFTER,
        )
