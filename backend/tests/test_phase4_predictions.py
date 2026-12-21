"""Phase 4 tests (FakeDatabase): predictions, locking, scoring, idempotency, and leaderboard."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from httpx import ASGITransport, AsyncClient
import pytest

from app.core.database import ensure_indexes
from app.models.match import SimulateBallRequest
from app.models.prediction import bucket_for_runs, score_prediction
from app.repositories.ball_repository import BallRepository
from app.repositories.leaderboard_repository import LeaderboardRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.prediction_repository import PredictionRepository
from app.services.match_service import MatchService
from app.services.prediction_service import PredictionService
from app.ws.manager import ConnectionManager
from tests.conftest import TEST_ADMIN_EMAIL, TEST_ADMIN_PASSWORD, FakeDatabase


def _client(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


async def _login_admin(client: AsyncClient) -> str:
    resp = await client.post(
        "/api/auth/login",
        json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
    )
    assert resp.status_code == 200
    return resp.json()["token"]


async def _signup_fan(client: AsyncClient, email: str, name: str) -> dict:
    resp = await client.post(
        "/api/auth/signup",
        json={"email": email, "password": "StrongPassword!123", "name": name},
    )
    assert resp.status_code == 201
    return resp.json()


async def _bowl(client: AsyncClient, admin_headers: dict, *deliveries: dict) -> None:
    for payload in deliveries:
        r = await client.post("/api/matches/demo/simulate", json=payload, headers=admin_headers)
        assert r.status_code == 201, r.text


# --- Pure Scoring Unit Tests ---


@pytest.mark.parametrize(
    ("runs", "expected_bucket"),
    [
        (0, "0-5"),
        (1, "0-5"),
        (5, "0-5"),
        (6, "6-10"),
        (8, "6-10"),
        (10, "6-10"),
        (11, "11+"),
        (12, "11+"),
        (36, "11+"),
    ],
)
def test_bucket_boundaries_strictly_non_overlapping(runs: int, expected_bucket: str) -> None:
    assert bucket_for_runs(runs) == expected_bucket


@pytest.mark.parametrize(
    ("predicted", "actual_runs", "expected_bucket", "expected_result", "expected_points"),
    [
        # Exact (10)
        ("0-5", 0, "0-5", "exact", 10),
        ("0-5", 4, "0-5", "exact", 10),
        ("0-5", 5, "0-5", "exact", 10),
        ("6-10", 6, "6-10", "exact", 10),
        ("6-10", 8, "6-10", "exact", 10),
        ("6-10", 10, "6-10", "exact", 10),
        ("11+", 11, "11+", "exact", 10),
        ("11+", 12, "11+", "exact", 10),
        # Adjacent (3)
        ("0-5", 6, "6-10", "partial", 3),
        ("0-5", 8, "6-10", "partial", 3),
        ("0-5", 10, "6-10", "partial", 3),
        ("6-10", 5, "0-5", "partial", 3),
        ("6-10", 11, "11+", "partial", 3),
        ("6-10", 12, "11+", "partial", 3),
        ("11+", 6, "6-10", "partial", 3),
        ("11+", 10, "6-10", "partial", 3),
        # Incorrect (0)
        ("0-5", 11, "11+", "miss", 0),
        ("0-5", 12, "11+", "miss", 0),
        ("11+", 0, "0-5", "miss", 0),
        ("11+", 5, "0-5", "miss", 0),
    ],
)
def test_scoring_matrix_exact_adjacent_and_miss(
    predicted, actual_runs, expected_bucket, expected_result, expected_points
) -> None:
    actual_bucket, result, points = score_prediction(predicted, actual_runs)
    assert actual_bucket == expected_bucket
    assert result == expected_result
    assert points == expected_points


# --- Prediction Creation & Validation Tests ---


async def test_prediction_creation_validation_duplicates_and_isolation(app) -> None:
    async with _client(app) as client:
        fan1 = await _signup_fan(client, "fan1@example.com", "Fan One")
        fan2 = await _signup_fan(client, "fan2@example.com", "Fan Two")
        h1 = {"Authorization": f"Bearer {fan1['token']}"}
        h2 = {"Authorization": f"Bearer {fan2['token']}"}

        # 2. Unauthenticated rejected -> 401
        unauth = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "6-10"},
        )
        assert unauth.status_code == 401

        # 3. Unknown match rejected -> 404
        missing = await client.post(
            "/api/matches/unknown-match/predictions",
            json={"innings": 1, "over": 1, "bucket": "6-10"},
            headers=h1,
        )
        assert missing.status_code == 404
        assert missing.json()["code"] == "MATCH_NOT_FOUND"

        # 4. Invalid bucket rejected -> 422
        bad_bucket = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "16+"},
            headers=h1,
        )
        assert bad_bucket.status_code == 422

        # 5. Invalid innings and over rejected -> 422 (and inactive innings -> 409)
        for payload in (
            {"innings": 3, "over": 1, "bucket": "0-5"},
            {"innings": 1, "over": 0, "bucket": "0-5"},
            {"innings": 1, "over": 21, "bucket": "0-5"},
            {"innings": 1, "over": 1, "bucket": "0-5", "user_id": "spoof"},
            {"innings": 1, "over": 1, "bucket": "0-5", "cycle": 99},
            {"innings": 1, "over": 1, "bucket": "0-5", "points": 100},
        ):
            r = await client.post("/api/matches/demo/predictions", json=payload, headers=h1)
            assert r.status_code == 422, f"{payload} returned {r.status_code}"

        wrong_innings = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 2, "over": 1, "bucket": "0-5"},
            headers=h1,
        )
        assert wrong_innings.status_code == 409
        assert wrong_innings.json()["code"] == "PREDICTION_INNINGS_LOCKED"

        # 1. Valid prediction succeeds -> 201
        ok1 = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "6-10"},
            headers=h1,
        )
        assert ok1.status_code == 201
        p1 = ok1.json()["prediction"]
        assert p1["match_id"] == "demo"
        assert p1["cycle"] == 1
        assert p1["innings"] == 1
        assert p1["over"] == 1
        assert p1["user_id"] == fan1["user"]["id"]
        assert p1["display_name"] == "Fan One"
        assert p1["bucket"] == "6-10"
        assert p1["status"] == "pending"
        assert p1["points"] == 0

        # 6. Duplicate prediction rejected -> 409
        dup = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "11+"},
            headers=h1,
        )
        assert dup.status_code == 409
        assert dup.json()["code"] == "PREDICTION_DUPLICATE"

        # 7. Different user can predict the same over -> 201
        ok2 = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "0-5"},
            headers=h2,
        )
        assert ok2.status_code == 201
        assert ok2.json()["prediction"]["user_id"] == fan2["user"]["id"]


async def test_concurrent_duplicate_submissions_allow_only_one(app) -> None:
    async with _client(app) as client:
        fan = await _signup_fan(client, "dup@example.com", "Race Fan")
        headers = {"Authorization": f"Bearer {fan['token']}"}

        responses = await asyncio.gather(
            *(
                client.post(
                    "/api/matches/demo/predictions",
                    json={"innings": 1, "over": 2, "bucket": "6-10"},
                    headers=headers,
                )
                for _ in range(5)
            )
        )
        statuses = sorted(r.status_code for r in responses)
        assert statuses == [201, 409, 409, 409, 409]


# --- Locking Tests ---


async def test_wide_and_no_ball_lock_over_immediately(app) -> None:
    async with _client(app) as client:
        admin_headers = {"Authorization": f"Bearer {await _login_admin(client)}"}
        fan = await _signup_fan(client, "lock@example.com", "Lock Fan")
        fh = {"Authorization": f"Bearer {fan['token']}"}

        # Before first delivery: over 1 is OPEN
        r_open = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "6-10"},
            headers=fh,
        )
        assert r_open.status_code == 201

        # Bowl a WIDE (illegal delivery, legal_balls still 0!) -> MUST lock over 1!
        await _bowl(client, admin_headers, {"event_type": "wide", "runs_extra": 1})
        fan2 = await _signup_fan(client, "late@example.com", "Late Fan")
        lh = {"Authorization": f"Bearer {fan2['token']}"}
        r_locked_wide = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "0-5"},
            headers=lh,
        )
        assert r_locked_wide.status_code == 409
        assert r_locked_wide.json()["code"] == "PREDICTION_OVER_LOCKED"

        # Finish over 1 (6 legal balls), then bowl a NO-BALL to start over 2 -> MUST lock over 2!
        await _bowl(client, admin_headers, *([{"event_type": "dot"}] * 6))
        await _bowl(client, admin_headers, {"event_type": "no_ball", "runs_batter": 4, "runs_extra": 1})

        r_locked_nb = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 2, "bucket": "11+"},
            headers=lh,
        )
        assert r_locked_nb.status_code == 409
        assert r_locked_nb.json()["code"] == "PREDICTION_OVER_LOCKED"

        # Already completed over 1 is also locked
        r_past = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "0-5"},
            headers=lh,
        )
        assert r_past.status_code == 409
        assert r_past.json()["code"] == "PREDICTION_OVER_LOCKED"

        # Upcoming over 3 is still OPEN
        r_over3 = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 3, "bucket": "6-10"},
            headers=lh,
        )
        assert r_over3.status_code == 201


async def test_prediction_racing_with_first_delivery_cannot_bypass_lock(app) -> None:
    """Simultaneous submit + first delivery must serialize: if delivery lands first, submit fails 409."""
    async with _client(app) as client:
        admin_headers = {"Authorization": f"Bearer {await _login_admin(client)}"}
        fan = await _signup_fan(client, "racer@example.com", "Racer Fan")
        fh = {"Authorization": f"Bearer {fan['token']}"}

        # Run delivery and prediction concurrently under the shared match lock
        sim_task = client.post(
            "/api/matches/demo/simulate",
            json={"event_type": "wide", "runs_extra": 1},
            headers=admin_headers,
        )
        pred_task = client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "0-5"},
            headers=fh,
        )
        sim_resp, pred_resp = await asyncio.gather(sim_task, pred_task)
        assert sim_resp.status_code == 201
        assert pred_resp.status_code in (201, 409)

        # In either serialized order, a SECOND submission after the wide is guaranteed 409.
        fan2 = await _signup_fan(client, "after@example.com", "After Fan")
        after_resp = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 1, "over": 1, "bucket": "6-10"},
            headers={"Authorization": f"Bearer {fan2['token']}"},
        )
        assert after_resp.status_code == 409
        assert after_resp.json()["code"] == "PREDICTION_OVER_LOCKED"


# --- Scoring, Extras, Partial Over, Idempotency & Leaderboard Tests ---


async def test_over_scoring_includes_extras_and_updates_leaderboard_idempotently(
    app, fake_db: FakeDatabase
) -> None:
    async with _client(app) as client:
        admin_headers = {"Authorization": f"Bearer {await _login_admin(client)}"}
        f_exact = await _signup_fan(client, "exact@example.com", "Exact Alice")
        f_adj = await _signup_fan(client, "adj@example.com", "Adjacent Bob")
        f_miss = await _signup_fan(client, "miss@example.com", "Miss Carol")

        # Predict over 1 before any delivery
        assert (
            await client.post(
                "/api/matches/demo/predictions",
                json={"innings": 1, "over": 1, "bucket": "11+"},
                headers={"Authorization": f"Bearer {f_exact['token']}"},
            )
        ).status_code == 201
        assert (
            await client.post(
                "/api/matches/demo/predictions",
                json={"innings": 1, "over": 1, "bucket": "6-10"},
                headers={"Authorization": f"Bearer {f_adj['token']}"},
            )
        ).status_code == 201
        assert (
            await client.post(
                "/api/matches/demo/predictions",
                json={"innings": 1, "over": 1, "bucket": "0-5"},
                headers={"Authorization": f"Bearer {f_miss['token']}"},
            )
        ).status_code == 201

        # Over 1: legal runs = 4 + 2 + 1 + 0 + 0 + 0 = 7 (bucket 6-10)
        # Extras: wide(2) + no_ball(1+1batter=2) = 4
        # Total actual runs INCLUDING extras = 11 (bucket 11+!)
        await _bowl(
            client,
            admin_headers,
            {"event_type": "wide", "runs_extra": 2},
            {"event_type": "no_ball", "runs_batter": 1, "runs_extra": 1},
            {"event_type": "four"},
            {"event_type": "run", "runs_batter": 2},
            {"event_type": "run", "runs_batter": 1},
            {"event_type": "dot"},
            {"event_type": "dot"},
            {"event_type": "dot"},  # 6th legal ball completes over 1!
        )

        # Verify persisted predictions scored accurately
        preds = {p["display_name"]: p for p in fake_db.predictions._docs}
        assert preds["Exact Alice"]["status"] == "scored"
        assert preds["Exact Alice"]["actual_runs"] == 11
        assert preds["Exact Alice"]["actual_bucket"] == "11+"
        assert preds["Exact Alice"]["points"] == 10
        assert preds["Adjacent Bob"]["points"] == 3
        assert preds["Miss Carol"]["points"] == 0

        # Repeated settlement MUST be a complete no-op (never double-award points!)
        pred_service: PredictionService = app.state.prediction_service
        second_settle = await pred_service.settle_over("demo", 1, 1, 1)
        assert second_settle is None

        lb_resp = await client.get("/api/matches/demo/leaderboard")
        assert lb_resp.status_code == 200
        lb = lb_resp.json()
        assert lb["scope"] == "cumulative_match"
        entries = lb["entries"]
        assert [e["display_name"] for e in entries] == ["Exact Alice", "Adjacent Bob", "Miss Carol"]
        assert [e["rank"] for e in entries] == [1, 2, 3]
        assert [e["total_points"] for e in entries] == [10, 3, 0]
        assert entries[0]["correct_predictions"] == 1
        assert entries[0]["partial_predictions"] == 0
        assert entries[0]["total_predictions"] == 1
        assert entries[1]["partial_predictions"] == 1

        # 24. Private user information MUST NOT be exposed in leaderboard
        for entry in entries:
            for forbidden in ("email", "password", "password_hash", "token", "role"):
                assert forbidden not in entry


async def test_innings_ending_on_partial_over_scores_final_over_and_voids_future(
    app, fake_db: FakeDatabase
) -> None:
    async with _client(app) as client:
        admin_headers = {"Authorization": f"Bearer {await _login_admin(client)}"}
        fan = await _signup_fan(client, "partial@example.com", "Partial Fan")
        fh = {"Authorization": f"Bearer {fan['token']}"}

        # Predict over 2 (will end early via all-out) and over 5 (unstarted future over)
        assert (
            await client.post(
                "/api/matches/demo/predictions",
                json={"innings": 1, "over": 2, "bucket": "0-5"},
                headers=fh,
            )
        ).status_code == 201
        assert (
            await client.post(
                "/api/matches/demo/predictions",
                json={"innings": 1, "over": 5, "bucket": "11+"},
                headers=fh,
            )
        ).status_code == 201

        # Complete over 1 with 6 wickets, then end innings 1 on ball 4 of over 2 with 4 more wickets (0 runs).
        await _bowl(client, admin_headers, *([{"event_type": "wicket"}] * 10))

        # Check match rolled into cycle=2, innings=2
        m = (await client.get("/api/matches")).json()["matches"][0]
        assert m["cycle"] == 2 and m["innings"] == 2

        by_over = {p["over"]: p for p in fake_db.predictions._docs}
        # Final partial over 2 WAS scored!
        assert by_over[2]["status"] == "scored"
        assert by_over[2]["actual_runs"] == 0
        assert by_over[2]["points"] == 10
        # Unstarted future over 5 WAS voided (0 points)!
        assert by_over[5]["status"] == "void"
        assert by_over[5]["points"] == 0

        # Cycle 2, innings 2, over 1 is OPEN for the same fan (isolated from cycle 1!)
        c2_pred = await client.post(
            "/api/matches/demo/predictions",
            json={"innings": 2, "over": 1, "bucket": "6-10"},
            headers=fh,
        )
        assert c2_pred.status_code == 201
        assert c2_pred.json()["prediction"]["cycle"] == 2
        assert c2_pred.json()["prediction"]["innings"] == 2


async def test_leaderboard_deterministic_tie_breaking_and_restart_persistence(
    fake_db: FakeDatabase,
) -> None:
    await ensure_indexes(fake_db)
    ws_manager = ConnectionManager()
    match_repo = MatchRepository(fake_db)
    ball_repo = BallRepository(fake_db)
    pred_repo = PredictionRepository(fake_db)
    lb_repo = LeaderboardRepository(fake_db)

    match_service = MatchService(match_repo, ball_repo, ws_manager=ws_manager, client=fake_db.client)
    pred_service = PredictionService(
        match_repo, ball_repo, pred_repo, lb_repo,
        ws_manager=ws_manager, match_service=match_service, client=fake_db.client,
    )
    await match_service.ensure_demo_match()

    t1 = datetime(2026, 12, 21, 10, 0, 0, tzinfo=timezone.utc)
    t2 = t1 + timedelta(seconds=5)

    # All 3 have 10 points:
    # - "Alpha Exact" (1 exact, 0 partial, 1 total, t2) beats "Beta Partials" (0 exact, 3+ partial)
    # - "Early Exact" (1 exact, 1 total, t1) beats "Alpha Exact" (1 exact, 1 total, t2)
    await lb_repo.increment_user_score(
        match_id="demo", user_id="u_alpha", display_name="Alpha Exact",
        points=10, is_exact=True, is_partial=False, updated_at=t2,
    )
    await lb_repo.increment_user_score(
        match_id="demo", user_id="u_early", display_name="Early Exact",
        points=10, is_exact=True, is_partial=False, updated_at=t1,
    )
    await lb_repo.increment_user_score(
        match_id="demo", user_id="u_fewer", display_name="Fewer Attempts",
        points=10, is_exact=True, is_partial=False, updated_at=t2,
    )
    await lb_repo.increment_user_score(
        match_id="demo", user_id="u_more", display_name="More Attempts",
        points=10, is_exact=True, is_partial=False, updated_at=t1,
    )
    # Give u_more a second (miss) prediction so total_predictions=2
    await lb_repo.increment_user_score(
        match_id="demo", user_id="u_more", display_name="More Attempts",
        points=0, is_exact=False, is_partial=False, updated_at=t1,
    )

    lb1 = await pred_service.get_leaderboard("demo")
    expected_order = ["Early Exact", "Alpha Exact", "Fewer Attempts", "More Attempts"]
    assert [e.display_name for e in lb1.entries] == expected_order

    # Simulate application restart with brand-new service instances against same DB
    restarted_pred_service = PredictionService(
        MatchRepository(fake_db),
        BallRepository(fake_db),
        PredictionRepository(fake_db),
        LeaderboardRepository(fake_db),
        client=fake_db.client,
    )
    lb2 = await restarted_pred_service.get_leaderboard("demo")
    assert [e.display_name for e in lb2.entries] == expected_order
    assert [e.total_points for e in lb2.entries] == [10, 10, 10, 10]


async def test_startup_reconciliation_scores_pending_prediction_from_completed_over(
    fake_db: FakeDatabase,
) -> None:
    await ensure_indexes(fake_db)
    match_repo = MatchRepository(fake_db)
    ball_repo = BallRepository(fake_db)
    pred_repo = PredictionRepository(fake_db)
    lb_repo = LeaderboardRepository(fake_db)

    match_service = MatchService(match_repo, ball_repo, client=fake_db.client)
    pred_service = PredictionService(
        match_repo, ball_repo, pred_repo, lb_repo,
        match_service=match_service, client=fake_db.client,
    )
    await match_service.ensure_demo_match()

    # Insert a pending prediction for over 1, then complete over 1 WITHOUT prediction_service wired
    await pred_repo.insert_prediction(
        {
            "match_id": "demo",
            "cycle": 1,
            "innings": 1,
            "over": 1,
            "user_id": "u1",
            "display_name": "Recovery Fan",
            "bucket": "6-10",
            "status": "pending",
            "actual_runs": None,
            "actual_bucket": None,
            "result": None,
            "points": 0,
            "created_at": datetime.now(timezone.utc),
            "scored_at": None,
        }
    )
    for _ in range(6):
        await match_service.record_ball("demo", SimulateBallRequest(event_type="run", runs_batter=1))

    # Simulate restart reconciliation
    handled = await pred_service.reconcile_pending_predictions("demo")
    assert handled == 1

    # Running reconciliation again must be a no-op
    assert await pred_service.reconcile_pending_predictions("demo") == 0

    lb = await pred_service.get_leaderboard("demo")
    assert len(lb.entries) == 1
    assert lb.entries[0].display_name == "Recovery Fan"
    assert lb.entries[0].total_points == 10
