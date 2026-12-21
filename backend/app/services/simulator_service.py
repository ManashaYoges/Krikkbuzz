"""Automatic continuous demo match simulator background service."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
import random

from app.services.cricket_rules import DEMO_MATCH_ID
from app.services.match_service import MatchService

logger = logging.getLogger(__name__)

SleepFn = Callable[[float], Awaitable[None]]


class DemoSimulatorService:
    """Generates live deliveries for ``demo`` continuously via ``MatchService``."""

    def __init__(
        self,
        match_service: MatchService,
        *,
        match_id: str = DEMO_MATCH_ID,
        interval_seconds: float = 3.0,
        sleep_fn: SleepFn | None = None,
        rng: random.Random | None = None,
        on_status_change: Callable[[bool], None] | None = None,
        error_backoff_seconds: float = 1.0,
    ) -> None:
        if interval_seconds <= 0 or interval_seconds > 3.0:
            raise ValueError("interval_seconds must be > 0 and <= 3.0.")
        self._match_service = match_service
        self.match_id = match_id
        self.interval_seconds = interval_seconds
        self._sleep_fn: SleepFn = sleep_fn if sleep_fn is not None else asyncio.sleep
        self._rng = rng
        self._on_status_change = on_status_change
        self._error_backoff_seconds = error_backoff_seconds

        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self.running = False
        self.consecutive_errors = 0

    def _set_running(self, value: bool) -> None:
        self.running = value
        if self._on_status_change is not None:
            self._on_status_change(value)

    async def start(self) -> None:
        """Start the background loop idempotently (safe if called twice)."""
        if self._task is not None and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self._set_running(True)
        self._task = asyncio.create_task(self._run_loop(), name=f"simulator-{self.match_id}")
        logger.info(
            "Demo simulator started for match '%s' (interval=%.2fs)",
            self.match_id,
            self.interval_seconds,
        )

    async def stop(self) -> None:
        """Request graceful stop and await task completion cleanly."""
        self._stop_event.set()
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._set_running(False)
        logger.info("Demo simulator stopped for match '%s'", self.match_id)

    async def tick(self) -> None:
        """Generate and persist a single delivery using the shared core match engine."""
        await self._match_service.record_ball(
            self.match_id,
            request=None,
            source="simulator",
            rng=self._rng,
        )

    async def _run_loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                try:
                    await self.tick()
                    self.consecutive_errors = 0
                    await self._sleep_fn(self.interval_seconds)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.consecutive_errors += 1
                    logger.error(
                        "Simulator tick failed for match '%s' (consecutive=%d): %s",
                        self.match_id,
                        self.consecutive_errors,
                        type(exc).__name__,
                    )
                    await self._sleep_fn(self._error_backoff_seconds)
        except asyncio.CancelledError:
            raise
        finally:
            self._set_running(False)
