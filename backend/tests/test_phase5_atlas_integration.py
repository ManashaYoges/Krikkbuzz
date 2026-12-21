"""Real MongoDB Atlas integration tests for Phase 5 (isolated database).

Uses ``krikbuzz_live_test_phase5`` so the real ``krikbuzz_live`` demo match is
never read, modified, or deleted. Uses mocked Gemini moderation so CI/tests do
not depend on live LLM API calls.
"""

from __future__ import annotations

import asyncio

import pytest

from app.core.config import get_settings
from app.core.database import DatabaseManager, ensure_indexes
from app.core.exceptions import AppError
from app.models.auth import UserPublic
from app.models.chat import ChatMessageCreateRequest, ModerationDecision
from app.repositories.chat_repository import ChatRepository
from app.repositories.match_repository import MatchRepository
from app.services.chat_service import ChatService

pytestmark = pytest.mark.atlas

ISOLATED_TEST_DB = "krikbuzz_live_test_phase5"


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


class _AllowAllModeration:
    provider_name = "mock_gemini"

    async def evaluate_message(self, text: str) -> ModerationDecision:
        return ModerationDecision(allowed=True, reason=None)


@pytest.fixture
async def atlas_p5_db():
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


async def test_atlas_chat_indexes_and_atomic_rate_limit_burst(atlas_p5_db) -> None:
    chat_idxs = await atlas_p5_db.chat_messages.index_information()
    assert "idx_chat_match_created" in chat_idxs
    assert "idx_chat_match_user_created" in chat_idxs

    match_repo = MatchRepository(atlas_p5_db)
    await match_repo.ensure_demo_match()
    chat_repo = ChatRepository(atlas_p5_db)
    svc = ChatService(
        match_repo,
        chat_repo,
        _AllowAllModeration(),
        client=atlas_p5_db.client,
    )
    fan = UserPublic(id="u_atlas_chat", email="c@example.com", username="Atlas Chatter", name="Atlas Chatter", role="fan")

    async def _try_send(idx: int) -> int:
        try:
            await svc.send_message("demo", ChatMessageCreateRequest(text=f"atlas msg {idx}"), fan)
            return 201
        except AppError as exc:
            return exc.status_code

    statuses = sorted(await asyncio.gather(*(_try_send(i) for i in range(8))))
    assert statuses == [201, 201, 201, 201, 201, 429, 429, 429]
    stored = await chat_repo.get_recent_messages("demo")
    assert len(stored) == 5


async def test_atlas_chat_transaction_rolls_back_on_rate_limit_write_failure(atlas_p5_db) -> None:
    """If rate-limit persistence fails inside txn, the chat message MUST roll back too."""
    match_repo = MatchRepository(atlas_p5_db)
    await match_repo.ensure_demo_match()
    chat_repo = ChatRepository(atlas_p5_db)
    svc = ChatService(
        match_repo,
        chat_repo,
        _AllowAllModeration(),
        client=atlas_p5_db.client,
    )
    fan = UserPublic(id="u_atlas_rb", email="rb@example.com", username="RB Fan", name="RB Fan", role="fan")

    original_save = chat_repo.save_rate_limit_window

    async def failing_save(*args, **kwargs):
        raise RuntimeError("Simulated Atlas rate-limit write failure")

    chat_repo.save_rate_limit_window = failing_save  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="Simulated Atlas rate-limit write failure"):
        await svc.send_message("demo", ChatMessageCreateRequest(text="should rollback"), fan)

    assert await chat_repo.get_recent_messages("demo") == []

    chat_repo.save_rate_limit_window = original_save  # type: ignore[method-assign]
    resp = await svc.send_message("demo", ChatMessageCreateRequest(text="now ok"), fan)
    assert resp.message.text == "now ok"
    assert len(await chat_repo.get_recent_messages("demo")) == 1
