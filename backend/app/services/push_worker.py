"""Non-blocking background worker for wicket Web Push notifications (B1).

Design guarantees:
- ``enqueue_ball(match_id, seq)`` is strictly non-blocking (``put_nowait``) and
  runs AFTER MongoDB commit and WebSocket/Redis broadcasts.
- Only triggers notifications for persisted wicket deliveries (``is_wicket == True``).
- Uses ``push_notifications_sent`` unique index (``event_id``) to guarantee
  at-most-once notification dispatch even under retries or multiple workers.
- Deletes expired/invalid subscriptions (HTTP 404/410) automatically.
- Swallows provider failures safely without ever failing delivery persistence or
  delaying Redis Pub/Sub / WebSocket fan-out.
- Never logs raw endpoint URLs, subscription keys, or VAPID private keys.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.repositories.ball_repository import BallRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.push_repository import PushSubscriptionRepository
from app.services.push_service import (
    ExpiredSubscriptionError,
    PushDeliveryError,
    WebPushProvider,
    build_wicket_event_id,
    build_wicket_notification_payload,
)

logger = logging.getLogger(__name__)


class WicketPushWorker:
    """Asyncio background queue worker dispatching wicket Web Push notifications."""

    def __init__(
        self,
        match_repo: MatchRepository,
        ball_repo: BallRepository,
        push_repo: PushSubscriptionRepository,
        provider: WebPushProvider,
        *,
        max_queue_size: int = 200,
    ) -> None:
        self._match_repo = match_repo
        self._ball_repo = ball_repo
        self._push_repo = push_repo
        self._provider = provider
        self._queue: asyncio.Queue[tuple[str, int] | None] = asyncio.Queue(maxsize=max_queue_size)
        self._queued_keys: set[tuple[str, int]] = set()
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self.running = False

    @property
    def enabled(self) -> bool:
        return bool(self._provider.enabled)

    async def start(self) -> None:
        """Start the background worker task idempotently."""
        if self._task is not None and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self.running = True
        self._task = asyncio.create_task(self._run_loop(), name="wicket-push-worker")
        logger.info("Wicket push worker started (enabled=%s)", self.enabled)

    async def stop(self) -> None:
        """Stop the background worker cleanly during app shutdown."""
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
        logger.info("Wicket push worker stopped")

    def enqueue_ball(self, match_id: str, seq: int) -> bool:
        """Schedule post-commit wicket inspection non-blockingly."""
        if not self.enabled:
            return False
        key = (match_id, int(seq))
        if key in self._queued_keys:
            return False
        try:
            self._queue.put_nowait(key)
            self._queued_keys.add(key)
            return True
        except asyncio.QueueFull:
            logger.warning(
                "Wicket push queue full; skipping match='%s' seq=%d",
                match_id,
                seq,
            )
            return False

    async def process_ball(self, match_id: str, seq: int) -> dict[str, Any]:
        """Inspect one persisted ball and send wicket notifications if applicable.

        Returns a summary dictionary useful for deterministic unit testing.
        """
        stats: dict[str, Any] = {
            "sent": 0,
            "removed": 0,
            "failed": 0,
            "skipped": False,
            "reason": None,
        }
        if not self.enabled:
            stats["skipped"] = True
            stats["reason"] = "disabled"
            return stats

        ball_doc = await self._ball_repo.get_ball_by_seq(match_id, seq)
        if ball_doc is None:
            stats["skipped"] = True
            stats["reason"] = "ball_not_found"
            return stats

        if not bool(ball_doc.get("is_wicket", False)):
            stats["skipped"] = True
            stats["reason"] = "not_wicket"
            return stats

        event_id = build_wicket_event_id(ball_doc)
        claimed = await self._push_repo.try_claim_event(
            event_id=event_id,
            match_id=match_id,
            seq=int(seq),
        )
        if not claimed:
            stats["skipped"] = True
            stats["reason"] = "duplicate"
            return stats

        match_doc = await self._match_repo.find_by_id(match_id)
        payload = build_wicket_notification_payload(ball_doc, match_doc)
        targets = await self._push_repo.find_targets_for_match(match_id)
        if not targets:
            stats["reason"] = "no_subscribers"
            return stats

        for sub in targets:
            endpoint = sub.get("endpoint", "")
            ep_short = str(sub.get("endpoint_hash", ""))[:8]
            try:
                await self._provider.send(sub, payload)
                stats["sent"] += 1
            except ExpiredSubscriptionError:
                if endpoint:
                    await self._push_repo.delete_by_endpoint(endpoint)
                stats["removed"] += 1
                logger.info("Removed expired push subscription (hash=%s)", ep_short)
            except PushDeliveryError as exc:
                stats["failed"] += 1
                logger.warning(
                    "Push delivery failed (hash=%s, reason=%s)",
                    ep_short,
                    type(exc).__name__,
                )
            except Exception as exc:
                stats["failed"] += 1
                logger.warning(
                    "Unexpected push error (hash=%s, reason=%s)",
                    ep_short,
                    type(exc).__name__,
                )

        return stats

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
                        "Wicket push worker failed on match='%s' seq=%d: %s",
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
