"""Real MongoDB Atlas integration tests for Phase 3 (isolated test database).

Uses ``krikbuzz_live_test_phase3`` so production/demo data in ``krikbuzz_live``
is never read, modified, or deleted. Never prints or exposes connection strings.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from pymongo.errors import DuplicateKeyError

from app.core.config import Settings, get_settings
from app.core.database import DatabaseManager, ensure_indexes
from app.main import create_app
from app.models.match import SimulateBallRequest
from app.repositories.ball_repository import BallRepository
from app.repositories.match_repository import MatchRepository
from app.services.match_service import MatchService

pytestmark = pytest.mark.atlas

ISOLATED_TEST_DB = "krikbuzz_live_test_phase3"


async def _clear_test_collections(db) -> None:
    """Clean isolated test collections without requiring dropDatabase privilege."""
    for name in ("users", "matches", "balls", "predictions", "leaderboard", "chat_messages"):
        await db[name].delete_many({})


@pytest.fixture
async def atlas_db():
    settings = get_settings()
    if not settings.MONGODB_URI or "localhost" in settings.MONGODB_URI:
        pytest.skip("Real MongoDB Atlas URI not configured in backend/.env")

    mgr = DatabaseManager(uri=settings.MONGODB_URI, db_name=ISOLATED_TEST_DB)
    db = await mgr.connect()
    connected = await mgr.ping()
    if not connected:
        await mgr.close()
        pytest.skip("MongoDB Atlas unreachable")

    # Ensure clean isolated database before and after each integration test.
    await ensure_indexes(db)
    await _clear_test_collections(db)
    try:
        yield db
    finally:
        await _clear_test_collections(db)
        await mgr.close()


async def test_atlas_indexes_and_unique_sequence_constraint(atlas_db) -> None:
    ball_idxs = await atlas_db.balls.index_information()
    assert "uq_balls_match_seq" in ball_idxs
    assert ball_idxs["uq_balls_match_seq"].get("unique") is True

    now = datetime.now(timezone.utc)
    doc = {
        "match_id": "demo",
        "seq": 1,
        "cycle": 1,
        "innings": 1,
        "over": 1,
        "ball_in_over": 1,
        "delivery_attempt": 1,
        "over_ball_label": "0.1",
        "is_legal": True,
        "event_type": "dot",
        "runs_batter": 0,
        "runs_extra": 0,
        "runs_total": 0,
        "extra_type": None,
        "is_wicket": False,
        "wicket_kind": None,
        "batter": "R. Sharma",
        "bowler": "M. Starc",
        "description": "Dot ball",
        "scoreboard_snapshot": {
            "runs": 0,
            "runs_batter": 0,
            "wickets": 0,
            "legal_balls": 1,
            "overs_display": "0.1",
            "run_rate": 0.0,
            "extras": 0,
            "current_over": 1,
        },
        "commentary": None,
        "commentary_status": "pending",
        "source": "simulator",
        "created_at": now,
    }
    await atlas_db.balls.insert_one(doc)
    with pytest.raises(DuplicateKeyError):
        await atlas_db.balls.insert_one({**doc})


async def test_atlas_atomic_persistence_scoring_and_replay_queries(atlas_db) -> None:
    service = MatchService(MatchRepository(atlas_db), BallRepository(atlas_db))
    demo = await service.ensure_demo_match()
    assert demo.id == "demo"
    assert demo.last_seq == 0

    # Concurrent ingestion against real Atlas must assign strictly unique seq 1..6.
    deliveries = [
        SimulateBallRequest(event_type="wide", runs_extra=1),
        SimulateBallRequest(event_type="dot"),
        SimulateBallRequest(event_type="run", runs_batter=1),
        SimulateBallRequest(event_type="four"),
        SimulateBallRequest(event_type="six"),
        SimulateBallRequest(event_type="no_ball", runs_batter=2, runs_extra=1),
    ]
    results = await asyncio.gather(
        *(service.record_ball("demo", req, source="admin_manual") for req in deliveries)
    )
    assert sorted(r.ball.seq for r in results) == [1, 2, 3, 4, 5, 6]

    # Verify cumulative scoreboard matches exact cricket math regardless of arrival order:
    # runs: 1 (wide) + 0 + 1 + 4 + 6 + 3 (no_ball+2) = 15
    # runs_batter: 0 + 0 + 1 + 4 + 6 + 2 = 13
    # extras: 1 (wide) + 1 (no_ball) = 2
    # legal_balls: 4 (dot, 1, 4, 6); wide & no_ball are illegal!
    match = await service.get_match("demo")
    assert match.last_seq == 6
    assert match.scoreboard.runs == 15
    assert match.scoreboard.runs_batter == 13
    assert match.scoreboard.extras == 2
    assert match.scoreboard.legal_balls == 4
    assert match.scoreboard.overs_display == "0.4"
    assert match.scoreboard.run_rate == round((15 * 6) / 4, 2)

    # Verify ascending replay query with since=3.
    replay = await service.get_balls_since("demo", since=3)
    assert replay.latest_seq == 6
    assert [b.seq for b in replay.balls] == [4, 5, 6]

    # Resume check: ensure_demo_match does not reset or duplicate existing Atlas match.
    resumed = await service.ensure_demo_match()
    assert resumed.last_seq == 6
    assert resumed.scoreboard.runs == 15
    assert len((await service.list_matches()).matches) == 1


async def test_atlas_backend_restart_resumes_simulator_without_duplicates(atlas_db) -> None:
    """Stop & restart full FastAPI lifespan against isolated Atlas DB and verify continuity."""
    base_settings = get_settings()
    iso_settings = Settings(
        APP_ENV="test",
        MONGODB_URI=base_settings.MONGODB_URI,
        MONGODB_DB_NAME=ISOLATED_TEST_DB,
        JWT_SECRET_KEY=base_settings.JWT_SECRET_KEY,
        SIMULATOR_ENABLED=True,
        SIMULATOR_INTERVAL_SECONDS=0.15,
        REDIS_URL="",
        LOG_LEVEL="WARNING",
    )

    # First server run
    app1 = create_app(settings_override=iso_settings, start_simulator=True)
    async with app1.router.lifespan_context(app1):
        for _ in range(40):
            m = await app1.state.match_service.get_match("demo")
            if m.last_seq >= 4:
                break
            await asyncio.sleep(0.1)
    # Wait briefly to ensure shutdown stopped everything cleanly
    matches_after_stop = await atlas_db.matches.find({}).to_list(length=10)
    assert len(matches_after_stop) == 1
    balls_after_stop = await atlas_db.balls.find({"match_id": "demo"}).sort("seq", 1).to_list(length=500)
    max_seq_before = balls_after_stop[-1]["seq"]
    assert [b["seq"] for b in balls_after_stop] == list(range(1, max_seq_before + 1))

    # Second server run (simulated restart)
    app2 = create_app(settings_override=iso_settings, start_simulator=True)
    async with app2.router.lifespan_context(app2):
        for _ in range(40):
            m = await app2.state.match_service.get_match("demo")
            if m.last_seq >= max_seq_before + 3:
                break
            await asyncio.sleep(0.1)

    matches_after_restart = await atlas_db.matches.find({}).to_list(length=10)
    assert len(matches_after_restart) == 1
    match_doc = matches_after_restart[0]

    balls_after_restart = await atlas_db.balls.find({"match_id": "demo"}).sort("seq", 1).to_list(length=500)
    seqs = [b["seq"] for b in balls_after_restart]
    assert seqs[-1] >= max_seq_before + 3
    assert seqs == list(range(1, len(balls_after_restart) + 1))
    assert match_doc["last_seq"] == seqs[-1]

    # Verify scoreboard matches persisted deliveries for the active cycle
    active_cycle = match_doc["cycle"]
    cycle_balls = [b for b in balls_after_restart if b["cycle"] == active_cycle]
    sb = match_doc["scoreboard"]
    expected_runs = sum(b["runs_total"] for b in cycle_balls)
    expected_batter = sum(b["runs_batter"] for b in cycle_balls)
    expected_extras = sum(b["runs_extra"] for b in cycle_balls)
    expected_wickets = sum(1 for b in cycle_balls if b["is_wicket"])
    expected_legal = sum(1 for b in cycle_balls if b["is_legal"])
    expected_rr = round((expected_runs * 6) / expected_legal, 2) if expected_legal > 0 else 0.0
    assert sb["runs"] == expected_runs
    assert sb["runs_batter"] == expected_batter
    assert sb["extras"] == expected_extras
    assert sb["wickets"] == expected_wickets
    assert sb["legal_balls"] == expected_legal
    assert sb["overs_display"] == f"{expected_legal // 6}.{expected_legal % 6}"
    assert sb["run_rate"] == expected_rr


async def test_atlas_transaction_aborts_atomically_on_mid_write_failure(atlas_db) -> None:
    """Real MongoDB Atlas ACID txn rollback test against isolated DB.

    Injects a failure right before ``insert_ball`` AFTER ``commit_ball_state`` has
    already updated ``matches`` inside the same transaction session. Atlas MUST
    roll back ``matches.last_seq`` and ``matches.scoreboard`` atomically so no
    sequence gap or stale state ever persists.
    """
    ball_repo = BallRepository(atlas_db)
    service = MatchService(
        MatchRepository(atlas_db),
        ball_repo,
        client=atlas_db.client,
    )
    assert await service._supports_transactions() is True
    await service.ensure_demo_match()

    # Commit seq=1 cleanly
    r1 = await service.record_ball("demo", SimulateBallRequest(event_type="four"))
    assert r1.ball.seq == 1

    original_insert = ball_repo.insert_ball

    async def aborting_insert(document: dict, *, session=None):
        # Verify matches update IS visible inside our uncommitted transaction session
        in_txn_match = await atlas_db.matches.find_one({"_id": "demo"}, session=session)
        assert in_txn_match is not None and in_txn_match["last_seq"] == 2
        raise RuntimeError("Simulated hard failure before ball insert commit")

    ball_repo.insert_ball = aborting_insert  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="Simulated hard failure"):
        await service.record_ball("demo", SimulateBallRequest(event_type="six"))

    # After abort, Atlas MUST have rolled back last_seq and scoreboard completely!
    persisted_match = await atlas_db.matches.find_one({"_id": "demo"})
    assert persisted_match is not None
    assert persisted_match["last_seq"] == 1
    assert persisted_match["scoreboard"]["runs"] == 4
    assert persisted_match["scoreboard"]["sixes"] == 0
    persisted_balls = await atlas_db.balls.find({"match_id": "demo"}).sort("seq", 1).to_list(length=10)
    assert [b["seq"] for b in persisted_balls] == [1]

    # Restore insert_ball -> next delivery receives seq=2 with zero gap!
    ball_repo.insert_ball = original_insert  # type: ignore[method-assign]
    r2 = await service.record_ball("demo", SimulateBallRequest(event_type="six"))
    assert r2.ball.seq == 2
    final_match = await atlas_db.matches.find_one({"_id": "demo"})
    assert final_match is not None
    assert final_match["last_seq"] == 2
    assert final_match["scoreboard"]["runs"] == 10
    final_balls = await atlas_db.balls.find({"match_id": "demo"}).sort("seq", 1).to_list(length=10)
    assert [b["seq"] for b in final_balls] == [1, 2]
