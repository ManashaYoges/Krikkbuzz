"""Real MongoDB Atlas integration tests for Phase 4 (isolated database).

Uses ``krikbuzz_live_test_phase4`` so the real ``krikbuzz_live`` demo match is
never read, modified, or deleted.
"""

from __future__ import annotations

import asyncio

import pytest
from pymongo.errors import DuplicateKeyError

from app.core.config import get_settings
from app.core.database import DatabaseManager, ensure_indexes
from app.models.auth import UserPublic
from app.models.match import SimulateBallRequest
from app.models.prediction import PredictionCreateRequest
from app.repositories.ball_repository import BallRepository
from app.repositories.leaderboard_repository import LeaderboardRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.prediction_repository import PredictionRepository
from app.services.match_service import MatchService
from app.services.prediction_service import PredictionService

pytestmark = pytest.mark.atlas

ISOLATED_TEST_DB = "krikbuzz_live_test_phase4"


async def _clear_test_collections(db) -> None:
    for name in ("users", "matches", "balls", "predictions", "leaderboard", "chat_messages"):
        await db[name].delete_many({})


@pytest.fixture
async def atlas_p4_db():
    settings = get_settings()
    if not settings.MONGODB_URI or "localhost" in settings.MONGODB_URI:
        pytest.skip("Real MongoDB Atlas URI not configured in backend/.env")

    mgr = DatabaseManager(uri=settings.MONGODB_URI, db_name=ISOLATED_TEST_DB)
    db = await mgr.connect()
    if not await mgr.ping():
        await mgr.close()
        pytest.skip("MongoDB Atlas unreachable")

    await ensure_indexes(db)
    await _clear_test_collections(db)
    try:
        yield db
    finally:
        await _clear_test_collections(db)
        await mgr.close()


def _wire_services(db):
    match_repo = MatchRepository(db)
    ball_repo = BallRepository(db)
    pred_repo = PredictionRepository(db)
    lb_repo = LeaderboardRepository(db)
    pred_service = PredictionService(
        match_repo, ball_repo, pred_repo, lb_repo, client=db.client
    )
    match_service = MatchService(
        match_repo, ball_repo, client=db.client, prediction_service=pred_service
    )
    pred_service.bind_match_service(match_service)
    return match_service, pred_service, pred_repo, lb_repo


async def test_atlas_phase4_indexes_and_unique_prediction_constraint(atlas_p4_db) -> None:
    pred_idxs = await atlas_p4_db.predictions.index_information()
    assert "uq_predictions_match_cycle_innings_over_user" in pred_idxs
    assert pred_idxs["uq_predictions_match_cycle_innings_over_user"].get("unique") is True
    assert "idx_predictions_settlement_v2" in pred_idxs

    lb_idxs = await atlas_p4_db.leaderboard.index_information()
    assert lb_idxs["uq_leaderboard_match_user"].get("unique") is True
    assert "idx_leaderboard_ranking_v2" in lb_idxs

    match_service, pred_service, _, _ = _wire_services(atlas_p4_db)
    await match_service.ensure_demo_match()
    fan = UserPublic(id="u_atlas_1", email="a@example.com", username="Atlas Fan", name="Atlas Fan", role="fan")
    await pred_service.create_prediction("demo", PredictionCreateRequest(innings=1, over=1, bucket="6-10"), fan)

    # Raw duplicate insert must be rejected by MongoDB's unique compound index
    with pytest.raises(DuplicateKeyError):
        await atlas_p4_db.predictions.insert_one(
            {
                "match_id": "demo",
                "cycle": 1,
                "innings": 1,
                "over": 1,
                "user_id": "u_atlas_1",
                "bucket": "0-5",
                "status": "pending",
            }
        )


async def test_atlas_atomic_over_settlement_rollback_and_idempotency(atlas_p4_db) -> None:
    """Verify ACID rollback if settlement fails mid-over and zero double-scoring on retry."""
    match_service, pred_service, pred_repo, lb_repo = _wire_services(atlas_p4_db)
    await match_service.ensure_demo_match()

    alice = UserPublic(id="u_alice", email="alice@example.com", username="Alice", name="Alice", role="fan")
    bob = UserPublic(id="u_bob", email="bob@example.com", username="Bob", name="Bob", role="fan")
    await pred_service.create_prediction("demo", PredictionCreateRequest(innings=1, over=1, bucket="6-10"), alice)
    await pred_service.create_prediction("demo", PredictionCreateRequest(innings=1, over=1, bucket="11+"), bob)

    # Bowl a wide (+1) + 5 dots + 1 four + 1 single = 6 legal balls, total runs = 6 (bucket 6-10)
    await match_service.record_ball("demo", SimulateBallRequest(event_type="wide", runs_extra=1))
    # Verify wide locks over 1 on real Atlas
    charlie = UserPublic(id="u_charlie", email="c@example.com", username="Charlie", name="Charlie", role="fan")
    with pytest.raises(Exception) as exc_info:
        await pred_service.create_prediction("demo", PredictionCreateRequest(innings=1, over=1, bucket="0-5"), charlie)
    assert getattr(exc_info.value, "status_code", None) == 409

    for _ in range(4):
        await match_service.record_ball("demo", SimulateBallRequest(event_type="dot"))
    await match_service.record_ball("demo", SimulateBallRequest(event_type="four"))

    # Inject failure during leaderboard update on the 6th legal ball -> ENTIRE txn must roll back!
    original_inc = lb_repo.increment_user_score

    async def fail_inc(**kwargs):
        raise RuntimeError("Simulated Atlas settlement failure")

    lb_repo.increment_user_score = fail_inc  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="Simulated Atlas settlement failure"):
        await match_service.record_ball("demo", SimulateBallRequest(event_type="run", runs_batter=1))

    # Ball seq=7 must NOT exist, predictions MUST remain pending, leaderboard MUST remain empty!
    m_after_abort = await match_service.get_match("demo")
    assert m_after_abort.last_seq == 6
    assert m_after_abort.scoreboard.legal_balls == 5
    pending = await pred_repo.find_pending_for_over("demo", 1, 1, 1)
    assert len(pending) == 2
    assert (await pred_service.get_leaderboard("demo")).entries == []

    # Restore leaderboard write and replay the 6th legal ball -> commits atomically!
    lb_repo.increment_user_score = original_inc  # type: ignore[method-assign]
    await match_service.record_ball("demo", SimulateBallRequest(event_type="run", runs_batter=1))

    # Duplicate settlement call must NOT double-award points
    assert await pred_service.settle_over("demo", 1, 1, 1) is None

    lb = await pred_service.get_leaderboard("demo")
    assert [e.display_name for e in lb.entries] == ["Alice", "Bob"]
    assert [e.total_points for e in lb.entries] == [10, 3]
    assert lb.entries[0].correct_predictions == 1
    assert lb.entries[1].partial_predictions == 1
