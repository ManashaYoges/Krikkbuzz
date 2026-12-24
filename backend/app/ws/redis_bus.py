"""Redis Pub/Sub event bus for cross-instance WebSocket fan-out (G1).

Design guarantees:
- MongoDB remains the permanent source of truth; events are published to Redis
  ONLY AFTER MongoDB persistence succeeds.
- Every backend instance has a unique ``instance_id``. Locally originated events
  are broadcast immediately to local WebSocket clients and published to Redis
  with ``origin_id = instance_id`` and a unique ``event_id``.
- When an instance receives its own event back from Redis (``origin_id == self``),
  it drops it to prevent duplicate self-broadcasts.
- A bounded FIFO ``event_id`` cache prevents duplicate delivery of any event type
  even if the broker replays an envelope.
- Uses separate ``redis.asyncio`` connections for publishing and subscribing
  (required by Redis Pub/Sub protocol) with TLS support via ``rediss://``.
- Background listener automatically reconnects with exponential backoff and
  recovers its ``PSUBSCRIBE`` subscription after disconnects.
- If Redis is unreachable at startup or disconnects at runtime, ``publish()``
  fails softly (never raises or loses match data) and the backend continues
  serving local clients in single-instance fallback mode.
- Never logs Redis URLs, hostnames, usernames, passwords, or tokens.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
import json
import logging
import time
from typing import Any, Protocol
import uuid

import redis.asyncio as aioredis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

ENVELOPE_VERSION = 1
MAX_SEEN_EVENT_IDS = 4096
DEFAULT_IDLE_PING_SECONDS = 15.0

EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


class EventBusProtocol(Protocol):
    """Minimal interface used by ``ConnectionManager`` for cross-instance fan-out."""

    instance_id: str

    @property
    def enabled(self) -> bool: ...

    @property
    def connected(self) -> bool: ...

    async def publish(self, match_id: str, event: dict[str, Any]) -> bool: ...


def _safe_error_label(exc: BaseException) -> str:
    """Return a credential- and hostname-free description of an exception for logs."""
    # Redis/socket exception messages routinely embed hostnames, ports, or IPs
    # (e.g. "Error 11001 connecting to <host>:6379"), so log only the class name.
    return type(exc).__name__


def _default_redis_factory(
    url: str,
    *,
    socket_connect_timeout: float,
    socket_timeout: float | None,
    retry_on_timeout: bool = False,
    health_check_interval: int = 30,
) -> aioredis.Redis:
    return aioredis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=socket_connect_timeout,
        socket_timeout=socket_timeout,
        retry_on_timeout=retry_on_timeout,
        health_check_interval=health_check_interval,
    )


class RedisEventBus:
    """Manages Redis Pub/Sub publish, pattern-subscribe, dedupe, and reconnect."""

    def __init__(
        self,
        *,
        redis_url: str,
        channel_prefix: str = "krikbuzz:events",
        instance_id: str = "",
        connect_timeout_seconds: float = 5.0,
        socket_timeout_seconds: float = 5.0,
        reconnect_min_seconds: float = 0.5,
        reconnect_max_seconds: float = 15.0,
        idle_ping_seconds: float = DEFAULT_IDLE_PING_SECONDS,
        max_seen_event_ids: int = MAX_SEEN_EVENT_IDS,
        redis_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._redis_url = redis_url.strip()
        cleaned_prefix = channel_prefix.strip().rstrip(":")
        self._channel_prefix = cleaned_prefix or "krikbuzz:events"
        self.instance_id = instance_id.strip() or uuid.uuid4().hex
        self._connect_timeout = connect_timeout_seconds
        self._socket_timeout = socket_timeout_seconds
        self._reconnect_min = reconnect_min_seconds
        self._reconnect_max = max(reconnect_min_seconds, reconnect_max_seconds)
        self._idle_ping_seconds = idle_ping_seconds
        self._max_seen_event_ids = max(64, max_seen_event_ids)
        self._redis_factory = redis_factory if redis_factory is not None else _default_redis_factory

        self._on_event: EventCallback | None = None
        self._pub_client: Any = None
        self._sub_client: Any = None
        self._pubsub: Any = None

        self._connected = False
        self._started = False
        self._stop_event = asyncio.Event()
        self._reconnect_event = asyncio.Event()
        self._ready_event = asyncio.Event()
        self._listener_task: asyncio.Task[None] | None = None
        self._pub_lock = asyncio.Lock()

        # Bounded FIFO dedupe cache for received envelope event_ids.
        self._seen_event_ids: OrderedDict[str, None] = OrderedDict()

        # Observability counters (helpful for health diagnostics and tests).
        self.published_count: int = 0
        self.publish_failures: int = 0
        self.received_count: int = 0
        self.dropped_self_count: int = 0
        self.dropped_duplicate_count: int = 0
        self.reconnect_count: int = 0
        self._has_connected_once = False

    @property
    def enabled(self) -> bool:
        """True when a Redis URL is configured."""
        return bool(self._redis_url)

    @property
    def connected(self) -> bool:
        """True when the subscriber connection is currently active and subscribed."""
        return self._connected

    @property
    def pattern(self) -> str:
        return f"{self._channel_prefix}:*"

    def channel_for(self, match_id: str) -> str:
        return f"{self._channel_prefix}:{match_id}"

    def set_handler(self, on_event: EventCallback) -> None:
        """Register the local callback invoked for remote match events."""
        self._on_event = on_event

    def _record_event_id(self, event_id: str) -> bool:
        """Return True if ``event_id`` is newly seen; False if it is a duplicate."""
        if event_id in self._seen_event_ids:
            return False
        self._seen_event_ids[event_id] = None
        while len(self._seen_event_ids) > self._max_seen_event_ids:
            self._seen_event_ids.popitem(last=False)
        return True

    def _build_envelope(self, match_id: str, event: dict[str, Any]) -> tuple[str, str]:
        event_id = uuid.uuid4().hex
        envelope = {
            "version": ENVELOPE_VERSION,
            "event_id": event_id,
            "origin_id": self.instance_id,
            "match_id": match_id,
            "published_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "event": event,
        }
        return event_id, json.dumps(envelope, separators=(",", ":"))

    async def start(self, *, wait_ready_timeout: float | None = None) -> bool:
        """Start the Redis Pub/Sub listener loop.

        Returns True if the initial connection & subscription succeeded within
        ``wait_ready_timeout``. Returns False (leaving background retries active)
        if Redis is temporarily unreachable, preserving single-instance fallback.
        """
        if not self.enabled:
            logger.info("Redis Pub/Sub disabled (REDIS_URL not set); running in single-instance mode.")
            return False
        if self._started:
            return self._connected

        self._started = True
        self._stop_event = asyncio.Event()
        self._reconnect_event = asyncio.Event()
        self._ready_event = asyncio.Event()

        self._listener_task = asyncio.create_task(
            self._run_listener_loop(),
            name=f"redis-event-bus-{self.instance_id[:8]}",
        )

        timeout = wait_ready_timeout if wait_ready_timeout is not None else self._connect_timeout
        try:
            await asyncio.wait_for(self._ready_event.wait(), timeout=timeout)
            return self._connected
        except asyncio.TimeoutError:
            logger.warning(
                "Redis Pub/Sub not yet ready after %.1fs; continuing in single-instance fallback while retrying.",
                timeout,
            )
            return False

    async def wait_until_connected(self, timeout: float = 10.0) -> bool:
        """Wait until the subscriber connection is active and subscribed."""
        if self._connected:
            return True
        try:
            await asyncio.wait_for(self._ready_event.wait(), timeout=timeout)
            return self._connected
        except asyncio.TimeoutError:
            return False

    async def stop(self) -> None:
        """Gracefully stop background tasks, unsubscribe, and close Redis clients."""
        if not self._started:
            return
        self._started = False
        self._connected = False
        self._ready_event.clear()
        self._stop_event.set()
        self._reconnect_event.set()

        task = self._listener_task
        self._listener_task = None
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(task, timeout=3.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass

        await self._close_pubsub_and_sub_client()
        await self._close_pub_client()
        logger.info("Redis Pub/Sub stopped cleanly (instance=%s)", self.instance_id[:8])

    async def _close_pub_client(self) -> None:
        client = self._pub_client
        self._pub_client = None
        if client is not None:
            try:
                await asyncio.wait_for(client.aclose(), timeout=2.0)
            except Exception:
                pass

    async def _close_pubsub_and_sub_client(self) -> None:
        pubsub = self._pubsub
        self._pubsub = None
        if pubsub is not None:
            try:
                await asyncio.wait_for(pubsub.punsubscribe(self.pattern), timeout=1.5)
            except Exception:
                pass
            try:
                await asyncio.wait_for(pubsub.aclose(), timeout=2.0)
            except Exception:
                pass

        sub_client = self._sub_client
        self._sub_client = None
        if sub_client is not None:
            try:
                await asyncio.wait_for(sub_client.aclose(), timeout=2.0)
            except Exception:
                pass

    async def _ensure_pub_client(self) -> Any:
        async with self._pub_lock:
            if self._pub_client is None:
                self._pub_client = self._redis_factory(
                    self._redis_url,
                    socket_connect_timeout=self._connect_timeout,
                    socket_timeout=self._socket_timeout,
                    retry_on_timeout=False,
                    health_check_interval=30,
                )
            return self._pub_client

    async def publish(self, match_id: str, event: dict[str, Any]) -> bool:
        """Publish an event envelope to Redis.

        Never raises: returns False if Redis is disabled, disconnected, or fails,
        allowing local clients to keep working in single-instance fallback mode.
        """
        if not self.enabled or self._stop_event.is_set():
            return False
        if not self._connected:
            self.publish_failures += 1
            return False

        _, raw_payload = self._build_envelope(match_id, event)
        channel = self.channel_for(match_id)

        try:
            client = await self._ensure_pub_client()
            await asyncio.wait_for(
                client.publish(channel, raw_payload),
                timeout=self._socket_timeout,
            )
            self.published_count += 1
            return True
        except (RedisError, OSError, asyncio.TimeoutError) as exc:
            self.publish_failures += 1
            logger.warning(
                "Redis publish failed for match='%s' (%s); continuing in fallback mode.",
                match_id,
                _safe_error_label(exc),
            )
            await self._mark_disconnected()
            return False
        except Exception as exc:
            self.publish_failures += 1
            logger.warning(
                "Unexpected Redis publish error for match='%s' (%s); continuing in fallback mode.",
                match_id,
                _safe_error_label(exc),
            )
            await self._mark_disconnected()
            return False

    async def _mark_disconnected(self) -> None:
        self._connected = False
        self._ready_event.clear()
        await self._close_pub_client()
        self._reconnect_event.set()

    async def handle_raw_message(self, raw_data: Any) -> bool:
        """Parse, validate, deduplicate, and dispatch a raw Pub/Sub message payload.

        Returns True if the event was forwarded to the local handler; False if dropped.
        """
        if not isinstance(raw_data, str):
            return False
        try:
            envelope = json.loads(raw_data)
        except (ValueError, TypeError):
            logger.warning("Dropping malformed JSON payload from Redis Pub/Sub.")
            return False

        if not isinstance(envelope, dict):
            return False

        origin_id = envelope.get("origin_id")
        event_id = envelope.get("event_id")
        match_id = envelope.get("match_id")
        event = envelope.get("event")

        if (
            not isinstance(origin_id, str)
            or not origin_id
            or not isinstance(event_id, str)
            or not event_id
            or not isinstance(match_id, str)
            or not match_id
            or not isinstance(event, dict)
        ):
            logger.warning("Dropping invalid event envelope from Redis Pub/Sub.")
            return False

        # Never re-broadcast events originated by this instance.
        if origin_id == self.instance_id:
            self.dropped_self_count += 1
            return False

        # Deduplicate repeated envelopes (by event_id).
        if not self._record_event_id(event_id):
            self.dropped_duplicate_count += 1
            return False

        self.received_count += 1
        if self._on_event is not None:
            await self._on_event(match_id, event)
        return True

    async def _connect_and_subscribe(self) -> None:
        await self._close_pubsub_and_sub_client()
        await self._close_pub_client()

        pub_client = await self._ensure_pub_client()
        pong = await asyncio.wait_for(pub_client.ping(), timeout=self._connect_timeout)
        if not pong:
            raise ConnectionError("Redis PING returned falsy response")

        sub_client = self._redis_factory(
            self._redis_url,
            socket_connect_timeout=self._connect_timeout,
            socket_timeout=None,
            retry_on_timeout=False,
            health_check_interval=30,
        )
        self._sub_client = sub_client
        pubsub = sub_client.pubsub()
        self._pubsub = pubsub
        await asyncio.wait_for(pubsub.psubscribe(self.pattern), timeout=self._connect_timeout)

        # Wait for psubscribe confirmation frame before declaring connected.
        deadline = time.monotonic() + self._connect_timeout
        confirmed = False
        while time.monotonic() < deadline and not self._stop_event.is_set():
            remaining = max(0.1, deadline - time.monotonic())
            msg = await asyncio.wait_for(
                pubsub.get_message(ignore_subscribe_messages=False, timeout=min(1.0, remaining)),
                timeout=min(2.0, remaining + 0.5),
            )
            if (
                msg
                and msg.get("type") == "psubscribe"
                and (msg.get("channel") == self.pattern or msg.get("pattern") == self.pattern)
            ):
                confirmed = True
                break
        if not confirmed:
            raise TimeoutError("Did not receive Redis PSUBSCRIBE confirmation")

        if self._has_connected_once:
            self.reconnect_count += 1
            logger.info(
                "Redis Pub/Sub reconnected and resubscribed (instance=%s, reconnects=%d)",
                self.instance_id[:8],
                self.reconnect_count,
            )
        else:
            self._has_connected_once = True
            logger.info(
                "Redis Pub/Sub connected and subscribed (instance=%s)",
                self.instance_id[:8],
            )

        self._reconnect_event.clear()
        self._connected = True
        self._ready_event.set()

    async def _sleep_interruptible(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def _run_listener_loop(self) -> None:
        backoff = self._reconnect_min
        while not self._stop_event.is_set():
            try:
                await self._connect_and_subscribe()
                backoff = self._reconnect_min
                last_activity = time.monotonic()

                while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                    pubsub = self._pubsub
                    if pubsub is None:
                        raise ConnectionError("Redis pubsub handle unexpectedly closed")

                    msg = await asyncio.wait_for(
                        pubsub.get_message(ignore_subscribe_messages=True, timeout=0.5),
                        timeout=self._socket_timeout,
                    )
                    if msg is not None:
                        last_activity = time.monotonic()
                        msg_type = msg.get("type")
                        if msg_type == "pmessage":
                            await self.handle_raw_message(msg.get("data"))
                        elif msg_type == "pong":
                            continue
                    elif time.monotonic() - last_activity >= self._idle_ping_seconds:
                        await asyncio.wait_for(pubsub.ping(), timeout=self._socket_timeout)
                        last_activity = time.monotonic()

            except asyncio.CancelledError:
                raise
            except (RedisError, OSError, asyncio.TimeoutError, ConnectionError) as exc:
                self._connected = False
                self._ready_event.clear()
                if not self._stop_event.is_set():
                    logger.warning(
                        "Redis Pub/Sub connection lost (%s); retrying in %.1fs.",
                        _safe_error_label(exc),
                        backoff,
                    )
                    await self._close_pubsub_and_sub_client()
                    await self._close_pub_client()
                    await self._sleep_interruptible(backoff)
                    backoff = min(self._reconnect_max, backoff * 2.0)
            except Exception as exc:
                self._connected = False
                self._ready_event.clear()
                if not self._stop_event.is_set():
                    logger.warning(
                        "Unexpected Redis Pub/Sub listener error (%s); retrying in %.1fs.",
                        _safe_error_label(exc),
                        backoff,
                    )
                    await self._close_pubsub_and_sub_client()
                    await self._close_pub_client()
                    await self._sleep_interruptible(backoff)
                    backoff = min(self._reconnect_max, backoff * 2.0)
            else:
                if self._reconnect_event.is_set() and not self._stop_event.is_set():
                    self._reconnect_event.clear()
                    await self._close_pubsub_and_sub_client()
                    await self._close_pub_client()
                    await self._sleep_interruptible(backoff)
                    backoff = min(self._reconnect_max, backoff * 2.0)

        self._connected = False
        self._ready_event.clear()
