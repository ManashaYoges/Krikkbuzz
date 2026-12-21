"""Real MongoDB Atlas integration tests for Phase 6 (isolated database).

Uses ``krikbuzz_live_test_phase6`` so the real ``krikbuzz_live`` demo match is
never read, modified, or deleted. Uses mocked Gemini providers so CI/tests do
not depend on live LLM API calls.
"""

from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.core.database import DatabaseManager, ensure_indexes
from app.models.ai import AskModelOutput, AskRequest
from app.models.match import SimulateBallRequest
from app.repositories.ball_repository import BallRepository
from app.repositories.match_repository import MatchRepository
from app.services.ask_service import AskService
from app.services.commentary_worker import CommentaryWorker
from app.services.match_service import MatchService

pytestmark = pytest.mark.atlas

ISOLATED_TEST_DB = "krikbuzz_live_test_phase6"


async def _clear_test_collections(db) -> None:
    for name in (
        "users",
        "matches",
        "balls",
        "predictions",
        "leaderboard",
        "chat_messages",
        "chat_rate_limits",
    ):
        await db[name].delete_many({})


class _MockCommentary:
    provider_name = "mock_gemini"

    def __init__(self) -> None:
        self.calls = 0

    async def generate_commentary(self, facts, *, recent_lines=None) -> str:
        self.calls += 1
        return f"Seq {facts['seq']}: {facts['batter']} scores {facts['runs_total']} off {facts['bowler']}."


class _MockAsk:
    model_name = "mock-gemini-2.5-flash"

    def __init__(self) -> None:
        self.last_context = None

    async def answer_question(self, question: str, match_context: dict) -> AskModelOutput:
        self.last_context = match_context
        ci = match_context["current_innings"]
        return AskModelOutput(
            supported=True,
            answer=f"{ci['runs']} runs, {ci['sixes']} sixes, {ci['wickets']} wickets.",
            cited_seqs=[match_context["grounded_on_seq"]],
        )


@pytest.fixture
async def atlas_p6_db():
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


async def test_atlas_commentary_persistence_dedup_history_and_ask_grounding(atlas_p6_db) -> None:
    ball_idxs = await atlas_p6_db.balls.index_information()
    assert "idx_balls_match_commentary_status" in ball_idxs

    match_repo = MatchRepository(atlas_p6_db)
    ball_repo = BallRepository(atlas_p6_db)
    ms = MatchService(match_repo, ball_repo, client=atlas_p6_db.client)
    await ms.ensure_demo_match()

    await ms.record_ball("demo", SimulateBallRequest(event_type="six"))
    await ms.record_ball("demo", SimulateBallRequest(event_type="wide", runs_extra=1))
    await ms.record_ball("demo", SimulateBallRequest(event_type="wicket", wicket_kind="bowled"))

    comm = _MockCommentary()
    worker = CommentaryWorker(ball_repo, comm)
    assert await worker.process_ball("demo", 1) is True
    # Calling again must NOT overwrite or invoke provider again
    assert await worker.process_ball("demo", 1) is False
    assert comm.calls == 1

    # Remaining 2 pending balls discovered by recovery
    incomplete = await ball_repo.find_incomplete_commentary("demo", statuses=["pending"])
    assert [d["seq"] for d in incomplete] == [2, 3]
    for d in incomplete:
        assert await worker.process_ball("demo", int(d["seq"])) is True

    # Ordered commentary history
    history = await ball_repo.get_commentary_history("demo", limit=10)
    assert [h["seq"] for h in history] == [1, 2, 3]
    assert all(h["commentary_status"] == "generated" for h in history)

    # Exact Ask grounding from real Atlas documents
    ask_provider = _MockAsk()
    ask_svc = AskService(match_repo, ball_repo, ask_provider)
    resp = await ask_svc.ask("demo", AskRequest(question="How many runs and sixes?"))
    assert resp.supported is True
    ctx = ask_provider.last_context
    assert ctx["current_innings"]["runs"] == 7
    assert ctx["current_innings"]["extras"] == 1
    assert ctx["current_innings"]["sixes"] == 1
    assert ctx["current_innings"]["wickets"] == 1
    assert ctx["current_innings"]["legal_balls"] == 2
    assert [c.seq for c in resp.citations] == [3]
