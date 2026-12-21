"""Phase 3 tests (FakeDatabase): match engine, concurrency, simulator, and REST APIs."""

from __future__ import annotations

import asyncio
import random

from httpx import ASGITransport, AsyncClient
import pytest

from app.models.match import SimulateBallRequest
from app.repositories.ball_repository import BallRepository
from app.repositories.match_repository import MatchRepository
from app.services.match_service import MatchService
from app.services.simulator_service import DemoSimulatorService
from tests.conftest import TEST_ADMIN_EMAIL, TEST_ADMIN_PASSWORD, FakeDatabase


def _client(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


async def _login(client: AsyncClient, email: str, password: str) -> str:
    resp = await client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp.json()["access_token"]


async def _signup_fan(client: AsyncClient, email: str = "fan3@example.com") -> str:
    resp = await client.post(
        "/api/auth/signup",
        json={"email": email, "username": "FanThree", "password": "StrongPassword!123"},
    )
    assert resp.status_code == 201
    return resp.json()["access_token"]


# --- Match Initialization & Concurrency ---


async def test_demo_match_initialization_idempotent_and_resume(fake_db: FakeDatabase) -> None:
    service = MatchService(MatchRepository(fake_db), BallRepository(fake_db))
    first = await service.ensure_demo_match()
    assert first.id == "demo"
    assert first.cycle == 1
    assert first.innings == 1
    assert first.last_seq == 0
    assert first.scoreboard.overs_display == "0.0"

    await service.record_ball("demo", SimulateBallRequest(event_type="four"), source="simulator")

    # Calling ensure_demo_match again (simulating restart) must NOT duplicate or reset.
    resumed = await service.ensure_demo_match()
    assert resumed.last_seq == 1
    assert resumed.scoreboard.runs == 4
    matches = await service.list_matches()
    assert len(matches.matches) == 1


async def test_reconcile_match_state_recovers_after_mid_write_crash(fake_db: FakeDatabase) -> None:
    service = MatchService(MatchRepository(fake_db), BallRepository(fake_db))
    await service.ensure_demo_match()
    await service.record_ball("demo", SimulateBallRequest(event_type="six"))

    # Simulate crash where ball seq=2 was inserted but matches.last_seq stayed at 1.
    await fake_db.balls.insert_one(
        {
            "match_id": "demo",
            "seq": 2,
            "cycle": 1,
            "innings": 1,
            "over": 1,
            "ball_in_over": 2,
            "delivery_attempt": 2,
            "over_ball_label": "0.2",
            "is_legal": True,
            "event_type": "four",
            "runs_batter": 4,
            "runs_extra": 0,
            "runs_total": 4,
            "extra_type": None,
            "is_wicket": False,
            "wicket_kind": None,
            "batter": "R. Sharma",
            "bowler": "M. Starc",
            "description": "Four",
            "scoreboard_snapshot": {
                "runs": 10,
                "runs_batter": 10,
                "wickets": 0,
                "legal_balls": 2,
                "overs_display": "0.2",
                "run_rate": 30.0,
                "extras": 0,
                "current_over": 1,
            },
            "commentary": None,
            "commentary_status": "pending",
            "source": "simulator",
            "created_at": (await service.get_match("demo")).updated_at,
        }
    )

    recovered = await service.ensure_demo_match()
    assert recovered.last_seq == 2
    assert recovered.scoreboard.runs == 10
    assert recovered.scoreboard.legal_balls == 2


async def test_concurrent_delivery_ingestion_produces_unique_monotonic_seqs(
    fake_db: FakeDatabase,
) -> None:
    service = MatchService(MatchRepository(fake_db), BallRepository(fake_db))
    await service.ensure_demo_match()

    tasks = [
        service.record_ball("demo", SimulateBallRequest(event_type="run", runs_batter=1))
        for _ in range(15)
    ]
    results = await asyncio.gather(*tasks)
    seqs = sorted(r.ball.seq for r in results)
    assert seqs == list(range(1, 16))

    match = await service.get_match("demo")
    assert match.last_seq == 15
    assert match.scoreboard.runs == 15
    assert match.scoreboard.legal_balls == 15
    assert match.scoreboard.overs_display == "2.3"


async def test_innings_and_cycle_rollover_preserves_monotonic_seq(fake_db: FakeDatabase) -> None:
    service = MatchService(MatchRepository(fake_db), BallRepository(fake_db))
    await service.ensure_demo_match()

    # Bowl 10 wickets to trigger innings 1 -> innings 2 rollover (cycle 1 -> cycle 2).
    for i in range(9):
        resp = await service.record_ball("demo", SimulateBallRequest(event_type="wicket"))
        assert resp.cycle_reset is False
        assert resp.ball.seq == i + 1

    tenth = await service.record_ball("demo", SimulateBallRequest(event_type="wicket"))
    assert tenth.cycle_reset is True
    assert tenth.ball.seq == 10
    assert tenth.ball.cycle == 1
    assert tenth.ball.innings == 1
    assert tenth.ball.scoreboard_snapshot.wickets == 10

    match_after = await service.get_match("demo")
    assert match_after.cycle == 2
    assert match_after.innings == 2
    assert match_after.teams.batting.code == "AUS"
    assert match_after.teams.bowling.code == "IND"
    assert match_after.scoreboard.runs == 0
    assert match_after.scoreboard.wickets == 0
    assert match_after.scoreboard.legal_balls == 0
    assert match_after.last_seq == 10

    # Next ball continues seq=11 inside cycle=2, innings=2.
    eleventh = await service.record_ball("demo", SimulateBallRequest(event_type="six"))
    assert eleventh.ball.seq == 11
    assert eleventh.ball.cycle == 2
    assert eleventh.ball.innings == 2
    assert eleventh.ball.scoreboard_snapshot.runs == 6


# --- Simulator Tests ---


async def test_simulator_interval_continuity_restart_and_shutdown(fake_db: FakeDatabase) -> None:
    service = MatchService(MatchRepository(fake_db), BallRepository(fake_db))
    await service.ensure_demo_match()

    observed_sleeps: list[float] = []
    ticks_gate = asyncio.Event()

    async def fake_sleep(seconds: float) -> None:
        observed_sleeps.append(seconds)
        if len(observed_sleeps) >= 3:
            ticks_gate.set()
            await asyncio.sleep(3600)
        await asyncio.sleep(0)

    status_history: list[bool] = []
    sim = DemoSimulatorService(
        service,
        interval_seconds=3.0,
        sleep_fn=fake_sleep,
        rng=random.Random(42),
        on_status_change=status_history.append,
    )

    await sim.start()
    # Calling start() twice must NOT spawn a duplicate loop.
    await sim.start()
    await asyncio.wait_for(ticks_gate.wait(), timeout=2.0)
    await sim.stop()

    assert observed_sleeps[:3] == [3.0, 3.0, 3.0]
    assert sim.running is False
    assert status_history[0] is True
    assert status_history[-1] is False

    first_batch = await service.get_balls_since("demo", since=0)
    assert [b.seq for b in first_batch.balls] == [1, 2, 3]

    # Restart simulator and confirm sequence continuity (no duplicates / no reset).
    observed_sleeps_2: list[float] = []
    gate_2 = asyncio.Event()

    async def fake_sleep_2(seconds: float) -> None:
        observed_sleeps_2.append(seconds)
        if len(observed_sleeps_2) >= 2:
            gate_2.set()
            await asyncio.sleep(3600)
        await asyncio.sleep(0)

    sim2 = DemoSimulatorService(
        service,
        interval_seconds=2.5,
        sleep_fn=fake_sleep_2,
        rng=random.Random(99),
    )
    await sim2.start()
    await asyncio.wait_for(gate_2.wait(), timeout=2.0)
    await sim2.stop()

    all_balls = await service.get_balls_since("demo", since=0)
    assert [b.seq for b in all_balls.balls] == [1, 2, 3, 4, 5]


async def test_simulator_recovers_from_transient_tick_error(fake_db: FakeDatabase) -> None:
    service = MatchService(MatchRepository(fake_db), BallRepository(fake_db))
    await service.ensure_demo_match()

    call_count = 0
    done = asyncio.Event()
    original_record = service.record_ball

    async def flaky_record(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise RuntimeError("Transient DB hiccup")
        return await original_record(*args, **kwargs)

    service.record_ball = flaky_record  # type: ignore[method-assign]

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) >= 2:
            done.set()
            await asyncio.sleep(3600)
        await asyncio.sleep(0)

    sim = DemoSimulatorService(
        service,
        interval_seconds=3.0,
        error_backoff_seconds=0.5,
        sleep_fn=fake_sleep,
        rng=random.Random(7),
    )
    await sim.start()
    await asyncio.wait_for(done.wait(), timeout=2.0)
    await sim.stop()

    assert sleeps[:2] == [0.5, 3.0]
    assert sim.consecutive_errors == 0
    balls = await service.get_balls_since("demo", since=0)
    assert len(balls.balls) == 1
    assert balls.balls[0].seq == 1


# --- REST API Tests ---


async def test_matches_and_balls_endpoints_with_since_ordering(app) -> None:
    async with _client(app) as client:
        # Health check still ok
        health = await client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        # Match listing includes demo
        m_resp = await client.get("/api/matches")
        assert m_resp.status_code == 200
        matches = m_resp.json()["matches"]
        assert len(matches) == 1
        assert matches[0]["id"] == "demo"

        # Unknown match returns 404
        missing = await client.get("/api/matches/does-not-exist/balls")
        assert missing.status_code == 404
        assert missing.json()["code"] == "MATCH_NOT_FOUND"

        admin_token = await _login(client, TEST_ADMIN_EMAIL, TEST_ADMIN_PASSWORD)
        headers = {"Authorization": f"Bearer {admin_token}"}

        for payload in [
            {"event_type": "dot"},
            {"event_type": "wide", "runs_extra": 1},
            {"event_type": "four"},
            {"event_type": "six"},
        ]:
            r = await client.post("/api/matches/demo/simulate", json=payload, headers=headers)
            assert r.status_code == 201

        all_resp = await client.get("/api/matches/demo/balls?since=0")
        assert all_resp.status_code == 200
        body = all_resp.json()
        assert [b["seq"] for b in body["balls"]] == [1, 2, 3, 4]
        assert body["latest_seq"] == 4
        assert body["scoreboard"]["runs"] == 11
        assert body["scoreboard"]["legal_balls"] == 3
        assert body["scoreboard"]["overs_display"] == "0.3"

        since_resp = await client.get("/api/matches/demo/balls?since=2")
        assert since_resp.status_code == 200
        assert [b["seq"] for b in since_resp.json()["balls"]] == [3, 4]


async def test_simulate_endpoint_enforces_admin_rbac_and_validation(app) -> None:
    async with _client(app) as client:
        # Unauthenticated -> 401
        unauth = await client.post("/api/matches/demo/simulate", json={})
        assert unauth.status_code == 401

        # Fan -> 403
        fan_token = await _signup_fan(client)
        fan_resp = await client.post(
            "/api/matches/demo/simulate",
            json={"event_type": "six"},
            headers={"Authorization": f"Bearer {fan_token}"},
        )
        assert fan_resp.status_code == 403
        assert fan_resp.json()["code"] == "FORBIDDEN"

        # Fan supplying role="admin" in body -> rejected (403/422, never executed)
        spoof_resp = await client.post(
            "/api/matches/demo/simulate",
            json={"event_type": "six", "role": "admin"},
            headers={"Authorization": f"Bearer {fan_token}"},
        )
        assert spoof_resp.status_code in (403, 422)

        # Admin invalid delivery -> 422
        admin_token = await _login(client, TEST_ADMIN_EMAIL, TEST_ADMIN_PASSWORD)
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        bad_delivery = await client.post(
            "/api/matches/demo/simulate",
            json={"event_type": "wide", "runs_batter": 4},
            headers=admin_headers,
        )
        assert bad_delivery.status_code == 422

        # Admin empty body -> random realistic delivery 201
        ok_random = await client.post("/api/matches/demo/simulate", json={}, headers=admin_headers)
        assert ok_random.status_code == 201
        assert ok_random.json()["ball"]["seq"] == 1
        assert ok_random.json()["ball"]["source"] == "admin_manual"
