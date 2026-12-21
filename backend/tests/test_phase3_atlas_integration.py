"""Real MongoDB Atlas integration tests for Phase 3 (isolated test database).

Uses ``krikbuzz_live_test_phase3`` so production/demo data in ``krikbuzz_live``
is never read, modified, or deleted. Never prints or exposes connection strings.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from pymongo.errors import DuplicateKeyError

from app.core.config import get_settings
from app.core.database import DatabaseManager, ensure_indexes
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
