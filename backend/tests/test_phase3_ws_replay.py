"""Phase 3 tests (FakeDatabase): WebSocket broadcasting, isolation, and zero-gap replay."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

from app.core.config import Settings
from app.core.database import ensure_indexes
from app.core.seed import seed_admin_user
from app.main import create_app
from app.models.match import SimulateBallRequest
from app.repositories.ball_repository import BallRepository
from app.repositories.match_repository import MatchRepository, build_default_demo_match
from app.services.match_service import MatchService
from app.ws.manager import ConnectionManager, build_ws_event
from tests.conftest import (
    TEST_ADMIN_EMAIL,
    TEST_ADMIN_PASSWORD,
    TEST_JWT_SECRET,
    FakeDatabase,
    FakeDatabaseManager,
)


def _make_sync_app(fake_db: FakeDatabase):
    settings = Settings(
        APP_ENV="test",
        JWT_SECRET_KEY=TEST_JWT_SECRET,
        JWT_ALGORITHM="HS256",
        JWT_EXPIRE_MINUTES=60,
        SEED_ADMIN_EMAIL=TEST_ADMIN_EMAIL,
        SEED_ADMIN_PASSWORD=TEST_ADMIN_PASSWORD,
        SIMULATOR_ENABLED=False,
        COMMENTARY_ENABLED=False,
        REDIS_URL="",
        LOG_LEVEL="WARNING",
    )
    db_manager = FakeDatabaseManager(fake_db)
    ws_manager = ConnectionManager(
        heartbeat_interval_seconds=0.05,
        heartbeat_timeout_seconds=0.5,
    )
    app = create_app(
        settings_override=settings,
        db_manager_override=db_manager,
        ws_manager_override=ws_manager,
        start_simulator=False,
    )
    return app, settings, ws_manager


def _create_second_match_doc() -> dict[str, Any]:
    doc = build_default_demo_match()
    doc["_id"] = "other-match"
    doc["title"] = "England vs SA — Match 2"
    doc["is_demo"] = False
    return doc


def _login_sync(client: TestClient) -> str:
    resp = client.post(
        "/api/auth/login",
        json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
    )
    assert resp.status_code == 200
    return resp.json()["access_token"]


def _auth_ws(ws, token: str) -> None:
    ws.send_json({"type": "auth", "token": token})


def _recv_until_replay_complete(ws) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    while True:
        msg = ws.receive_json()
        if msg["type"] == "ping":
            continue
        frames.append(msg)
        if msg["type"] == "replay_complete":
            return frames


def test_ws_rejects_invalid_params_unknown_match_and_bad_token() -> None:
    fake_db = FakeDatabase(ping_ok=True)
    app, _, _ = _make_sync_app(fake_db)

    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as exc1:
            with client.websocket_connect("/ws"):
                pass
        assert exc1.value.code == 1008

        with pytest.raises(WebSocketDisconnect) as exc2:
            with client.websocket_connect("/ws?matchId=demo&since=notanint"):
                pass
        assert exc2.value.code == 1008

        with pytest.raises(WebSocketDisconnect) as exc3:
            with client.websocket_connect("/ws?matchId=demo&since=-3"):
                pass
        assert exc3.value.code == 1008

        # Query-string tokens are strictly forbidden to avoid leaking JWTs in logs.
        with pytest.raises(WebSocketDisconnect) as exc4:
            with client.websocket_connect("/ws?matchId=demo&token=invalid.jwt.token"):
                pass
        assert exc4.value.code == 1008

        with pytest.raises(WebSocketDisconnect) as exc5:
            with client.websocket_connect("/ws?matchId=nonexistent&since=0"):
                pass
        assert exc5.value.code == 4404

        # Invalid token in post-connect auth frame closes with 4401 before any data.
        with pytest.raises(WebSocketDisconnect) as exc6:
            with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
                _auth_ws(ws, "invalid.jwt.token")
                ws.receive_json()
        assert exc6.value.code == 4401


def test_ws_live_broadcast_multiple_clients_and_match_isolation() -> None:
    fake_db = FakeDatabase(ping_ok=True)
    asyncio.run(fake_db.matches.insert_one(_create_second_match_doc()))
    app, _, ws_manager = _make_sync_app(fake_db)

    with TestClient(app) as client:
        token = _login_sync(client)
        headers = {"Authorization": f"Bearer {token}"}

        with (
            client.websocket_connect("/ws?matchId=demo&since=0") as ws_demo_1,
            client.websocket_connect("/ws?matchId=demo&since=0") as ws_demo_2,
            client.websocket_connect("/ws?matchId=other-match&since=0") as ws_other,
        ):
            _auth_ws(ws_demo_1, token)
            _auth_ws(ws_demo_2, token)
            _auth_ws(ws_other, token)
            assert _recv_until_replay_complete(ws_demo_1)[-1]["type"] == "replay_complete"
            assert _recv_until_replay_complete(ws_demo_2)[-1]["type"] == "replay_complete"
            assert _recv_until_replay_complete(ws_other)[-1]["type"] == "replay_complete"
            assert ws_manager.room_size("demo") == 2
            assert ws_manager.room_size("other-match") == 1

            # Emit ball to demo match -> both demo sockets receive, other-match receives NOTHING.
            r1 = client.post(
                "/api/matches/demo/simulate",
                json={"event_type": "four"},
                headers=headers,
            )
            assert r1.status_code == 201

            def next_ball(ws) -> dict[str, Any]:
                while True:
                    frame = ws.receive_json()
                    if frame["type"] == "ping":
                        ws.send_json({"type": "pong"})
                        continue
                    return frame

            b1 = next_ball(ws_demo_1)
            b2 = next_ball(ws_demo_2)
            assert b1["type"] == "ball" and b1["seq"] == 1 and b1["match_id"] == "demo"
            assert b2["type"] == "ball" and b2["seq"] == 1 and b2["match_id"] == "demo"

            # Emit ball to other-match -> only other-match receives seq=1.
            r2 = client.post(
                "/api/matches/other-match/simulate",
                json={"event_type": "six"},
                headers=headers,
            )
            assert r2.status_code == 201
            bo = next_ball(ws_other)
            assert bo["type"] == "ball" and bo["seq"] == 1 and bo["match_id"] == "other-match"
            assert bo["data"]["event_type"] == "six"

        # After sockets exit, rooms are cleaned up cleanly.
        assert ws_manager.room_size("demo") == 0
        assert ws_manager.room_size("other-match") == 0


def test_ws_reconnect_replays_all_missed_balls_in_order() -> None:
    fake_db = FakeDatabase(ping_ok=True)
    app, _, _ = _make_sync_app(fake_db)

    with TestClient(app) as client:
        token = _login_sync(client)
        headers = {"Authorization": f"Bearer {token}"}

        # Initial connection receives balls 1 and 2, then disconnects.
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws1:
            _auth_ws(ws1, token)
            _recv_until_replay_complete(ws1)
            for et in ("dot", "four"):
                assert (
                    client.post(
                        "/api/matches/demo/simulate", json={"event_type": et}, headers=headers
                    ).status_code
                    == 201
                )
            seen = []
            while len(seen) < 2:
                msg = ws1.receive_json()
                if msg["type"] == "ball":
                    seen.append(msg["seq"])
            assert seen == [1, 2]

        # While disconnected, emit balls 3..7.
        for _ in range(5):
            assert (
                client.post(
                    "/api/matches/demo/simulate", json={"event_type": "run", "runs_batter": 1}, headers=headers
                ).status_code
                == 201
            )

        # Reconnect with since=2 -> MUST replay 3, 4, 5, 6, 7 strictly once in ascending order.
        with client.websocket_connect("/ws?matchId=demo&since=2") as ws2:
            _auth_ws(ws2, token)
            frames = _recv_until_replay_complete(ws2)
            assert frames[0]["type"] == "sync_start"
            assert frames[0]["data"]["latest_seq"] == 7
            replayed_balls = [f for f in frames if f["type"] == "ball"]
            assert [b["seq"] for b in replayed_balls] == [3, 4, 5, 6, 7]
            assert all(b["replayed"] is True for b in replayed_balls)
            assert frames[-1]["type"] == "replay_complete"
            assert frames[-1]["seq"] == 7


def test_ws_heartbeat_ping_pong_keeps_connection_alive() -> None:
    fake_db = FakeDatabase(ping_ok=True)
    app, _, _ = _make_sync_app(fake_db)

    with TestClient(app) as client:
        token = _login_sync(client)
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            _auth_ws(ws, token)
            _recv_until_replay_complete(ws)
            saw_ping = False
            for _ in range(5):
                msg = ws.receive_json()
                if msg["type"] == "ping":
                    saw_ping = True
                    ws.send_json({"type": "pong"})
                    break
            assert saw_ping is True


async def test_register_first_buffer_during_replay_prevents_gaps_and_duplicates() -> None:
    """Deterministic test of live broadcasts arriving WHILE a client is replaying."""

    class RecordingWebSocket:
        def __init__(self) -> None:
            self.sent: list[dict[str, Any]] = []
            self.closed_code: int | None = None

        async def send_json(self, data: dict[str, Any]) -> None:
            self.sent.append(data)

        async def close(self, code: int = 1000, reason: str = "") -> None:
            self.closed_code = code

    ws = RecordingWebSocket()
    manager = ConnectionManager()
    conn = await manager.register(ws, "demo")  # type: ignore[arg-type]
    assert conn.mode == "replaying"

    # Simulate DB replay query having returned balls [3, 4] for since=2.
    for seq_val in (3, 4):
        manager.enqueue_direct(
            conn,
            build_ws_event(
                event_type="ball",
                match_id="demo",
                seq=seq_val,
                replayed=True,
                data={"seq": seq_val},
            ),
        )

    # BEFORE flush_and_go_live, live broadcasts arrive (including duplicate seq=4 + new seq=5, 6!).
    for seq_val in (4, 6, 5, 5):  # out-of-order + duplicate inside buffer!
        await manager.broadcast(
            "demo",
            build_ws_event(
                event_type="ball",
                match_id="demo",
                seq=seq_val,
                replayed=False,
                data={"seq": seq_val},
            ),
        )

    # Flush buffer and switch to live mode.
    final_seq = await manager.flush_and_go_live(
        conn,
        sent_ball_seqs={3, 4},
        highest_sent_seq=4,
        since=2,
    )
    assert final_seq == 6
    assert conn.mode == "live"

    # Next live ball goes straight to outbound queue.
    await manager.broadcast(
        "demo",
        build_ws_event(
            event_type="ball",
            match_id="demo",
            seq=7,
            replayed=False,
            data={"seq": 7},
        ),
    )

    await manager.unregister(conn)

    ball_frames = [m for m in ws.sent if m["type"] == "ball"]
    assert [m["seq"] for m in ball_frames] == [3, 4, 5, 6, 7]
    assert [m["replayed"] for m in ball_frames] == [True, True, False, False, False]
    assert any(m["type"] == "replay_complete" and m["seq"] == 6 for m in ws.sent)


async def test_slow_client_eviction_does_not_block_healthy_client() -> None:
    class StalledWebSocket:
        def __init__(self) -> None:
            self.gate = asyncio.Event()
            self.closed_code: int | None = None

        async def send_json(self, data: dict[str, Any]) -> None:
            await self.gate.wait()

        async def close(self, code: int = 1000, reason: str = "") -> None:
            self.closed_code = code
            self.gate.set()

    class FastWebSocket:
        def __init__(self) -> None:
            self.sent: list[dict[str, Any]] = []

        async def send_json(self, data: dict[str, Any]) -> None:
            self.sent.append(data)

        async def close(self, code: int = 1000, reason: str = "") -> None:
            pass

    manager = ConnectionManager(max_queue_size=3)
    slow_ws = StalledWebSocket()
    fast_ws = FastWebSocket()

    slow_conn = await manager.register(slow_ws, "demo")  # type: ignore[arg-type]
    fast_conn = await manager.register(fast_ws, "demo")  # type: ignore[arg-type]
    await manager.flush_and_go_live(slow_conn, sent_ball_seqs=set(), highest_sent_seq=0)
    await manager.flush_and_go_live(fast_conn, sent_ball_seqs=set(), highest_sent_seq=0)

    # Burst more events than slow client's queue size.
    for seq_val in range(1, 12):
        await manager.broadcast(
            "demo",
            build_ws_event(
                event_type="ball",
                match_id="demo",
                seq=seq_val,
                data={"seq": seq_val},
            ),
        )
        await asyncio.sleep(0)

    await asyncio.sleep(0.05)
    assert slow_conn.evicted is True
    assert manager.room_size("demo") == 1  # only fast client remains

    fast_seqs = [m["seq"] for m in fast_ws.sent if m["type"] == "ball"]
    assert fast_seqs == list(range(1, 12))

    await manager.close_all()


def test_ws_exact_reconnect_race_condition_scenario() -> None:
    """End-to-end /ws test of the mandatory 8-step reconnect + live-replay race condition.

    1. Seed deliveries 1..12.
    2. Connect with since=10, receive 11..15 in ascending order.
    3. Disconnect after seq=15.
    4. Generate deliveries 16..20 while disconnected.
    5. Reconnect with since=15 while injecting deliveries 21..23 DURING historical replay.
    6. Verify 16..20 replay first (replayed=True), then 21..23 (replayed=False), then replay_complete.
    7. Verify zero gaps, zero duplicates, all type='ball' with integer seq.
    8. Verify live ball 24 arrives immediately afterward.
    """
    fake_db = FakeDatabase(ping_ok=True)
    app, _, _ = _make_sync_app(fake_db)

    with TestClient(app) as client:
        token = _login_sync(client)
        headers = {"Authorization": f"Bearer {token}"}

        # Seed seq 1..12 before connecting.
        for _ in range(12):
            assert (
                client.post(
                    "/api/matches/demo/simulate",
                    json={"event_type": "run", "runs_batter": 1},
                    headers=headers,
                ).status_code
                == 201
            )

        # 1-3: Connect with since=10, confirm ascending 11..15, then disconnect after 15.
        with client.websocket_connect("/ws?matchId=demo&since=10") as ws1:
            _auth_ws(ws1, token)
            initial_frames = _recv_until_replay_complete(ws1)
            replayed_init = [f for f in initial_frames if f["type"] == "ball"]
            assert [f["seq"] for f in replayed_init] == [11, 12]
            assert all(f["replayed"] is True for f in replayed_init)

            for _ in range(3):
                assert (
                    client.post(
                        "/api/matches/demo/simulate",
                        json={"event_type": "dot"},
                        headers=headers,
                    ).status_code
                    == 201
                )

            live_seen: list[int] = []
            while len(live_seen) < 3:
                frame = ws1.receive_json()
                if frame["type"] == "ping":
                    ws1.send_json({"type": "pong"})
                    continue
                assert frame["type"] == "ball"
                assert type(frame["seq"]) is int
                live_seen.append(frame["seq"])
            assert live_seen == [13, 14, 15]

        # 4: While disconnected, generate deliveries 16..20.
        for _ in range(5):
            assert (
                client.post(
                    "/api/matches/demo/simulate",
                    json={"event_type": "four"},
                    headers=headers,
                ).status_code
                == 201
            )

        # 5: Hook get_replay_balls to generate balls 21..23 RIGHT AFTER the DB snapshot returns
        #    (while the reconnecting socket is already registered in 'replaying' mode!).
        match_service: MatchService = app.state.match_service
        original_get_replay_balls = match_service.get_replay_balls
        race_injected = False

        async def racing_get_replay_balls(match_id: str, *, since: int = 0, max_batch: int = 500):
            nonlocal race_injected
            result = await original_get_replay_balls(match_id, since=since, max_batch=max_batch)
            if not race_injected and match_id == "demo" and since == 15:
                race_injected = True
                for et in ("six", "wide", "dot"):
                    await match_service.record_ball(
                        match_id,
                        SimulateBallRequest(event_type=et),
                        source="simulator",
                    )
            return result

        match_service.get_replay_balls = racing_get_replay_balls  # type: ignore[method-assign]
        try:
            with client.websocket_connect("/ws?matchId=demo&since=15") as ws2:
                _auth_ws(ws2, token)
                frames = _recv_until_replay_complete(ws2)
                assert race_injected is True
                assert frames[0]["type"] == "sync_start"
                assert frames[0]["data"]["latest_seq"] == 20

                balls = [f for f in frames if f["type"] == "ball"]
                assert all(type(b["seq"]) is int for b in balls)
                assert [b["seq"] for b in balls] == [16, 17, 18, 19, 20, 21, 22, 23]

                # Historical replay MUST precede buffered live deliveries.
                assert [b["replayed"] for b in balls] == [
                    True, True, True, True, True,
                    False, False, False,
                ]
                assert frames[-1]["type"] == "replay_complete"
                assert frames[-1]["seq"] == 23

                # Next live ball (24) arrives smoothly with replayed=False.
                assert (
                    client.post(
                        "/api/matches/demo/simulate",
                        json={"event_type": "leg_bye", "runs_extra": 1},
                        headers=headers,
                    ).status_code
                    == 201
                )
                while True:
                    nxt = ws2.receive_json()
                    if nxt["type"] == "ping":
                        ws2.send_json({"type": "pong"})
                        continue
                    assert nxt["type"] == "ball"
                    assert nxt["seq"] == 24
                    assert nxt["replayed"] is False
                    break
        finally:
            match_service.get_replay_balls = original_get_replay_balls  # type: ignore[method-assign]


def test_ws_large_replay_between_251_and_500_balls_does_not_evict_client() -> None:
    """Regression test: catching up 320 balls must succeed without queue-overflow eviction."""
    fake_db = FakeDatabase(ping_ok=True)
    app, _, _ = _make_sync_app(fake_db)

    with TestClient(app) as client:
        token = _login_sync(client)
        match_service: MatchService = app.state.match_service

        async def _seed_320() -> None:
            for _ in range(320):
                await match_service.record_ball(
                    "demo",
                    SimulateBallRequest(event_type="dot"),
                    source="simulator",
                )

        # Run inside the app's running loop via a one-off endpoint or TestClient portal.
        assert client.portal is not None
        client.portal.call(_seed_320)

        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            _auth_ws(ws, token)
            frames = _recv_until_replay_complete(ws)
            balls = [f for f in frames if f["type"] == "ball"]
            assert [b["seq"] for b in balls] == list(range(1, 321))
            assert all(b["replayed"] is True for b in balls)
            assert frames[-1]["type"] == "replay_complete"
            assert frames[-1]["seq"] == 320


def test_ws_cycle_reset_event_includes_first_innings_summary() -> None:
    """Verify match_cycle_reset carries previous_innings_summary on innings 1 -> 2 rollover."""
    fake_db = FakeDatabase(ping_ok=True)
    app, _, _ = _make_sync_app(fake_db)

    with TestClient(app) as client:
        token = _login_sync(client)
        headers = {"Authorization": f"Bearer {token}"}

        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            _auth_ws(ws, token)
            _recv_until_replay_complete(ws)
            assert (
                client.post(
                    "/api/matches/demo/simulate",
                    json={"event_type": "six"},
                    headers=headers,
                ).status_code
                == 201
            )
            for _ in range(10):
                assert (
                    client.post(
                        "/api/matches/demo/simulate",
                        json={"event_type": "wicket"},
                        headers=headers,
                    ).status_code
                    == 201
                )

            reset_frame = None
            seen_seqs: list[int] = []
            while reset_frame is None:
                frame = ws.receive_json()
                if frame["type"] == "ping":
                    continue
                if frame["type"] == "ball":
                    seen_seqs.append(frame["seq"])
                elif frame["type"] == "match_cycle_reset":
                    reset_frame = frame

            assert seen_seqs == list(range(1, 12))
            assert reset_frame["seq"] == 11
            summary = reset_frame["data"]["previous_innings_summary"]
            assert summary["cycle"] == 1
            assert summary["innings"] == 1
            assert summary["runs"] == 6
            assert summary["sixes"] == 1
            assert summary["wickets"] == 10
            assert summary["target_runs"] == 7
            assert summary["ended_at_seq"] == 11
