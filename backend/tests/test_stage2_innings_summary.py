"""Stage 2 (G2) AI Innings Summary unit tests and isolated Atlas integration test.

All unit tests mock Gemini deterministically (no live API calls). The optional
``@pytest.mark.atlas`` test uses isolated database ``krikbuzz_live_test_stage2_g2``
and never touches ``krikbuzz_live``.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from httpx import ASGITransport, AsyncClient
import pytest

from app.core.config import Settings, get_settings
from app.core.database import DatabaseManager, ensure_indexes
from app.models.match import SimulateBallRequest
from app.repositories.ball_repository import BallRepository
from app.repositories.innings_summary_repository import InningsSummaryRepository
from app.repositories.match_repository import MatchRepository
from app.services.ai_service import (
    AIServiceUnavailableError,
    GeminiInningsSummaryService,
    parse_innings_summary_output,
    validate_innings_highlights,
)
from app.services.innings_summary_service import InningsSummaryService
from app.services.match_service import MatchService
from tests.conftest import TEST_JWT_SECRET, FakeDatabase

ISOLATED_G2_DB = "krikbuzz_live_test_stage2_g2"


def _make_settings(**overrides: Any) -> Settings:
    base = {
        "APP_ENV": "test",
        "JWT_SECRET_KEY": TEST_JWT_SECRET,
        "GEMINI_API_KEY": "fake-test-key-never-real",
        "GEMINI_MODEL": "gemini-3.5-flash-lite",
        "GEMINI_TIMEOUT_SECONDS": 0.2,
        "REDIS_URL": "",
        "COMMENTARY_ENABLED": False,
        "SIMULATOR_ENABLED": False,
    }
    base.update(overrides)
    return Settings(**base)


def _client(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


class _StubSummaryProvider:
    model_name = "mock-gemini-3.5-flash-lite"

    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls = 0
        self.last_context: dict[str, Any] | None = None

    async def generate_innings_highlights(self, innings_context: dict[str, Any]) -> list[str]:
        self.calls += 1
        self.last_context = innings_context
        return await self._handler(innings_context)


def _valid_highlights_for(ctx: dict[str, Any]) -> list[str]:
    st = ctx["stats"]
    team = ctx["batting_team"]["name"]
    lines = [
        f"{team} reached {st['runs']}/{st['wickets']} in {st['overs_display']} overs at RR {st['run_rate']:.2f}.",
        f"Top batter {st['top_batter']['batter']} scored {st['top_batter']['runs']} runs off {st['top_batter']['balls_faced']} balls.",
    ]
    if st.get("highest_over"):
        ov = st["highest_over"]
        lines.append(f"Highest-scoring over was over {ov['over']} with {ov['runs']} runs.")
    else:
        lines.append(f"Innings {ctx['innings']} recorded {st['deliveries_count']} deliveries with {st['extras']} extras.")
    return lines


def _sample_context(*, runs: int = 15, wickets: int = 1, fours: int = 1, sixes: int = 1) -> dict[str, Any]:
    return {
        "innings": 1,
        "cycle": 1,
        "innings_complete": False,
        "batting_team": {"code": "IND", "name": "India"},
        "bowling_team": {"code": "AUS", "name": "Australia"},
        "stats": {
            "runs": runs,
            "wickets": wickets,
            "overs_display": "1.0",
            "run_rate": float(runs),
            "fours": fours,
            "sixes": sixes,
            "extras": 1,
            "deliveries_count": 7,
            "top_batter": {
                "batter": "R. Sharma",
                "runs": 10,
                "balls_faced": 4,
                "fours": fours,
                "sixes": sixes,
                "dismissed": wickets > 0,
            },
            "best_bowler": {
                "bowler": "M. Starc",
                "runs_conceded": runs,
                "wickets": wickets,
                "overs_display": "1.0",
            },
            "highest_over": {"over": 1, "runs": runs, "wickets": wickets, "legal_balls": 6},
        },
        "known_players": ["R. Sharma", "V. Kohli", "M. Starc"],
    }


# ---------------------------------------------------------------------------
# Output parsing & grounding validation unit tests
# ---------------------------------------------------------------------------


def test_parse_innings_summary_output_rejects_malformed_and_wrong_count() -> None:
    for bad in (
        None,
        "",
        "not json",
        '{"wrong": []}',
        '{"highlights": ["Only one highlight sentence."]}',
        '{"highlights": ["One valid line here.", "Two valid lines here."]}',
        '{"highlights": ["One valid line.", "Two valid line.", "Three valid line.", "Four valid line."]}',
    ):
        with pytest.raises(AIServiceUnavailableError):
            parse_innings_summary_output(bad)

    ok = parse_innings_summary_output(
        '{"highlights": ["India reached 15/1 in 1.0 overs.", "R. Sharma scored 10 runs.", "M. Starc took 1 wicket."]}'
    )
    assert len(ok) == 3


def test_validate_innings_highlights_rejects_unsupported_stats_players_and_events() -> None:
    ctx = _sample_context(runs=15, wickets=1, fours=1, sixes=1)

    # Valid grounded output passes.
    valid = [
        "India reached 15/1 in 1.0 overs.",
        "R. Sharma scored 10 runs off 4 balls.",
        "M. Starc took 1 wicket in over 1.",
    ]
    assert validate_innings_highlights(valid, ctx) == valid

    # Duplicate highlights rejected.
    with pytest.raises(AIServiceUnavailableError, match="duplicate"):
        validate_innings_highlights([valid[0], valid[0], valid[2]], ctx)

    # Invented number (99 runs) rejected.
    with pytest.raises(AIServiceUnavailableError, match="statistic"):
        validate_innings_highlights(
            ["India reached 99/1 in 1.0 overs.", valid[1], valid[2]],
            ctx,
        )

    # Unknown player rejected.
    with pytest.raises(AIServiceUnavailableError, match="unknown player"):
        validate_innings_highlights(
            ["D. Warner smashed 10 runs off 4 balls.", valid[0], valid[2]],
            ctx,
        )

    # Invented shot type / edge / emotion / fielding rejected.
    for bad_line in (
        "R. Sharma hit a glorious cover drive for 10 runs.",
        "R. Sharma edged one as India reached 15/1.",
        "The crowd roared as India reached 15/1.",
        "R. Sharma and V. Kohli built a 10 run partnership.",
    ):
        with pytest.raises(AIServiceUnavailableError):
            validate_innings_highlights([bad_line, valid[0], valid[2]], ctx)

    # Invented events when persisted counts are zero rejected.
    zero_ctx = _sample_context(runs=4, wickets=0, fours=0, sixes=0)
    with pytest.raises(AIServiceUnavailableError, match="wicket"):
        validate_innings_highlights(
            [
                "India reached 4/0 in 1.0 overs.",
                "M. Starc bowled R. Sharma in over 1.",
                "Over 1 produced 4 runs in total.",
            ],
            zero_ctx,
        )
    with pytest.raises(AIServiceUnavailableError, match="six"):
        validate_innings_highlights(
            [
                "India reached 4/0 in 1.0 overs.",
                "R. Sharma hit a six in over 1.",
                "Over 1 produced 4 runs in total.",
            ],
            zero_ctx,
        )
    with pytest.raises(AIServiceUnavailableError, match="four"):
        validate_innings_highlights(
            [
                "India reached 4/0 in 1.0 overs.",
                "R. Sharma hit a four in over 1.",
                "Over 1 produced 4 runs in total.",
            ],
            zero_ctx,
        )

    # Negated phrasing when count is zero IS permitted.
    assert len(
        validate_innings_highlights(
            [
                "India reached 4/0 in 1.0 overs with no wickets lost.",
                "Over 1 produced 4 runs with no sixes recorded.",
                "R. Sharma faced 4 balls with no fours hit.",
            ],
            zero_ctx,
        )
    ) == 3


async def test_gemini_innings_summary_service_timeout_error_and_missing_key() -> None:
    ctx = _sample_context()

    # Missing API key fails safely.
    no_key = GeminiInningsSummaryService(_make_settings(GEMINI_API_KEY=""))
    with pytest.raises(AIServiceUnavailableError):
        await no_key.generate_innings_highlights(ctx)

    # Timeout fails safely.
    async def _slow(*args, **kwargs):
        await asyncio.sleep(1.0)

    slow_client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=_slow)))
    timed_out = GeminiInningsSummaryService(_make_settings(GEMINI_TIMEOUT_SECONDS=0.05), client=slow_client)  # type: ignore[arg-type]
    with pytest.raises(AIServiceUnavailableError, match="timed out"):
        await timed_out.generate_innings_highlights(ctx)

    # Provider error (e.g. 429 rate limit) fails safely without leaking details.
    async def _fail(*args, **kwargs):
        raise RuntimeError("secret-provider-429-detail")

    err_client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=_fail)))
    errored = GeminiInningsSummaryService(_make_settings(), client=err_client)  # type: ignore[arg-type]
    with pytest.raises(AIServiceUnavailableError) as exc_info:
        await errored.generate_innings_highlights(ctx)
    assert "secret-provider-429-detail" not in str(exc_info.value)


# ---------------------------------------------------------------------------
# Service & API integration tests (FakeDatabase + mocked provider)
# ---------------------------------------------------------------------------


async def test_innings_summary_empty_and_insufficient_data_skip_ai(app) -> None:
    provider = _StubSummaryProvider(lambda ctx: asyncio.sleep(0, result=_valid_highlights_for(ctx)))
    app.state.innings_summary_service._provider = provider

    async with _client(app) as client:
        # 0 deliveries -> empty
        r_empty = await client.get("/api/matches/demo/innings-summary")
        assert r_empty.status_code == 200
        body = r_empty.json()
        assert body["status"] == "empty"
        assert body["highlights"] == []
        assert body["deliveries_count"] == 0
        assert provider.calls == 0

        # 2 deliveries -> insufficient_data
        await app.state.match_service.record_ball("demo", SimulateBallRequest(event_type="dot"))
        await app.state.match_service.record_ball("demo", SimulateBallRequest(event_type="four"))

        r_ins = await client.get("/api/matches/demo/innings-summary")
        assert r_ins.status_code == 200
        body2 = r_ins.json()
        assert body2["status"] == "insufficient_data"
        assert body2["highlights"] == []
        assert body2["deliveries_count"] == 2
        assert body2["stats"]["runs"] == 4
        assert provider.calls == 0


async def test_innings_summary_ready_cached_invalidated_and_consistent_with_balls(app) -> None:
    provider = _StubSummaryProvider(lambda ctx: asyncio.sleep(0, result=_valid_highlights_for(ctx)))
    app.state.innings_summary_service._provider = provider

    ms: MatchService = app.state.match_service
    await ms.record_ball("demo", SimulateBallRequest(event_type="four"))
    await ms.record_ball("demo", SimulateBallRequest(event_type="six"))
    await ms.record_ball("demo", SimulateBallRequest(event_type="wide", runs_extra=1))
    await ms.record_ball("demo", SimulateBallRequest(event_type="wicket", wicket_kind="bowled"))

    async with _client(app) as client:
        r1 = await client.get("/api/matches/demo/innings-summary")
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["status"] == "ready"
        assert b1["innings_complete"] is False
        assert len(b1["highlights"]) == 3
        assert b1["cached"] is False
        assert b1["grounded_on_seq"] == 4
        assert b1["stats"]["runs"] == 11
        assert b1["stats"]["wickets"] == 1
        assert b1["stats"]["fours"] == 1
        assert b1["stats"]["sixes"] == 1
        assert b1["stats"]["extras"] == 1
        assert provider.calls == 1

        # Second request with unchanged seq -> served from cache without calling provider.
        r2 = await client.get("/api/matches/demo/innings-summary")
        assert r2.status_code == 200
        assert r2.json()["cached"] is True
        assert provider.calls == 1

        # New delivery arrives -> invalidates cache and recomputes grounded_on_seq=5.
        await ms.record_ball("demo", SimulateBallRequest(event_type="four"))
        r3 = await client.get("/api/matches/demo/innings-summary")
        assert r3.status_code == 200
        b3 = r3.json()
        assert b3["cached"] is False
        assert b3["grounded_on_seq"] == 5
        assert b3["stats"]["runs"] == 15
        assert b3["stats"]["fours"] == 2
        assert provider.calls == 2


async def test_innings_summary_concurrent_requests_call_provider_once(app) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    all_read = asyncio.Event()
    reads_completed = 0
    num_requests = 5

    async def slow_handler(ctx: dict[str, Any]) -> list[str]:
        started.set()
        await release.wait()
        return _valid_highlights_for(ctx)

    provider = _StubSummaryProvider(slow_handler)
    app.state.innings_summary_service._provider = provider

    ms: MatchService = app.state.match_service
    for et in ("four", "six", "dot"):
        await ms.record_ball("demo", SimulateBallRequest(event_type=et))

    # Deterministic barrier: ensure all 5 concurrent requests read the seq=3
    # snapshot before injecting seq=4 to verify non-blocking live scoring.
    ball_repo = app.state.ball_repo
    orig_get_balls = ball_repo.get_balls_for_innings

    async def synchronized_get_balls(match_id: str, cycle: int, innings: int):
        nonlocal reads_completed
        docs = await orig_get_balls(match_id, cycle, innings)
        reads_completed += 1
        if reads_completed >= num_requests:
            all_read.set()
        return docs

    ball_repo.get_balls_for_innings = synchronized_get_balls
    try:
        async with _client(app) as client:
            tasks = [
                asyncio.create_task(client.get("/api/matches/demo/innings-summary"))
                for _ in range(num_requests)
            ]
            await asyncio.wait_for(started.wait(), timeout=2.0)
            await asyncio.wait_for(all_read.wait(), timeout=2.0)

            # Verify live ball ingestion is NOT blocked while summary generation waits!
            r_live = await asyncio.wait_for(
                ms.record_ball("demo", SimulateBallRequest(event_type="dot")),
                timeout=1.0,
            )
            assert r_live.ball.seq == 4

            release.set()
            responses = await asyncio.gather(*tasks)

            assert all(r.status_code == 200 for r in responses)
            assert provider.calls == 1
            highlights_set = {tuple(r.json()["highlights"]) for r in responses}
            assert len(highlights_set) == 1
            assert all(r.json()["grounded_on_seq"] == 3 for r in responses)
            assert sum(1 for r in responses if r.json()["cached"] is True) == 4

            # Subsequent request sees seq=4 and cleanly invalidates & recomputes.
            r_after = await client.get("/api/matches/demo/innings-summary")
            assert r_after.status_code == 200
            assert r_after.json()["cached"] is False
            assert r_after.json()["grounded_on_seq"] == 4
            assert provider.calls == 2
    finally:
        ball_repo.get_balls_for_innings = orig_get_balls


async def test_innings_summary_isolates_innings_1_and_innings_2_after_rollover(app) -> None:
    provider = _StubSummaryProvider(lambda ctx: asyncio.sleep(0, result=_valid_highlights_for(ctx)))
    app.state.innings_summary_service._provider = provider

    ms: MatchService = app.state.match_service
    # Innings 1: 1 six + 10 wickets -> rolls over to cycle 2 innings 2!
    await ms.record_ball("demo", SimulateBallRequest(event_type="six"))
    for _ in range(10):
        await ms.record_ball("demo", SimulateBallRequest(event_type="wicket", wicket_kind="bowled"))

    # Innings 2: 3 fours (12 runs, 0 wickets).
    for _ in range(3):
        await ms.record_ball("demo", SimulateBallRequest(event_type="four"))

    async with _client(app) as client:
        r_inn1 = await client.get("/api/matches/demo/innings-summary?innings=1")
        r_inn2 = await client.get("/api/matches/demo/innings-summary?innings=2")

    assert r_inn1.status_code == 200
    assert r_inn2.status_code == 200
    b1, b2 = r_inn1.json(), r_inn2.json()

    assert b1["cycle"] == 1 and b1["innings"] == 1
    assert b1["innings_complete"] is True
    assert b1["stats"]["runs"] == 6 and b1["stats"]["wickets"] == 10
    assert b1["batting_team"]["code"] == "IND"

    assert b2["cycle"] == 2 and b2["innings"] == 2
    assert b2["innings_complete"] is False
    assert b2["stats"]["runs"] == 12 and b2["stats"]["wickets"] == 0
    assert b2["batting_team"]["code"] == "AUS"


async def test_innings_summary_api_validation_and_provider_error_503(app) -> None:
    ms: MatchService = app.state.match_service
    for et in ("dot", "four", "six"):
        await ms.record_ball("demo", SimulateBallRequest(event_type=et))

    async def failing_handler(ctx: dict[str, Any]) -> list[str]:
        raise AIServiceUnavailableError("internal-secret-error-string")

    app.state.innings_summary_service._provider = _StubSummaryProvider(failing_handler)

    async with _client(app) as client:
        assert (await client.get("/api/matches/unknown-match/innings-summary")).status_code == 404
        assert (await client.get("/api/matches/demo/innings-summary?innings=3")).status_code == 422
        assert (await client.get("/api/matches/demo/innings-summary?innings=0")).status_code == 422
        assert (await client.get("/api/matches/demo/innings-summary?cycle=0")).status_code == 422

        r_503 = await client.get("/api/matches/demo/innings-summary")
        assert r_503.status_code == 503
        body = r_503.json()
        assert body["code"] == "INNINGS_SUMMARY_UNAVAILABLE"
        assert "internal-secret-error-string" not in str(body)

    # Confirm failed generation was NOT cached.
    assert await app.state.db_manager.db.innings_summaries.find_one({"match_id": "demo"}) is None


@pytest.mark.atlas
async def test_atlas_innings_summary_unique_index_and_caching() -> None:
    settings = get_settings()
    if not settings.MONGODB_URI or "localhost" in settings.MONGODB_URI:
        pytest.skip("Real MongoDB Atlas URI not configured in backend/.env")

    mgr = DatabaseManager(uri=settings.MONGODB_URI, db_name=ISOLATED_G2_DB)
    db = await mgr.connect()
    if not await mgr.ping():
        await mgr.close()
        pytest.skip("MongoDB Atlas unreachable")

    collections = (
        "users",
        "matches",
        "balls",
        "predictions",
        "leaderboard",
        "chat_messages",
        "chat_rate_limits",
        "innings_summaries",
    )
    try:
        await ensure_indexes(db)
        for name in collections:
            await db[name].delete_many({})

        idxs = await db.innings_summaries.index_information()
        assert "uq_innings_summaries_match_cycle_innings" in idxs
        assert idxs["uq_innings_summaries_match_cycle_innings"].get("unique") is True

        match_repo = MatchRepository(db)
        ball_repo = BallRepository(db)
        summary_repo = InningsSummaryRepository(db)
        ms = MatchService(match_repo, ball_repo, client=db.client)
        provider = _StubSummaryProvider(lambda ctx: asyncio.sleep(0, result=_valid_highlights_for(ctx)))
        svc = InningsSummaryService(match_repo, ball_repo, summary_repo, provider)

        await ms.ensure_demo_match()
        for et in ("four", "six", "dot"):
            await ms.record_ball("demo", SimulateBallRequest(event_type=et))

        s1 = await svc.get_summary("demo")
        assert s1.status == "ready"
        assert s1.cached is False
        assert len(s1.highlights) == 3
        assert provider.calls == 1

        s2 = await svc.get_summary("demo")
        assert s2.cached is True
        assert s2.highlights == s1.highlights
        assert provider.calls == 1
    finally:
        for name in collections:
            await db[name].delete_many({})
        await mgr.close()
