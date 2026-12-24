"""WebSocket ConnectionManager with zero-gap, zero-duplicate replay.

Implements the register-first, buffer-during-replay state machine defined in
``WEBSOCKET_DESIGN.md``:

1. Register socket in ``replaying`` mode with an empty buffer BEFORE querying MongoDB.
2. Any live broadcast arriving during replay is appended to ``replay_buffer`` (never dropped).
3. Enqueue ``sync_start`` and missed persisted balls (``seq > since``, ascending) directly
   to the per-client FIFO outbound queue.
4. Under ``state_lock``, deduplicate and flush ``replay_buffer`` into the outbound queue,
   enqueue ``replay_complete``, and atomically switch ``mode`` to ``live``.
5. A single writer task per client drains the outbound queue so frames never interleave
   and slow/stalled clients cannot block broadcasters or the match simulator.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
import time
from typing import Any, Literal

from fastapi import WebSocket

logger = logging.getLogger(__name__)

def _is_int_seq(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


MAX_OUTBOUND_QUEUE_SIZE = 250
MAX_REPLAY_BATCH_SIZE = 500
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 25.0
DEFAULT_HEARTBEAT_TIMEOUT_SECONDS = 75.0


def build_ws_event(
    *,
    event_type: str,
    match_id: str,
    data: dict[str, Any] | None = None,
    seq: int | None = None,
    replayed: bool = False,
) -> dict[str, Any]:
    """Construct a JSON-serializable WebSocket event envelope."""
    return {
        "type": event_type,
        "match_id": match_id,
        "seq": seq,
        "replayed": replayed,
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "data": data if data is not None else {},
    }


@dataclass(eq=False)
class ClientConnection:
    """State owned by a single active WebSocket connection."""

    websocket: WebSocket
    match_id: str
    user_id: str | None = None
    mode: Literal["replaying", "live"] = "replaying"
    replay_buffer: list[dict[str, Any]] = field(default_factory=list)
    last_live_ball_seq: int = 0
    outbound: asyncio.Queue[dict[str, Any] | None] = field(
        default_factory=lambda: asyncio.Queue(maxsize=MAX_OUTBOUND_QUEUE_SIZE)
    )
    state_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    writer_task: asyncio.Task[None] | None = None
    last_pong_at: float = field(default_factory=time.monotonic)
    closed: bool = False
    evicted: bool = False


class ConnectionManager:
    """Manages per-match WebSocket rooms, replay buffers, and safe broadcasting."""

    def __init__(
        self,
        *,
        max_queue_size: int = MAX_OUTBOUND_QUEUE_SIZE,
        heartbeat_interval_seconds: float = DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
        heartbeat_timeout_seconds: float = DEFAULT_HEARTBEAT_TIMEOUT_SECONDS,
        event_bus: Any = None,
    ) -> None:
        self._rooms: dict[str, set[ClientConnection]] = {}
        self._rooms_lock = asyncio.Lock()
        self._max_queue_size = max_queue_size
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.heartbeat_timeout_seconds = heartbeat_timeout_seconds
        self._event_bus = event_bus

    def bind_event_bus(self, event_bus: Any) -> None:
        """Attach an optional cross-instance Pub/Sub bus (e.g. ``RedisEventBus``)."""
        self._event_bus = event_bus
        if event_bus is not None and hasattr(event_bus, "set_handler"):
            event_bus.set_handler(self.broadcast_local)

    def room_size(self, match_id: str) -> int:
        """Return active connection count for a match room."""
        return len(self._rooms.get(match_id, ()))

    async def register(
        self,
        websocket: WebSocket,
        match_id: str,
        *,
        user_id: str | None = None,
    ) -> ClientConnection:
        """Register an accepted socket in ``replaying`` mode BEFORE DB replay query."""
        conn = ClientConnection(
            websocket=websocket,
            match_id=match_id,
            user_id=user_id,
            mode="replaying",
            outbound=asyncio.Queue(maxsize=self._max_queue_size),
        )
        conn.writer_task = asyncio.create_task(self._writer_loop(conn))
        async with self._rooms_lock:
            self._rooms.setdefault(match_id, set()).add(conn)
        return conn

    async def unregister(self, conn: ClientConnection) -> None:
        """Remove a socket from its room and shut down its writer task cleanly."""
        if conn.closed:
            return
        conn.closed = True

        async with self._rooms_lock:
            room = self._rooms.get(conn.match_id)
            if room is not None:
                room.discard(conn)
                if not room:
                    del self._rooms[conn.match_id]

        # Signal writer to drain remaining sentinel cleanly or cancel if blocked.
        if conn.writer_task is not None and not conn.writer_task.done():
            try:
                conn.outbound.put_nowait(None)
            except asyncio.QueueFull:
                conn.writer_task.cancel()
            try:
                await asyncio.wait_for(conn.writer_task, timeout=2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                conn.writer_task.cancel()
                try:
                    await conn.writer_task
                except (asyncio.CancelledError, Exception):
                    pass

    def enqueue_direct(self, conn: ClientConnection, event: dict[str, Any]) -> bool:
        """Enqueue a frame onto ``conn.outbound`` without blocking broadcasters."""
        if conn.closed or conn.evicted:
            return False
        try:
            conn.outbound.put_nowait(event)
            return True
        except asyncio.QueueFull:
            conn.evicted = True
            logger.warning(
                "Evicting slow WebSocket client for match '%s' (outbound queue full)",
                conn.match_id,
            )
            asyncio.create_task(self._evict_slow_client(conn))
            return False

    async def enqueue_replay(
        self,
        conn: ClientConnection,
        event: dict[str, Any],
        *,
        timeout_seconds: float = 5.0,
    ) -> bool:
        """Enqueue a historical replay frame with backpressure so large replays don't evict.

        Only used while ``conn.mode == "replaying"`` and outside ``state_lock``, so live
        broadcasters keep appending to ``conn.replay_buffer`` without blocking.
        """
        if conn.closed or conn.evicted:
            return False
        try:
            await asyncio.wait_for(conn.outbound.put(event), timeout=timeout_seconds)
            return True
        except (asyncio.TimeoutError, asyncio.CancelledError):
            conn.evicted = True
            logger.warning(
                "Evicting stalled WebSocket client during replay for match '%s'",
                conn.match_id,
            )
            asyncio.create_task(self._evict_slow_client(conn))
            return False

    async def wait_for_outbound_drain(
        self,
        conn: ClientConnection,
        *,
        timeout_seconds: float = 5.0,
    ) -> bool:
        """Wait briefly for queued replay frames to drain before flushing the live buffer."""
        deadline = time.monotonic() + timeout_seconds
        while not conn.closed and not conn.evicted and not conn.outbound.empty():
            if time.monotonic() >= deadline:
                conn.evicted = True
                asyncio.create_task(self._evict_slow_client(conn))
                return False
            await asyncio.sleep(0.005)
        return not conn.closed and not conn.evicted

    async def _evict_slow_client(self, conn: ClientConnection) -> None:
        try:
            await conn.websocket.close(code=1011, reason="Slow consumer; reconnect with since=lastSeq")
        except Exception:
            pass
        await self.unregister(conn)

    async def flush_and_go_live(
        self,
        conn: ClientConnection,
        *,
        sent_ball_seqs: set[int],
        highest_sent_seq: int,
        since: int = 0,
    ) -> int:
        """Deduplicate buffered events, flush them to outbound, and switch to live mode.

        Returns the highest ball ``seq`` queued for the client through replay completion.
        """
        async with conn.state_lock:
            seen_seqs = set(sent_ball_seqs)
            floor_seq = max(highest_sent_seq, max(0, since))

            # Separate buffered ball events to guarantee ascending order among balls
            # while keeping causal ordering of non-ball events (e.g., match_cycle_reset).
            buffered_ball_seqs = sorted(
                {
                    int(ev["seq"])
                    for ev in conn.replay_buffer
                    if ev.get("type") == "ball" and _is_int_seq(ev.get("seq"))
                }
            )
            ball_iter_order = [s for s in buffered_ball_seqs if s not in seen_seqs and s > floor_seq]
            pending_balls_by_seq: dict[int, dict[str, Any]] = {}
            ordered_events: list[dict[str, Any]] = []

            for ev in conn.replay_buffer:
                if ev.get("type") == "ball" and _is_int_seq(ev.get("seq")):
                    seq_val = int(ev["seq"])
                    if seq_val in seen_seqs or seq_val <= floor_seq:
                        continue
                    if seq_val not in pending_balls_by_seq:
                        pending_balls_by_seq[seq_val] = ev
                        ordered_events.append(ev)
                else:
                    ordered_events.append(ev)

            # Reorder any ball slots strictly ascending in case of out-of-order insertion.
            ball_positions = [i for i, ev in enumerate(ordered_events) if ev.get("type") == "ball"]
            for pos, seq_val in zip(ball_positions, ball_iter_order, strict=False):
                ordered_events[pos] = pending_balls_by_seq[seq_val]

            for ev in ordered_events:
                if ev.get("type") == "ball" and _is_int_seq(ev.get("seq")):
                    seq_val = int(ev["seq"])
                    seen_seqs.add(seq_val)
                    floor_seq = max(floor_seq, seq_val)
                frame = dict(ev)
                frame["replayed"] = False
                self.enqueue_direct(conn, frame)

            conn.replay_buffer.clear()
            conn.last_live_ball_seq = floor_seq
            conn.mode = "live"

            self.enqueue_direct(
                conn,
                build_ws_event(
                    event_type="replay_complete",
                    match_id=conn.match_id,
                    seq=floor_seq,
                    replayed=False,
                    data={"last_seq": floor_seq},
                ),
            )
            return floor_seq

    async def broadcast_local(self, match_id: str, event: dict[str, Any]) -> None:
        """Broadcast an event only to sockets connected to THIS instance for ``match_id``.

        Connections currently in ``replaying`` mode receive the event in their
        buffer so nothing is lost during catch-up. In ``live`` mode, ``ball``
        events are guarded by a strictly monotonic per-connection sequence check
        to drop duplicates or backwards out-of-order deliveries. Slow or broken
        connections never block healthy clients or the match simulator.
        """
        async with self._rooms_lock:
            targets = list(self._rooms.get(match_id, ()))

        is_ball = event.get("type") == "ball" and _is_int_seq(event.get("seq"))
        ball_seq = int(event["seq"]) if is_ball else None

        for conn in targets:
            if conn.closed or conn.evicted:
                continue
            async with conn.state_lock:
                if conn.mode == "replaying":
                    if len(conn.replay_buffer) >= self._max_queue_size:
                        conn.evicted = True
                        logger.warning(
                            "Evicting slow replaying client for match '%s' (buffer overflow)",
                            match_id,
                        )
                        asyncio.create_task(self._evict_slow_client(conn))
                    else:
                        conn.replay_buffer.append(event)
                else:
                    if is_ball and ball_seq is not None:
                        if ball_seq <= conn.last_live_ball_seq:
                            logger.debug(
                                "Dropping duplicate/out-of-order ball seq=%d (last=%d) for match '%s'",
                                ball_seq,
                                conn.last_live_ball_seq,
                                match_id,
                            )
                            continue
                        conn.last_live_ball_seq = ball_seq
                    self.enqueue_direct(conn, event)

    async def broadcast(self, match_id: str, event: dict[str, Any]) -> None:
        """Broadcast an event locally and publish to Redis Pub/Sub when attached.

        Local delivery happens immediately so single-instance fallback works even
        when Redis is unavailable; the Redis bus drops self-originated echoes via
        ``origin_id`` so local clients never receive duplicates.
        """
        await self.broadcast_local(match_id, event)
        if self._event_bus is not None:
            await self._event_bus.publish(match_id, event)

    async def broadcast_ball(
        self,
        match_id: str,
        ball: dict[str, Any],
        *,
        cycle_reset_data: dict[str, Any] | None = None,
    ) -> None:
        """Broadcast a newly persisted delivery (and optional cycle rollover notice)."""
        seq = int(ball["seq"])
        await self.broadcast(
            match_id,
            build_ws_event(
                event_type="ball",
                match_id=match_id,
                seq=seq,
                replayed=False,
                data=ball,
            ),
        )
        if cycle_reset_data is not None:
            await self.broadcast(
                match_id,
                build_ws_event(
                    event_type="match_cycle_reset",
                    match_id=match_id,
                    seq=seq,
                    replayed=False,
                    data=cycle_reset_data,
                ),
            )

    async def broadcast_prediction_settled(
        self,
        match_id: str,
        summary: dict[str, Any],
    ) -> None:
        """Broadcast an over settlement summary after predictions commit."""
        await self.broadcast(
            match_id,
            build_ws_event(
                event_type="prediction_settled",
                match_id=match_id,
                seq=None,
                replayed=False,
                data=summary,
            ),
        )

    async def broadcast_leaderboard_update(
        self,
        match_id: str,
        payload: dict[str, Any],
    ) -> None:
        """Broadcast updated public leaderboard rankings after settlement."""
        await self.broadcast(
            match_id,
            build_ws_event(
                event_type="leaderboard_update",
                match_id=match_id,
                seq=None,
                replayed=False,
                data=payload,
            ),
        )

    async def broadcast_chat_message(
        self,
        match_id: str,
        message: dict[str, Any],
    ) -> None:
        """Broadcast an accepted, moderated chat message to the match's room."""
        await self.broadcast(
            match_id,
            build_ws_event(
                event_type="chat_message",
                match_id=match_id,
                seq=None,
                replayed=False,
                data=message,
            ),
        )

    async def broadcast_commentary_update(
        self,
        match_id: str,
        seq: int,
        payload: dict[str, Any],
    ) -> None:
        """Broadcast persisted AI commentary for an existing delivery sequence."""
        await self.broadcast(
            match_id,
            build_ws_event(
                event_type="commentary_update",
                match_id=match_id,
                seq=int(seq),
                replayed=False,
                data=payload,
            ),
        )

    async def close_all(self) -> None:
        """Gracefully close all active WebSocket connections during app shutdown."""
        async with self._rooms_lock:
            all_conns = [conn for room in self._rooms.values() for conn in room]
        for conn in all_conns:
            try:
                await conn.websocket.close(code=1001, reason="Server shutting down")
            except Exception:
                pass
            await self.unregister(conn)

    async def _writer_loop(self, conn: ClientConnection) -> None:
        """Single outbound frame writer per socket ensuring strict ordering."""
        try:
            while True:
                item = await conn.outbound.get()
                if item is None:
                    break
                await conn.websocket.send_json(item)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug(
                "WebSocket send failed for match '%s': %s",
                conn.match_id,
                type(exc).__name__,
            )
        finally:
            conn.evicted = True
