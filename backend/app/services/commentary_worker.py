"""Non-blocking background worker for AI ball-by-ball commentary generation.

Design guarantees:
- ``enqueue(match_id, seq)`` is strictly non-blocking (``put_nowait``) and called
  AFTER the ball DB transaction commits and the delivery lock is released.
- Never calls Gemini inside ``record_ball`` or inside any MongoDB transaction.
- Deduplicates queued/in-flight ``(match_id, seq)`` jobs and uses a conditional
  DB update (``commentary_status in ["pending", "failed"]``) so each ball
  receives at most one accepted ``"generated"`` commentary line.
- Broadcasts ``commentary_update`` strictly AFTER persistence succeeds.
- Never modifies scoreboard totals or delivery outcomes.
- On startup, ``recover_pending_commentary`` re-queues ``"pending"`` deliveries
  without regenerating already-completed commentary.
- Shuts down gracefully without hanging app lifespan teardown.
"""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
import logging
from typing import Any

from app.repositories.ball_repository import BallRepository
from app.services.ai_service import AIServiceUnavailableError, CommentaryProvider
from app.ws.manager import ConnectionManager

logger = logging.getLogger(__name__)


def build_delivery_facts(ball_doc: dict[str, Any]) -> dict[str, Any]:
    """Extract ONLY verified, persisted delivery facts for Gemini commentary."""
    snap = ball_doc.get("scoreboard_snapshot") or {}
    return {
        "match_id": str(ball_doc["match_id"]),
        "cycle": int(ball_doc.get("cycle", 1)),
        "innings": int(ball_doc.get("innings", 1)),
        "seq": int(ball_doc["seq"]),
        "over": int(ball_doc["over"]),
        "ball_in_over": int(ball_doc["ball_in_over"]),
        "over_ball_label": str(ball_doc["over_ball_label"]),
        "is_legal": bool(ball_doc["is_legal"]),
        "event_type": str(ball_doc["event_type"]),
        "runs_batter": int(ball_doc.get("runs_batter", 0)),
        "runs_extra": int(ball_doc.get("runs_extra", 0)),
        "runs_total": int(ball_doc.get("runs_total", 0)),
        "extra_type": ball_doc.get("extra_type"),
        "is_wicket": bool(ball_doc.get("is_wicket", False)),
        "wicket_kind": ball_doc.get("wicket_kind"),
        "batter": str(ball_doc["batter"]),
        "bowler": str(ball_doc["bowler"]),
        "scoreboard_after": {
            "runs": int(snap.get("runs", 0)),
            "wickets": int(snap.get("wickets", 0)),
            "overs_display": str(snap.get("overs_display", "0.0")),
            "run_rate": float(snap.get("run_rate", 0.0)),
        },
    }


def _to_iso_utc(value: Any) -> str | None:
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value) if value is not None else None


class CommentaryWorker:
    """Asyncio background queue worker enriching persisted deliveries with AI commentary."""

    def __init__(
        self,
        ball_repo: BallRepository,
        commentary_provider: CommentaryProvider,
        *,
        ws_manager: ConnectionManager | None = None,
        max_queue_size: int = 200,
    ) -> None:
        self._ball_repo = ball_repo
        self._provider = commentary_provider
        self._ws_manager = ws_manager
        self._queue: asyncio.Queue[tuple[str, int] | None] = asyncio.Queue(maxsize=max_queue_size)
        self._queued_keys: set[tuple[str, int]] = set()
        self._recent_lines: dict[str, deque[str]] = {}
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self.running = False

    async def start(self) -> None:
        """Start the background worker task idempotently."""
        if self._task is not None and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self.running = True
        self._task = asyncio.create_task(self._run_loop(), name="commentary-worker")
        logger.info("AI commentary worker started")

    async def stop(self) -> None:
        """Stop the background worker cleanly without blocking shutdown."""
        self._stop_event.set()
        task = self._task
        self._task = None
        if task is not None and not task.done():
            try:
                self._queue.put_nowait(None)
            except asyncio.QueueFull:
                task.cancel()
            try:
                await asyncio.wait_for(task, timeout=2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        self.running = False
        logger.info("AI commentary worker stopped")

    def enqueue(self, match_id: str, seq: int) -> bool:
        """Schedule commentary generation non-blockingly; returns False if deduped or full."""
        key = (match_id, int(seq))
        if key in self._queued_keys:
            return False
        try:
            self._queue.put_nowait(key)
            self._queued_keys.add(key)
            return True
        except asyncio.QueueFull:
            logger.warning(
                "Commentary queue full; leaving match='%s' seq=%d pending for recovery",
                match_id,
                seq,
            )
            return False

    async def recover_pending_commentary(
        self,
        match_id: str,
        *,
        include_failed: bool = False,
        limit: int = 200,
    ) -> int:
        """Re-enqueue deliveries whose commentary is still ``pending`` (and optionally ``failed``)."""
        statuses = ["pending", "failed"] if include_failed else ["pending"]
        docs = await self._ball_repo.find_incomplete_commentary(
            match_id,
            statuses=statuses,
            limit=limit,
        )
        enqueued = 0
        for doc in docs:
            if self.enqueue(match_id, int(doc["seq"])):
                enqueued += 1
        if enqueued:
            logger.info("Recovered %d pending commentary job(s) for match='%s'", enqueued, match_id)
        return enqueued

    async def process_ball(self, match_id: str, seq: int, *, allow_retry_failed: bool = True) -> bool:
        """Process a single ball's commentary end-to-end (DB read -> AI -> DB persist -> WS).

        Returns True if commentary was generated and persisted, False otherwise.
        """
        ball_doc = await self._ball_repo.get_ball_by_seq(match_id, seq)
        if ball_doc is None:
            return False

        current_status = ball_doc.get("commentary_status", "pending")
        if current_status == "generated" or (current_status == "ready" and ball_doc.get("commentary")):
            # Already completed — never regenerate or overwrite accepted commentary.
            return False
        if current_status == "failed" and not allow_retry_failed:
            return False

        facts = build_delivery_facts(ball_doc)
        recent = list(self._recent_lines.get(match_id, ()))
        now = datetime.now(timezone.utc)

        try:
            commentary_text = await self._provider.generate_commentary(
                facts,
                recent_lines=recent,
            )
        except AIServiceUnavailableError:
            await self._ball_repo.save_commentary_if_incomplete(
                match_id,
                seq,
                commentary=None,
                commentary_status="failed",
                commentary_source=getattr(self._provider, "provider_name", "gemini"),
                generated_at=now,
            )
            return False
        except Exception as exc:
            logger.warning(
                "Unexpected commentary error for match='%s' seq=%d: %s",
                match_id,
                seq,
                type(exc).__name__,
            )
            await self._ball_repo.save_commentary_if_incomplete(
                match_id,
                seq,
                commentary=None,
                commentary_status="failed",
                commentary_source=getattr(self._provider, "provider_name", "gemini"),
                generated_at=now,
            )
            return False

        provider_name = getattr(self._provider, "provider_name", "gemini")
        persisted = await self._ball_repo.save_commentary_if_incomplete(
            match_id,
            seq,
            commentary=commentary_text,
            commentary_status="generated",
            commentary_source=provider_name,
            generated_at=now,
        )
        if persisted is None:
            # Another worker already wrote "generated" commentary — skip duplicate broadcast.
            return False

        recent_deque = self._recent_lines.setdefault(match_id, deque(maxlen=6))
        recent_deque.append(commentary_text)

        # Broadcast strictly AFTER successful persistence.
        if self._ws_manager is not None:
            try:
                await self._ws_manager.broadcast_commentary_update(
                    match_id,
                    seq,
                    {
                        "match_id": match_id,
                        "cycle": int(persisted.get("cycle", 1)),
                        "innings": int(persisted.get("innings", 1)),
                        "seq": seq,
                        "over_ball_label": str(persisted.get("over_ball_label", "")),
                        "event_type": str(persisted.get("event_type", "")),
                        "commentary": commentary_text,
                        "commentary_status": "generated",
                        "commentary_source": provider_name,
                        "commentary_generated_at": _to_iso_utc(now),
                    },
                )
            except Exception as exc:
                logger.warning(
                    "WebSocket commentary broadcast failed for match='%s' seq=%d: %s",
                    match_id,
                    seq,
                    type(exc).__name__,
                )
        return True

    async def _run_loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                item = await self._queue.get()
                if item is None:
                    break
                match_id, seq = item
                try:
                    await self.process_ball(match_id, seq)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning(
                        "Commentary worker failed on match='%s' seq=%d: %s",
                        match_id,
                        seq,
                        type(exc).__name__,
                    )
                finally:
                    self._queued_keys.discard(item)
        except asyncio.CancelledError:
            raise
        finally:
            self.running = False
