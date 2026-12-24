"""Data access layer for the ``innings_summaries`` MongoDB collection (G2)."""

from __future__ import annotations

from typing import Any


class InningsSummaryRepository:
    """Stores and retrieves cached AI innings highlights keyed by (match_id, cycle, innings)."""

    def __init__(self, db: Any) -> None:
        self._collection = db.innings_summaries

    async def find_summary(
        self,
        match_id: str,
        cycle: int,
        innings: int,
    ) -> dict[str, Any] | None:
        """Return the cached summary document for ``(match_id, cycle, innings)``, or ``None``."""
        return await self._collection.find_one(
            {
                "match_id": match_id,
                "cycle": int(cycle),
                "innings": int(innings),
            }
        )

    async def upsert_summary(self, document: dict[str, Any]) -> dict[str, Any]:
        """Persist a validated summary document idempotently.

        Only replaces an existing summary when the new snapshot covers at least
        as many deliveries (``grounded_on_seq`` >= stored), so slower concurrent
        writers can never overwrite fresher highlights.
        """
        match_id = str(document["match_id"])
        cycle = int(document["cycle"])
        innings = int(document["innings"])
        new_seq = int(document["grounded_on_seq"])

        existing = await self.find_summary(match_id, cycle, innings)
        if existing is not None and int(existing.get("grounded_on_seq", 0)) > new_seq:
            return existing

        fields = {
            k: v
            for k, v in document.items()
            if k not in ("_id", "match_id", "cycle", "innings")
        }
        await self._collection.update_one(
            {
                "match_id": match_id,
                "cycle": cycle,
                "innings": innings,
            },
            {"$set": fields},
            upsert=True,
        )
        saved = await self.find_summary(match_id, cycle, innings)
        return saved if saved is not None else document
