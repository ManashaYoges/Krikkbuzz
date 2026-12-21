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
    assert recovered.scoreboard.sixes == 1
    assert recovered.scoreboard.fours == 1


async def test_reconcile_match_state_recovers_stale_scoreboard_when_last_seq_matches(
    fake_db: FakeDatabase,
) -> None:
    """Regression test: crash between insert_ball and update_state when last_seq already incremented."""
    service = MatchService(MatchRepository(fake_db), BallRepository(fake_db))
    await service.ensure_demo_match()
    await service.record_ball("demo", SimulateBallRequest(event_type="four"))

    # Simulate seq=2 allocated and ball inserted, but scoreboard stuck at seq=1 (4 runs).
    await fake_db.matches.update_one({"_id": "demo"}, {"$set": {"last_seq": 2}})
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
            "event_type": "six",
            "runs_batter": 6,
            "runs_extra": 0,
            "runs_total": 6,
            "extra_type": None,
            "is_wicket": False,
            "wicket_kind": None,
            "batter": "R. Sharma",
            "bowler": "M. Starc",
            "description": "Six",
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
    assert recovered.scoreboard.sixes == 1
    assert recovered.scoreboard.fours == 1
    assert recovered.scoreboard.legal_balls == 2


async def test_reconcile_match_state_rolls_over_if_crash_after_final_innings_ball(
    fake_db: FakeDatabase,
) -> None:
    service = MatchService(MatchRepository(fake_db), BallRepository(fake_db))
    await service.ensure_demo_match()
    await service.record_ball("demo", SimulateBallRequest(event_type="four"))
    for _ in range(9):
        await service.record_ball("demo", SimulateBallRequest(event_type="wicket"))

    # Simulate crash after inserting 10th wicket ball (seq=11) before update_state ran.
    await fake_db.balls.insert_one(
        {
            "match_id": "demo",
            "seq": 11,
            "cycle": 1,
            "innings": 1,
            "over": 2,
            "ball_in_over": 5,
            "delivery_attempt": 5,
            "over_ball_label": "1.5 (W)",
            "is_legal": True,
            "event_type": "wicket",
            "runs_batter": 0,
            "runs_extra": 0,
            "runs_total": 0,
            "extra_type": None,
            "is_wicket": True,
            "wicket_kind": "bowled",
            "batter": "M. Siraj",
            "bowler": "J. Hazlewood",
            "description": "Bowled!",
            "scoreboard_snapshot": {
                "runs": 4,
                "runs_batter": 4,
                "wickets": 10,
                "legal_balls": 11,
                "overs_display": "1.5",
                "run_rate": 2.18,
                "extras": 0,
                "current_over": 2,
            },
            "commentary": None,
            "commentary_status": "pending",
            "source": "simulator",
            "created_at": (await service.get_match("demo")).updated_at,
        }
    )

    recovered = await service.ensure_demo_match()
    assert recovered.last_seq == 11
    assert recovered.cycle == 2
    assert recovered.innings == 2
    assert recovered.teams.batting.code == "AUS"
    assert recovered.scoreboard.runs == 0
    assert recovered.scoreboard.wickets == 0
    assert recovered.scoreboard.legal_balls == 0
    assert recovered.previous_innings is not None
    assert recovered.previous_innings.runs == 4
    assert recovered.previous_innings.fours == 1
    assert recovered.previous_innings.wickets == 10
    assert recovered.previous_innings.reason == "all_out"
    assert recovered.previous_innings.ended_at_seq == 11
    assert recovered.previous_innings.target_runs == 5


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

    # Score a boundary and a wide before bowling 10 wickets to verify 1st-innings preservation.
    await service.record_ball("demo", SimulateBallRequest(event_type="four"))
    await service.record_ball("demo", SimulateBallRequest(event_type="wide", runs_extra=1))
    for i in range(9):
        resp = await service.record_ball("demo", SimulateBallRequest(event_type="wicket"))
        assert resp.cycle_reset is False
        assert resp.ball.seq == i + 3

    tenth = await service.record_ball("demo", SimulateBallRequest(event_type="wicket"))
    assert tenth.cycle_reset is True
    assert tenth.ball.seq == 12
    assert tenth.ball.cycle == 1
    assert tenth.ball.innings == 1
    assert tenth.ball.scoreboard_snapshot.wickets == 10
    assert tenth.ball.scoreboard_snapshot.runs == 5

    match_after = await service.get_match("demo")
    assert match_after.cycle == 2
    assert match_after.innings == 2
    assert match_after.teams.batting.code == "AUS"
    assert match_after.teams.bowling.code == "IND"
    assert match_after.scoreboard.runs == 0
    assert match_after.scoreboard.wickets == 0
    assert match_after.scoreboard.legal_balls == 0
    assert match_after.scoreboard.extras == 0
    assert match_after.scoreboard.fours == 0
    assert match_after.last_seq == 12

    # First-innings result is preserved on the match while 2nd innings runs!
    assert match_after.previous_innings is not None
    assert match_after.previous_innings.cycle == 1
    assert match_after.previous_innings.innings == 1
    assert match_after.previous_innings.batting_team.code == "IND"
    assert match_after.previous_innings.runs == 5
    assert match_after.previous_innings.runs_batter == 4
    assert match_after.previous_innings.extras == 1
    assert match_after.previous_innings.wickets == 10
    assert match_after.previous_innings.fours == 1
    assert match_after.previous_innings.target_runs == 6
    assert match_after.previous_innings.ended_at_seq == 12
    assert match_after.previous_innings.reason == "all_out"

    # Next ball continues seq=13 inside cycle=2, innings=2.
    thirteenth = await service.record_ball("demo", SimulateBallRequest(event_type="six"))
    assert thirteenth.ball.seq == 13
    assert thirteenth.ball.cycle == 2
    assert thirteenth.ball.innings == 2
    assert thirteenth.ball.scoreboard_snapshot.runs == 6

    # Complete innings 2 via 10 wickets -> cycle 3, innings 1 starts fresh with seq=23.
    for _ in range(10):
        resp = await service.record_ball("demo", SimulateBallRequest(event_type="wicket"))
    assert resp.cycle_reset is True
    assert resp.ball.seq == 23
    cycle_3 = await service.get_match("demo")
    assert cycle_3.cycle == 3
    assert cycle_3.innings == 1
    assert cycle_3.teams.batting.code == "IND"
    assert cycle_3.scoreboard.runs == 0
    assert cycle_3.previous_innings is None
    assert cycle_3.last_seq == 23

    # Original cycle 1 balls remain intact in the balls collection.
    c1_balls = await service.get_balls_since("demo", since=0, limit=50)
    assert [b.seq for b in c1_balls.balls] == list(range(1, 24))
    assert c1_balls.balls[11].cycle == 1 and c1_balls.balls[11].scoreboard_snapshot.runs == 5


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

        # Admin request with NO JSON body at all -> 201
        ok_no_body = await client.post("/api/matches/demo/simulate", headers=admin_headers)
        assert ok_no_body.status_code == 201
        assert ok_no_body.json()["ball"]["seq"] == 2


async def test_rest_api_contract_required_fields(app) -> None:
    """Confirm exact required API_CONTRACT.md response fields for Phase 3 endpoints."""
    async with _client(app) as client:
        # GET /api/health
        h = (await client.get("/api/health")).json()
        for key in ("status", "service", "database", "simulator", "timestamp"):
            assert key in h
        for key in ("enabled", "running", "match_id", "interval_seconds"):
            assert key in h["simulator"]

        # GET /api/matches
        m_body = (await client.get("/api/matches")).json()
        assert "matches" in m_body and len(m_body["matches"]) == 1
        m = m_body["matches"][0]
        for key in (
            "id", "title", "format", "status", "venue", "max_overs",
            "teams", "cycle", "innings", "last_seq", "scoreboard", "is_demo", "updated_at",
        ):
            assert key in m
        for key in (
            "runs", "runs_batter", "wickets", "legal_balls", "overs_display", "run_rate",
            "extras", "extras_breakdown", "current_over", "next_ball_in_over",
            "delivery_attempt_in_over", "fours", "sixes", "striker", "non_striker",
            "bowler", "last_ball_summary",
        ):
            assert key in m["scoreboard"]

        # POST /api/matches/demo/simulate
        admin_token = await _login(client, TEST_ADMIN_EMAIL, TEST_ADMIN_PASSWORD)
        sim_body = (
            await client.post(
                "/api/matches/demo/simulate",
                json={"event_type": "six"},
                headers={"Authorization": f"Bearer {admin_token}"},
            )
        ).json()
        for key in ("match_id", "ball", "cycle_reset"):
            assert key in sim_body
        for key in (
            "seq", "cycle", "innings", "over", "ball_in_over", "delivery_attempt",
            "over_ball_label", "is_legal", "event_type", "runs_batter", "runs_extra",
            "runs_total", "extra_type", "is_wicket", "wicket_kind", "batter", "bowler",
            "description", "scoreboard_snapshot", "commentary", "commentary_status",
            "source", "created_at",
        ):
            assert key in sim_body["ball"]

        # GET /api/matches/demo/balls?since=0 and since=<latest_seq>
        b0 = (await client.get("/api/matches/demo/balls?since=0")).json()
        for key in ("match_id", "since", "latest_seq", "has_more", "scoreboard", "balls"):
            assert key in b0
        assert len(b0["balls"]) == 1 and b0["has_more"] is False

        b_latest = (await client.get("/api/matches/demo/balls?since=1")).json()
        assert b_latest["since"] == 1
        assert b_latest["latest_seq"] == 1
        assert b_latest["balls"] == []
        assert b_latest["has_more"] is False


# --- Crash-Safe Atomic Delivery Transaction Tests ---


async def test_transaction_rollback_prevents_sequence_gap_and_broadcast_on_failure(
    fake_db: FakeDatabase,
) -> None:
    """If ball insertion fails after matches update inside txn, everything rolls back cleanly."""
    from app.ws.manager import ConnectionManager

    ws_spy = ConnectionManager()
    broadcasted: list[dict] = []

    async def spy_broadcast_ball(match_id: str, ball: dict, *, cycle_reset_data=None) -> None:
        broadcasted.append({"match_id": match_id, "seq": ball["seq"]})

    ws_spy.broadcast_ball = spy_broadcast_ball  # type: ignore[method-assign]

    ball_repo = BallRepository(fake_db)
    service = MatchService(MatchRepository(fake_db), ball_repo, ws_manager=ws_spy)
    await service.ensure_demo_match()

    # Record delivery seq=1 normally
    r1 = await service.record_ball("demo", SimulateBallRequest(event_type="four"))
    assert r1.ball.seq == 1
    assert len(broadcasted) == 1

    # Simulate crash/error RIGHT AFTER commit_ball_state ran inside txn, BEFORE insert_ball commits
    original_insert = ball_repo.insert_ball

    async def failing_insert(document: dict, *, session=None):
        raise RuntimeError("Simulated crash before ball insert commit")

    ball_repo.insert_ball = failing_insert  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="Simulated crash"):
        await service.record_ball("demo", SimulateBallRequest(event_type="six"))

    # Atomic rollback: last_seq, scoreboard, balls, and WS broadcasts are ALL untouched!
    match_after_fail = await service.get_match("demo")
    assert match_after_fail.last_seq == 1
    assert match_after_fail.scoreboard.runs == 4
    assert match_after_fail.scoreboard.sixes == 0
    assert [b.seq for b in (await service.get_balls_since("demo", since=0)).balls] == [1]
    assert len(broadcasted) == 1

    # Restore insert_ball -> next delivery gets seq=2 with ZERO gap!
    ball_repo.insert_ball = original_insert  # type: ignore[method-assign]
    r2 = await service.record_ball("demo", SimulateBallRequest(event_type="run", runs_batter=2))
    assert r2.ball.seq == 2
    match_after_ok = await service.get_match("demo")
    assert match_after_ok.last_seq == 2
    assert match_after_ok.scoreboard.runs == 6
    assert [b.seq for b in (await service.get_balls_since("demo", since=0)).balls] == [1, 2]
    assert [e["seq"] for e in broadcasted] == [1, 2]


async def test_standalone_mongo_fallback_persists_when_no_replica_set() -> None:
    standalone_db = FakeDatabase(ping_ok=True, replica_set=False)
    service = MatchService(MatchRepository(standalone_db), BallRepository(standalone_db))
    await service.ensure_demo_match()
    assert await service._supports_transactions() is False

    r1 = await service.record_ball("demo", SimulateBallRequest(event_type="four"))
    r2 = await service.record_ball("demo", SimulateBallRequest(event_type="six"))
    assert [r1.ball.seq, r2.ball.seq] == [1, 2]
    m = await service.get_match("demo")
    assert m.last_seq == 2 and m.scoreboard.runs == 10
