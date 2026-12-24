"""Stage 2 (G1) Redis Pub/Sub unit tests and real two-instance integration tests.

- Unit tests run deterministically with no network dependency.
- Integration tests marked ``@pytest.mark.redis`` connect to the real TLS Redis
  configured in ``backend/.env`` using a unique isolated channel prefix and an
  isolated MongoDB database (``krikbuzz_live_test_stage2_redis``). They NEVER
  read or modify ``krikbuzz_live``, and never print credentials or URLs.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlparse
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest
import redis.asyncio as aioredis
from redis.asyncio.connection import SSLConnection
from redis.exceptions import ConnectionError as RedisConnectionError
import websockets

from app.core.config import Settings, get_settings
from app.core.database import DatabaseManager, ensure_indexes
from app.core.logging import redact_sensitive_text
from app.main import create_app
from app.models.match import SimulateBallRequest
from app.ws.manager import ConnectionManager, build_ws_event
from app.ws.redis_bus import RedisEventBus, _safe_error_label
from tests.conftest import (
    TEST_ADMIN_EMAIL,
    TEST_ADMIN_PASSWORD,
    TEST_JWT_SECRET,
    FakeDatabase,
    FakeDatabaseManager,
)

ISOLATED_REDIS_TEST_DB = "krikbuzz_live_test_stage2_redis"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def _clear_isolated_collections(db) -> None:
    for name in ("users", "matches", "balls", "predictions", "leaderboard", "chat_messages", "chat_rate_limits"):
        await db[name].delete_many({})


async def _recv_until_replay_complete_ws(ws, timeout: float = 10.0) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        raw = await asyncio.wait_for(ws.recv(), timeout=max(0.2, deadline - time.monotonic()))
        msg = json.loads(raw)
        if msg.get("type") == "ping":
            await ws.send(json.dumps({"type": "pong"}))
            continue
        frames.append(msg)
        if msg.get("type") == "replay_complete":
            return frames
    raise TimeoutError("Did not receive replay_complete before timeout")


async def _recv_next_ball_ws(ws, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        raw = await asyncio.wait_for(ws.recv(), timeout=max(0.2, deadline - time.monotonic()))
        msg = json.loads(raw)
        if msg.get("type") == "ping":
            await ws.send(json.dumps({"type": "pong"}))
            continue
        if msg.get("type") == "ball":
            return msg
    raise TimeoutError("Did not receive expected ball frame before timeout")


# ---------------------------------------------------------------------------
# Unit tests (no external Redis / MongoDB required)
# ---------------------------------------------------------------------------


async def test_redis_bus_disabled_single_instance_fallback() -> None:
    bus = RedisEventBus(redis_url="")
    assert bus.enabled is False
    assert bus.connected is False
    assert await bus.start() is False
    assert await bus.publish("demo", build_ws_event(event_type="ball", match_id="demo", seq=1)) is False
    await bus.stop()


async def test_redis_bus_drops_self_and_duplicate_envelopes_and_malformed() -> None:
    received: list[tuple[str, dict[str, Any]]] = []

    async def on_event(match_id: str, event: dict[str, Any]) -> None:
        received.append((match_id, event))

    bus = RedisEventBus(redis_url="", instance_id="inst-a")
    bus.set_handler(on_event)

    # Self-originated envelope must be dropped.
    self_env = json.dumps(
        {
            "version": 1,
            "event_id": "evt-self-1",
            "origin_id": "inst-a",
            "match_id": "demo",
            "event": build_ws_event(event_type="ball", match_id="demo", seq=1),
        }
    )
    assert await bus.handle_raw_message(self_env) is False
    assert bus.dropped_self_count == 1

    # Remote envelope is accepted once, duplicate event_id is dropped.
    remote_env = json.dumps(
        {
            "version": 1,
            "event_id": "evt-remote-1",
            "origin_id": "inst-b",
            "match_id": "demo",
            "event": build_ws_event(event_type="ball", match_id="demo", seq=2),
        }
    )
    assert await bus.handle_raw_message(remote_env) is True
    assert await bus.handle_raw_message(remote_env) is False
    assert bus.received_count == 1
    assert bus.dropped_duplicate_count == 1

    # Malformed / incomplete payloads are dropped safely.
    assert await bus.handle_raw_message("not-json") is False
    assert await bus.handle_raw_message(json.dumps({"origin_id": "inst-b"})) is False
    assert len(received) == 1
    assert received[0][1]["seq"] == 2


def test_redis_bus_redacts_urls_and_credentials_in_logs() -> None:
    fake_url = "rediss://default:super-secret-token@example-host.upstash.io:6379"
    masked = redact_sensitive_text(f"Connection failed for {fake_url}")
    assert "super-secret-token" not in masked
    assert "example-host.upstash.io" not in masked
    assert "[REDACTED_REDIS_URL]" in masked

    err_label = _safe_error_label(RuntimeError(f"auth failed on {fake_url}"))
    assert "super-secret-token" not in err_label
    assert "example-host.upstash.io" not in err_label


async def test_connection_manager_drops_duplicate_and_out_of_order_live_balls() -> None:
    class RecordingWS:
        def __init__(self) -> None:
            self.sent: list[dict[str, Any]] = []

        async def send_json(self, data: dict[str, Any]) -> None:
            self.sent.append(data)

        async def close(self, code: int = 1000, reason: str = "") -> None:
            pass

    ws = RecordingWS()
    manager = ConnectionManager()
    conn = await manager.register(ws, "demo")  # type: ignore[arg-type]
    await manager.flush_and_go_live(conn, sent_ball_seqs={1, 2}, highest_sent_seq=2, since=0)

    # Duplicate seq=2, stale seq=1, valid seq=3, duplicate seq=3, valid seq=5, out-of-order seq=4, valid seq=6.
    for seq_val in (2, 1, 3, 3, 5, 4, 6):
        await manager.broadcast_local(
            "demo",
            build_ws_event(event_type="ball", match_id="demo", seq=seq_val, data={"seq": seq_val}),
        )

    await manager.unregister(conn)
    ball_seqs = [m["seq"] for m in ws.sent if m["type"] == "ball"]
    assert ball_seqs == [3, 5, 6]


async def test_connection_manager_allows_commentary_update_for_earlier_seq() -> None:
    class RecordingWS:
        def __init__(self) -> None:
            self.sent: list[dict[str, Any]] = []

        async def send_json(self, data: dict[str, Any]) -> None:
            self.sent.append(data)

        async def close(self, code: int = 1000, reason: str = "") -> None:
            pass

    ws = RecordingWS()
    manager = ConnectionManager()
    conn = await manager.register(ws, "demo")  # type: ignore[arg-type]
    await manager.flush_and_go_live(conn, sent_ball_seqs={1, 2}, highest_sent_seq=2, since=0)

    # Commentary for earlier seq=1 MUST still be delivered even though last_live_ball_seq=2.
    await manager.broadcast_local(
        "demo",
        build_ws_event(event_type="commentary_update", match_id="demo", seq=1, data={"commentary": "Great shot!"}),
    )
    await manager.unregister(conn)
    commentary_frames = [m for m in ws.sent if m["type"] == "commentary_update"]
    assert len(commentary_frames) == 1
    assert commentary_frames[0]["seq"] == 1


async def test_persist_before_publish_never_publishes_on_db_failure() -> None:
    published: list[tuple[str, dict[str, Any]]] = []

    class RecordingBus:
        instance_id = "rec-bus"
        enabled = True
        connected = True

        def set_handler(self, handler) -> None:
            pass

        async def start(self) -> bool:
            return True

        async def stop(self) -> None:
            pass

        async def publish(self, match_id: str, event: dict[str, Any]) -> bool:
            published.append((match_id, event))
            return True

    fake_db = FakeDatabase(ping_ok=True)
    settings = Settings(
        APP_ENV="test",
        JWT_SECRET_KEY=TEST_JWT_SECRET,
        SIMULATOR_ENABLED=False,
        COMMENTARY_ENABLED=False,
        REDIS_URL="",
        LOG_LEVEL="WARNING",
    )
    bus = RecordingBus()
    app = create_app(
        settings_override=settings,
        db_manager_override=FakeDatabaseManager(fake_db),
        event_bus_override=bus,  # type: ignore[arg-type]
        start_simulator=False,
    )
    async with app.router.lifespan_context(app):
        # Force DB write failure during insert_ball -> transaction rolls back -> nothing published.
        orig_insert = app.state.ball_repo.insert_ball

        async def failing_insert(*args, **kwargs):
            raise RuntimeError("Simulated MongoDB write failure")

        app.state.ball_repo.insert_ball = failing_insert
        with pytest.raises(RuntimeError, match="Simulated MongoDB write failure"):
            await app.state.match_service.record_ball("demo", SimulateBallRequest(event_type="six"))
        assert published == []

        # Restore DB insert -> succeeds -> publishes exactly once AFTER persistence.
        app.state.ball_repo.insert_ball = orig_insert
        resp = await app.state.match_service.record_ball("demo", SimulateBallRequest(event_type="four"))
        assert resp.ball.seq == 1
        assert len(published) == 1
        assert published[0][1]["type"] == "ball"
        assert published[0][1]["seq"] == 1


def test_single_instance_fallback_when_redis_publish_fails() -> None:
    fake_db = FakeDatabase(ping_ok=True)
    settings = Settings(
        APP_ENV="test",
        JWT_SECRET_KEY=TEST_JWT_SECRET,
        SEED_ADMIN_EMAIL=TEST_ADMIN_EMAIL,
        SEED_ADMIN_PASSWORD=TEST_ADMIN_PASSWORD,
        SIMULATOR_ENABLED=False,
        COMMENTARY_ENABLED=False,
        REDIS_URL="",
        LOG_LEVEL="WARNING",
    )

    class FailingPubClient:
        async def publish(self, channel: str, payload: str) -> int:
            raise RedisConnectionError("Simulated Redis outage")

        async def aclose(self) -> None:
            pass

    bus = RedisEventBus(redis_url="rediss://invalid.example.invalid:6379", instance_id="inst-fallback")
    bus._connected = True
    bus._pub_client = FailingPubClient()
    # Prevent actual background network attempts in this unit test.
    bus._stop_event = asyncio.Event()

    app = create_app(
        settings_override=settings,
        db_manager_override=FakeDatabaseManager(fake_db),
        event_bus_override=bus,
        start_simulator=False,
    )
    # Override start() so lifespan doesn't try to dial the dummy URL.
    async def noop_start() -> bool:
        return False

    bus.start = noop_start  # type: ignore[method-assign]

    with TestClient(app) as client:
        login = client.post(
            "/api/auth/login",
            json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
        )
        token = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            ws.send_json({"type": "auth", "token": token})
            while ws.receive_json()["type"] != "replay_complete":
                pass

            # Simulate ball while Redis publish fails -> HTTP 201, DB saved, local WS gets ball!
            resp = client.post("/api/matches/demo/simulate", json={"event_type": "six"}, headers=headers)
            assert resp.status_code == 201
            assert resp.json()["ball"]["seq"] == 1

            frame = ws.receive_json()
            assert frame["type"] == "ball"
            assert frame["seq"] == 1
            assert bus.publish_failures >= 1
            assert bus.connected is False

        # Health endpoint remains 200 ok in fallback mode while reporting redis disconnected.
        health = client.get("/api/health").json()
        assert health["status"] == "ok"
        assert health["database"] == "connected"
        assert health["redis"]["enabled"] is True
        assert health["redis"]["connected"] is False

        # Persisted match data is intact in MongoDB.
        balls = client.get("/api/matches/demo/balls?since=0", headers=headers).json()["balls"]
        assert [b["seq"] for b in balls] == [1]


async def test_redis_bus_reconnects_after_disconnect() -> None:
    state = {"disconnect_once": True, "messages": asyncio.Queue(), "sub_count": 0}

    class FakePubSub:
        def __init__(self, pattern_ref: dict[str, str]) -> None:
            self._pattern_ref = pattern_ref
            self._sub_sent = False

        async def psubscribe(self, pattern: str) -> None:
            state["sub_count"] += 1
            self._pattern_ref["pattern"] = pattern
            self._sub_sent = False

        async def get_message(self, ignore_subscribe_messages: bool = True, timeout: float = 0.5):
            if not ignore_subscribe_messages and not self._sub_sent:
                self._sub_sent = True
                return {"type": "psubscribe", "pattern": None, "channel": self._pattern_ref["pattern"], "data": 1}
            if state["disconnect_once"]:
                state["disconnect_once"] = False
                raise RedisConnectionError("Simulated mid-stream drop")
            try:
                return await asyncio.wait_for(state["messages"].get(), timeout=min(0.05, timeout))
            except asyncio.TimeoutError:
                return None

        async def ping(self) -> None:
            return None

        async def punsubscribe(self, pattern: str) -> None:
            pass

        async def aclose(self) -> None:
            pass

    class FakeRedisClient:
        def __init__(self, *args, **kwargs) -> None:
            self._pattern_ref: dict[str, str] = {}

        async def ping(self) -> bool:
            return True

        def pubsub(self) -> FakePubSub:
            return FakePubSub(self._pattern_ref)

        async def publish(self, channel: str, payload: str) -> int:
            return 1

        async def aclose(self) -> None:
            pass

    received: list[dict[str, Any]] = []

    async def on_event(match_id: str, event: dict[str, Any]) -> None:
        received.append(event)

    bus = RedisEventBus(
        redis_url="rediss://fake-reconnect.example.invalid:6379",
        channel_prefix="krikbuzz:unit",
        instance_id="inst-a",
        reconnect_min_seconds=0.05,
        reconnect_max_seconds=0.2,
        redis_factory=lambda *a, **kw: FakeRedisClient(),
    )
    bus.set_handler(on_event)

    assert await bus.start(wait_ready_timeout=2.0) is True
    # Wait for disconnect + automatic reconnect + resubscribe.
    for _ in range(40):
        if bus.reconnect_count >= 1 and bus.connected:
            break
        await asyncio.sleep(0.05)

    assert bus.reconnect_count >= 1
    assert bus.connected is True
    assert state["sub_count"] >= 2

    # Inject a remote message after recovery and confirm delivery.
    await state["messages"].put(
        {
            "type": "pmessage",
            "pattern": bus.pattern,
            "channel": bus.channel_for("demo"),
            "data": json.dumps(
                {
                    "version": 1,
                    "event_id": "evt-after-reconnect",
                    "origin_id": "inst-b",
                    "match_id": "demo",
                    "event": build_ws_event(event_type="ball", match_id="demo", seq=9),
                }
            ),
        }
    )
    for _ in range(30):
        if received:
            break
        await asyncio.sleep(0.05)

    assert len(received) == 1
    assert received[0]["seq"] == 9
    await bus.stop()


# ---------------------------------------------------------------------------
# Real Redis / Two-Instance integration tests (isolated prefix + isolated DB)
# ---------------------------------------------------------------------------


@pytest.mark.redis
async def test_real_redis_connectivity_tls_ping_and_pubsub() -> None:
    settings = get_settings()
    if not settings.REDIS_URL:
        pytest.skip("REDIS_URL not configured in backend/.env")

    parsed = urlparse(settings.REDIS_URL)
    assert parsed.scheme == "rediss", "Expected TLS rediss:// scheme"

    client = aioredis.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=10.0,
        socket_timeout=10.0,
    )
    pubsub = client.pubsub()
    channel = f"krikbuzz:test:ping:{uuid.uuid4().hex}"
    payload = f"ok-{uuid.uuid4().hex}"
    try:
        assert await asyncio.wait_for(client.ping(), timeout=10.0) is True
        conn = await asyncio.wait_for(client.connection_pool.get_connection(), timeout=10.0)
        try:
            assert isinstance(conn, SSLConnection)
            writer = getattr(conn, "_writer", None)
            assert writer is not None and writer.get_extra_info("ssl_object") is not None
        finally:
            await client.connection_pool.release(conn)

        await asyncio.wait_for(pubsub.subscribe(channel), timeout=10.0)
        sub_msg = await asyncio.wait_for(pubsub.get_message(ignore_subscribe_messages=False, timeout=5.0), timeout=10.0)
        assert sub_msg is not None and sub_msg["type"] == "subscribe"

        assert await asyncio.wait_for(client.publish(channel, payload), timeout=10.0) >= 1
        msg = await asyncio.wait_for(pubsub.get_message(ignore_subscribe_messages=True, timeout=5.0), timeout=10.0)
        assert msg is not None and msg["data"] == payload
    finally:
        await pubsub.aclose()
        await client.aclose()


@pytest.mark.redis
async def test_real_redis_disconnect_and_reconnect_recovery() -> None:
    settings = get_settings()
    if not settings.REDIS_URL:
        pytest.skip("REDIS_URL not configured in backend/.env")

    prefix = f"krikbuzz:test:reconnect:{uuid.uuid4().hex}"
    received_a: list[dict[str, Any]] = []
    received_b: list[dict[str, Any]] = []

    bus_a = RedisEventBus(
        redis_url=settings.REDIS_URL,
        channel_prefix=prefix,
        instance_id="real-a",
        connect_timeout_seconds=10.0,
        socket_timeout_seconds=10.0,
        reconnect_min_seconds=0.2,
        reconnect_max_seconds=1.0,
    )
    bus_b = RedisEventBus(
        redis_url=settings.REDIS_URL,
        channel_prefix=prefix,
        instance_id="real-b",
        connect_timeout_seconds=10.0,
        socket_timeout_seconds=10.0,
        reconnect_min_seconds=0.2,
        reconnect_max_seconds=1.0,
    )

    async def on_a(_match_id: str, event: dict[str, Any]) -> None:
        received_a.append(event)

    async def on_b(_match_id: str, event: dict[str, Any]) -> None:
        received_b.append(event)

    bus_a.set_handler(on_a)
    bus_b.set_handler(on_b)

    try:
        assert await bus_a.start(wait_ready_timeout=15.0) is True
        assert await bus_b.start(wait_ready_timeout=15.0) is True

        # Verify normal A -> B delivery before disconnect.
        assert await bus_a.publish("demo", build_ws_event(event_type="ball", match_id="demo", seq=1)) is True
        for _ in range(60):
            if received_b:
                break
            await asyncio.sleep(0.05)
        assert [e["seq"] for e in received_b] == [1]
        assert received_a == []  # self-originated dropped

        # Force-drop bus_b's live Redis connection to verify real reconnection + resubscription.
        assert bus_b._pubsub is not None
        await bus_b._pubsub.aclose()
        await bus_b._mark_disconnected()

        reconnected = await bus_b.wait_until_connected(timeout=25.0)
        assert reconnected is True
        assert bus_b.reconnect_count >= 1

        # Verify A -> B delivery resumes seamlessly after real reconnect.
        assert await bus_a.publish("demo", build_ws_event(event_type="ball", match_id="demo", seq=2)) is True
        for _ in range(60):
            if len(received_b) >= 2:
                break
            await asyncio.sleep(0.05)
        assert [e["seq"] for e in received_b] == [1, 2]
        assert received_a == []
    finally:
        await bus_a.stop()
        await bus_b.stop()


@pytest.mark.redis
@pytest.mark.atlas
async def test_real_two_instance_pubsub_bidirectional_multifan_replay_and_fallback() -> None:
    """Mandatory real two-process FastAPI + Upstash Redis + isolated Atlas integration test."""
    settings = get_settings()
    if not settings.REDIS_URL:
        pytest.skip("REDIS_URL not configured in backend/.env")
    if not settings.MONGODB_URI or "localhost" in settings.MONGODB_URI:
        pytest.skip("Real MongoDB Atlas URI not configured in backend/.env")

    # Prepare clean isolated Atlas DB (NEVER touches krikbuzz_live).
    mgr = DatabaseManager(uri=settings.MONGODB_URI, db_name=ISOLATED_REDIS_TEST_DB)
    db = await mgr.connect()
    if not await mgr.ping():
        await mgr.close()
        pytest.skip("MongoDB Atlas unreachable")
    await ensure_indexes(db)
    await _clear_isolated_collections(db)

    prefix = f"krikbuzz:test:2inst:{uuid.uuid4().hex}"
    port_a = _find_free_port()
    port_b = _find_free_port()
    base_a = f"http://127.0.0.1:{port_a}"
    base_b = f"http://127.0.0.1:{port_b}"
    ws_url_a = f"ws://127.0.0.1:{port_a}/ws?matchId=demo&since=0"
    ws_url_b = f"ws://127.0.0.1:{port_b}/ws?matchId=demo&since=0"

    def _spawn_backend(port: int, instance_id: str) -> subprocess.Popen[str]:
        env = os.environ.copy()
        env.update(
            {
                "APP_ENV": "test",
                "MONGODB_URI": settings.MONGODB_URI,
                "MONGODB_DB_NAME": ISOLATED_REDIS_TEST_DB,
                "REDIS_URL": settings.REDIS_URL,
                "REDIS_CHANNEL_PREFIX": prefix,
                "INSTANCE_ID": instance_id,
                "JWT_SECRET_KEY": TEST_JWT_SECRET,
                "SEED_ADMIN_EMAIL": TEST_ADMIN_EMAIL,
                "SEED_ADMIN_PASSWORD": TEST_ADMIN_PASSWORD,
                "SIMULATOR_ENABLED": "false",
                "COMMENTARY_ENABLED": "false",
                "LOG_LEVEL": "WARNING",
                "PORT": str(port),
            }
        )
        return subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=os.path.dirname(os.path.dirname(__file__)),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    proc_a = _spawn_backend(port_a, "backend-a")
    proc_b = _spawn_backend(port_b, "backend-b")

    async def _wait_healthy(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
        for _ in range(80):
            try:
                r = await client.get(f"{url}/api/health", timeout=2.0)
                if r.status_code == 200:
                    body = r.json()
                    if body.get("database") == "connected" and body.get("redis", {}).get("connected") is True:
                        return body
            except Exception:
                pass
            await asyncio.sleep(0.25)
        raise AssertionError(f"Backend at {url} did not become healthy with Redis connected")

    try:
        async with httpx.AsyncClient(timeout=10.0) as http:
            health_a = await _wait_healthy(http, base_a)
            health_b = await _wait_healthy(http, base_b)
            assert health_a["redis"]["instance_id"] == "backend-a"
            assert health_b["redis"]["instance_id"] == "backend-b"

            # Authenticate admin + fan against backend A (shared isolated Atlas DB).
            admin_login = await http.post(
                f"{base_a}/api/auth/login",
                json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
            )
            assert admin_login.status_code == 200
            admin_token = admin_login.json()["access_token"]
            admin_headers = {"Authorization": f"Bearer {admin_token}"}

            fan_signup = await http.post(
                f"{base_a}/api/auth/signup",
                json={
                    "email": f"fan-{uuid.uuid4().hex[:8]}@example.com",
                    "name": "Redis Fan",
                    "password": "StrongFanPassword!123",
                },
            )
            assert fan_signup.status_code == 201
            fan_token = fan_signup.json()["access_token"]

            # Multiple real WebSocket fans connected to BOTH independent backend processes.
            async with (
                websockets.connect(ws_url_a) as ws_a1,
                websockets.connect(ws_url_a) as ws_a2,
                websockets.connect(ws_url_b) as ws_b1,
                websockets.connect(ws_url_b) as ws_b2,
            ):
                for sock in (ws_a1, ws_a2, ws_b1, ws_b2):
                    await sock.send(json.dumps({"type": "auth", "token": fan_token}))
                    frames = await _recv_until_replay_complete_ws(sock)
                    assert frames[-1]["type"] == "replay_complete"

                all_fans = (ws_a1, ws_a2, ws_b1, ws_b2)
                seen_seqs: list[list[int]] = [[], [], [], []]

                # 1. Backend A publishes seq 1, 2 -> BOTH A and B fans receive exactly once.
                for ev in ("four", "six"):
                    r = await http.post(f"{base_a}/api/matches/demo/simulate", json={"event_type": ev}, headers=admin_headers)
                    assert r.status_code == 201
                    expected_seq = r.json()["ball"]["seq"]
                    for idx, sock in enumerate(all_fans):
                        ball = await _recv_next_ball_ws(sock)
                        assert ball["seq"] == expected_seq
                        assert ball["replayed"] is False
                        assert ball["data"]["event_type"] == ev
                        seen_seqs[idx].append(ball["seq"])

                # 2. Backend B publishes seq 3, 4 -> BOTH A and B fans receive exactly once.
                for ev in ("dot", "wicket"):
                    r = await http.post(f"{base_b}/api/matches/demo/simulate", json={"event_type": ev}, headers=admin_headers)
                    assert r.status_code == 201
                    expected_seq = r.json()["ball"]["seq"]
                    for idx, sock in enumerate(all_fans):
                        ball = await _recv_next_ball_ws(sock)
                        assert ball["seq"] == expected_seq
                        assert ball["replayed"] is False
                        assert ball["data"]["event_type"] == ev
                        seen_seqs[idx].append(ball["seq"])

                assert seen_seqs == [[1, 2, 3, 4]] * 4

                # 3. Disconnect ws_b1 after seq=4, publish seq 5, 6, 7 on Backend A.
                await ws_b1.close()
                for ev in ("run", "four", "dot"):
                    payload = {"event_type": ev, "runs_batter": 1} if ev == "run" else {"event_type": ev}
                    r = await http.post(f"{base_a}/api/matches/demo/simulate", json=payload, headers=admin_headers)
                    assert r.status_code == 201
                    expected_seq = r.json()["ball"]["seq"]
                    for sock in (ws_a1, ws_a2, ws_b2):
                        ball = await _recv_next_ball_ws(sock)
                        assert ball["seq"] == expected_seq

                # 4. Reconnect to Backend B with since=4 -> replay 5, 6, 7 strictly ascending, then live 8.
                async with websockets.connect(f"ws://127.0.0.1:{port_b}/ws?matchId=demo&since=4") as ws_b1_replay:
                    await ws_b1_replay.send(json.dumps({"type": "auth", "token": fan_token}))
                    replay_frames = await _recv_until_replay_complete_ws(ws_b1_replay)
                    replayed_balls = [f for f in replay_frames if f["type"] == "ball"]
                    assert [b["seq"] for b in replayed_balls] == [5, 6, 7]
                    assert all(b["replayed"] is True for b in replayed_balls)
                    assert replay_frames[-1]["seq"] == 7

                    # Publish seq=8 on Backend A -> reconnected fan on Backend B receives it live.
                    r8 = await http.post(
                        f"{base_a}/api/matches/demo/simulate",
                        json={"event_type": "six"},
                        headers=admin_headers,
                    )
                    assert r8.status_code == 201
                    assert r8.json()["ball"]["seq"] == 8
                    live_ball = await _recv_next_ball_ws(ws_b1_replay)
                    assert live_ball["seq"] == 8
                    assert live_ball["replayed"] is False

                    # Ensure no stray duplicate seq=1..4 ever arrived on ws_a1 or ws_b2 either.
                    for sock in (ws_a1, ws_a2, ws_b2):
                        b8 = await _recv_next_ball_ws(sock)
                        assert b8["seq"] == 8

            # Verify MongoDB remains source of truth with exact contiguous seq 1..8.
            balls_resp = await http.get(f"{base_b}/api/matches/demo/balls?since=0", headers=admin_headers)
            assert balls_resp.status_code == 200
            assert [b["seq"] for b in balls_resp.json()["balls"]] == list(range(1, 9))
    finally:
        for proc in (proc_a, proc_b):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5.0)
        await _clear_isolated_collections(db)
        await mgr.close()
