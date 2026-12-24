"""Grounded AI Innings Summary service (G2).

Design guarantees:
- Retrieves actual persisted balls strictly scoped to ``(match_id, cycle, innings)``.
- Computes all team, batter, bowler, and over statistics deterministically in Python
  by reusing ``_aggregate_innings_stats`` from ``AskService``.
- Never manufactures highlights for empty or insufficient innings
  (requires at least ``MIN_DELIVERIES_FOR_SUMMARY`` deliveries).
- Re-validates every provider response with ``validate_innings_highlights`` so
  even custom or live providers cannot sneak in invented scores, players, or events.
- Caches validated summaries in ``innings_summaries`` and automatically invalidates
  whenever ``grounded_on_seq``, ``deliveries_count``, or ``innings_complete`` changes.
- Serializes concurrent requests per ``(match_id, cycle, innings)`` with an
  ``asyncio.Lock`` (double-checking the cache inside the lock) so concurrent callers
  trigger at most one Gemini call and never produce conflicting writes.
- Never acquires ``MatchService`` locks and never blocks live ball ingestion,
  WebSocket broadcasts, Redis Pub/Sub fan-out, or the simulator.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timezone
import logging
from typing import Any

from fastapi import status

from app.core.exceptions import AppError
from app.models.ai import (
    InningsSummaryBatterStat,
    InningsSummaryBowlerStat,
    InningsSummaryOverStat,
    InningsSummaryResponse,
    InningsSummaryStats,
    InningsSummaryTeam,
)
from app.repositories.ball_repository import BallRepository
from app.repositories.innings_summary_repository import InningsSummaryRepository
from app.repositories.match_repository import MatchRepository
from app.services.ai_service import (
    AIServiceUnavailableError,
    InningsSummaryProvider,
    validate_innings_highlights,
)
from app.services.ask_service import _aggregate_innings_stats
from app.services.cricket_rules import DEFAULT_MAX_OVERS

logger = logging.getLogger(__name__)

MIN_DELIVERIES_FOR_SUMMARY = 3
MAX_KEY_EVENTS_IN_CONTEXT = 12


def _extract_notable_events(balls: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[str]]:
    """Identify highest-scoring over, key persisted events, and exact player list."""
    overs: dict[int, dict[str, Any]] = defaultdict(
        lambda: {"over": 0, "runs": 0, "wickets": 0, "legal_balls": 0}
    )
    wickets_events: list[dict[str, Any]] = []
    six_events: list[dict[str, Any]] = []
    four_events: list[dict[str, Any]] = []
    players: set[str] = set()

    for ball in balls:
        over_num = int(ball.get("over", 1))
        rt = int(ball.get("runs_total", 0))
        rb = int(ball.get("runs_batter", 0))
        is_legal = bool(ball.get("is_legal", True))
        is_wicket = bool(ball.get("is_wicket", False))
        batter = str(ball.get("batter", "")).strip()
        bowler = str(ball.get("bowler", "")).strip()

        if batter:
            players.add(batter)
        if bowler:
            players.add(bowler)

        ov = overs[over_num]
        ov["over"] = over_num
        ov["runs"] += rt
        ov["wickets"] += 1 if is_wicket else 0
        ov["legal_balls"] += 1 if is_legal else 0

        event_record = {
            "seq": int(ball["seq"]),
            "over_ball": str(ball.get("over_ball_label", "")),
            "event_type": str(ball.get("event_type", "dot")),
            "runs_batter": rb,
            "runs_total": rt,
            "is_wicket": is_wicket,
            "wicket_kind": ball.get("wicket_kind"),
            "batter": batter,
            "bowler": bowler,
        }
        if is_wicket:
            wickets_events.append(event_record)
        elif rb == 6:
            six_events.append(event_record)
        elif rb == 4:
            four_events.append(event_record)

    highest_over: dict[str, Any] | None = None
    if overs:
        best_ov = max(overs.values(), key=lambda o: (o["runs"], -o["over"]))
        if best_ov["runs"] > 0:
            highest_over = best_ov

    # Prioritize wickets first, then sixes, then fours, capped cleanly by seq order.
    selected = (wickets_events + six_events + four_events)[:MAX_KEY_EVENTS_IN_CONTEXT]
    selected.sort(key=lambda e: e["seq"])
    return highest_over, selected, sorted(players)


def _select_best_bowler(bowlers: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Pick top wicket-taker (tie-broken by fewest runs conceded), or most economical."""
    if not bowlers:
        return None
    return max(
        bowlers,
        key=lambda b: (int(b["wickets"]), -int(b["runs_conceded"]), b["bowler"]),
    )


def _resolve_teams_for_cycle(
    match_doc: dict[str, Any],
    *,
    cycle: int,
    current_cycle: int,
    innings: int,
) -> tuple[dict[str, str], dict[str, str]]:
    """Resolve batting and bowling teams accurately for the requested cycle/innings."""
    if cycle == current_cycle - 1 and isinstance(match_doc.get("previous_innings"), dict):
        prev = match_doc["previous_innings"]
        if int(prev.get("cycle", -1)) == cycle and prev.get("batting_team") and prev.get("bowling_team"):
            return dict(prev["batting_team"]), dict(prev["bowling_team"])

    teams = match_doc["teams"]
    if (current_cycle - cycle) % 2 == 1:
        return dict(teams["bowling"]), dict(teams["batting"])
    return dict(teams["batting"]), dict(teams["bowling"])


def _build_stats_model(
    agg: dict[str, Any],
    *,
    deliveries_count: int,
    best_bowler: dict[str, Any] | None,
    highest_over: dict[str, Any] | None,
) -> InningsSummaryStats:
    top_batter_raw = agg.get("top_batter")
    top_batter = InningsSummaryBatterStat.model_validate(top_batter_raw) if top_batter_raw else None
    bowler_stat = InningsSummaryBowlerStat.model_validate(best_bowler) if best_bowler else None
    over_stat = InningsSummaryOverStat.model_validate(highest_over) if highest_over else None

    return InningsSummaryStats(
        runs=int(agg["runs"]),
        wickets=int(agg["wickets"]),
        overs_display=str(agg["overs_display"]),
        run_rate=float(agg["run_rate"]),
        fours=int(agg["fours"]),
        sixes=int(agg["sixes"]),
        extras=int(agg["extras"]),
        deliveries_count=deliveries_count,
        top_batter=top_batter,
        best_bowler=bowler_stat,
        highest_over=over_stat,
    )


class InningsSummaryService:
    """Computes, validates, caches, and serves 3 grounded AI innings highlights."""

    def __init__(
        self,
        match_repo: MatchRepository,
        ball_repo: BallRepository,
        summary_repo: InningsSummaryRepository,
        summary_provider: InningsSummaryProvider,
    ) -> None:
        self._match_repo = match_repo
        self._ball_repo = ball_repo
        self._summary_repo = summary_repo
        self._provider = summary_provider
        self._locks: dict[tuple[str, int, int], asyncio.Lock] = {}

    def _lock_for(self, match_id: str, cycle: int, innings: int) -> asyncio.Lock:
        key = (match_id, cycle, innings)
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def _resolve_target_cycle_and_innings(
        self,
        match_doc: dict[str, Any],
        *,
        innings: int | None,
        cycle: int | None,
    ) -> tuple[int, int]:
        current_cycle = int(match_doc.get("cycle", 1))
        current_innings = int(match_doc.get("innings", 1 if current_cycle % 2 == 1 else 2))

        if cycle is not None:
            resolved_cycle = int(cycle)
            resolved_innings = int(innings) if innings is not None else (1 if resolved_cycle % 2 == 1 else 2)
            return resolved_cycle, resolved_innings

        if innings is None:
            return current_cycle, current_innings

        req_innings = int(innings)
        if req_innings == current_innings:
            return current_cycle, current_innings

        # Other innings requested without an explicit cycle:
        # resolve to the most recent prior cycle (if one exists) or future cycle (empty).
        if req_innings == 1 and current_cycle > 1:
            return current_cycle - 1, 1
        return current_cycle + 1, req_innings

    @staticmethod
    def _is_innings_complete(
        match_doc: dict[str, Any],
        *,
        cycle: int,
        current_cycle: int,
        wickets: int,
        legal_balls: int,
    ) -> bool:
        if cycle < current_cycle:
            return True
        if cycle == current_cycle and match_doc.get("status") == "completed":
            return True
        max_overs = int(match_doc.get("max_overs", DEFAULT_MAX_OVERS))
        return wickets >= 10 or legal_balls >= max_overs * 6

    def _build_cached_response(
        self,
        doc: dict[str, Any],
        *,
        match_id: str,
        cycle: int,
        innings: int,
    ) -> InningsSummaryResponse:
        stats_raw = doc.get("stats")
        batting_raw = doc.get("batting_team")
        bowling_raw = doc.get("bowling_team")
        return InningsSummaryResponse(
            match_id=match_id,
            cycle=cycle,
            innings=innings,
            status="ready",
            innings_complete=bool(doc.get("innings_complete", False)),
            batting_team=InningsSummaryTeam.model_validate(batting_raw) if batting_raw else None,
            bowling_team=InningsSummaryTeam.model_validate(bowling_raw) if bowling_raw else None,
            highlights=list(doc.get("highlights", [])),
            stats=InningsSummaryStats.model_validate(stats_raw) if stats_raw else None,
            grounded_on_seq=int(doc.get("grounded_on_seq", 0)),
            deliveries_count=int(doc.get("deliveries_count", 0)),
            model=doc.get("model"),
            cached=True,
            message=None,
            generated_at=doc.get("generated_at"),
        )

    async def get_summary(
        self,
        match_id: str,
        *,
        innings: int | None = None,
        cycle: int | None = None,
    ) -> InningsSummaryResponse:
        """Return 3 grounded AI highlights for the requested match/innings (cached when fresh)."""
        match_doc = await self._match_repo.find_by_id(match_id)
        if match_doc is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Match '{match_id}' was not found.",
                code="MATCH_NOT_FOUND",
            )

        current_cycle = int(match_doc.get("cycle", 1))
        target_cycle, target_innings = self._resolve_target_cycle_and_innings(
            match_doc,
            innings=innings,
            cycle=cycle,
        )
        batting_team, bowling_team = _resolve_teams_for_cycle(
            match_doc,
            cycle=target_cycle,
            current_cycle=current_cycle,
            innings=target_innings,
        )

        balls = await self._ball_repo.get_balls_for_innings(
            match_id,
            cycle=target_cycle,
            innings=target_innings,
        )

        if not balls:
            return InningsSummaryResponse(
                match_id=match_id,
                cycle=target_cycle,
                innings=target_innings,
                status="empty",
                innings_complete=False,
                batting_team=InningsSummaryTeam.model_validate(batting_team),
                bowling_team=InningsSummaryTeam.model_validate(bowling_team),
                highlights=[],
                stats=None,
                grounded_on_seq=0,
                deliveries_count=0,
                model=None,
                cached=False,
                message="No deliveries recorded for this innings yet.",
                generated_at=None,
            )

        agg = _aggregate_innings_stats(balls)
        highest_over, key_events, known_players = _extract_notable_events(balls)
        best_bowler = _select_best_bowler(agg["bowlers"])
        deliveries_count = len(balls)
        grounded_on_seq = int(balls[-1]["seq"])
        innings_complete = self._is_innings_complete(
            match_doc,
            cycle=target_cycle,
            current_cycle=current_cycle,
            wickets=int(agg["wickets"]),
            legal_balls=int(agg["legal_balls"]),
        )
        stats_model = _build_stats_model(
            agg,
            deliveries_count=deliveries_count,
            best_bowler=best_bowler,
            highest_over=highest_over,
        )

        if deliveries_count < MIN_DELIVERIES_FOR_SUMMARY:
            return InningsSummaryResponse(
                match_id=match_id,
                cycle=target_cycle,
                innings=target_innings,
                status="insufficient_data",
                innings_complete=innings_complete,
                batting_team=InningsSummaryTeam.model_validate(batting_team),
                bowling_team=InningsSummaryTeam.model_validate(bowling_team),
                highlights=[],
                stats=stats_model,
                grounded_on_seq=grounded_on_seq,
                deliveries_count=deliveries_count,
                model=None,
                cached=False,
                message=(
                    f"At least {MIN_DELIVERIES_FOR_SUMMARY} persisted deliveries are required "
                    "to generate 3 grounded innings highlights."
                ),
                generated_at=None,
            )

        # Serialize generation per (match_id, cycle, innings) to prevent duplicate Gemini calls.
        async with self._lock_for(match_id, target_cycle, target_innings):
            cached_doc = await self._summary_repo.find_summary(
                match_id,
                target_cycle,
                target_innings,
            )
            if (
                cached_doc is not None
                and int(cached_doc.get("grounded_on_seq", -1)) == grounded_on_seq
                and int(cached_doc.get("deliveries_count", -1)) == deliveries_count
                and bool(cached_doc.get("innings_complete", False)) == innings_complete
                and len(cached_doc.get("highlights") or []) == 3
            ):
                return self._build_cached_response(
                    cached_doc,
                    match_id=match_id,
                    cycle=target_cycle,
                    innings=target_innings,
                )

            verified_context: dict[str, Any] = {
                "match_id": match_id,
                "title": str(match_doc.get("title", "")),
                "format": str(match_doc.get("format", "T20")),
                "max_overs": int(match_doc.get("max_overs", DEFAULT_MAX_OVERS)),
                "cycle": target_cycle,
                "innings": target_innings,
                "innings_complete": innings_complete,
                "batting_team": batting_team,
                "bowling_team": bowling_team,
                "grounded_on_seq": grounded_on_seq,
                "stats": stats_model.model_dump(mode="json"),
                "extras_breakdown": agg["extras_breakdown"],
                "key_events": key_events,
                "known_players": known_players,
                "available_data_scope": (
                    "Only persisted deliveries, computed totals, batter/bowler stats, "
                    "highest-scoring over, and listed key events are available. "
                    "Partnership data (non_striker) is NOT stored and must NOT be claimed."
                ),
            }

            try:
                raw_highlights = await self._provider.generate_innings_highlights(verified_context)
                highlights = validate_innings_highlights(raw_highlights, verified_context)
            except AIServiceUnavailableError as exc:
                logger.warning(
                    "Innings summary unavailable for match='%s' cycle=%d innings=%d (%s)",
                    match_id,
                    target_cycle,
                    target_innings,
                    type(exc).__name__,
                )
                raise AppError(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Innings summary AI service is temporarily unavailable. Please try again shortly.",
                    code="INNINGS_SUMMARY_UNAVAILABLE",
                ) from exc

            now = datetime.now(timezone.utc)
            model_name = getattr(self._provider, "model_name", "gemini-3.5-flash-lite")
            doc_to_save: dict[str, Any] = {
                "match_id": match_id,
                "cycle": target_cycle,
                "innings": target_innings,
                "innings_complete": innings_complete,
                "batting_team": batting_team,
                "bowling_team": bowling_team,
                "highlights": highlights,
                "stats": stats_model.model_dump(mode="json"),
                "grounded_on_seq": grounded_on_seq,
                "deliveries_count": deliveries_count,
                "model": model_name,
                "generated_at": now,
            }
            saved = await self._summary_repo.upsert_summary(doc_to_save)

            return InningsSummaryResponse(
                match_id=match_id,
                cycle=target_cycle,
                innings=target_innings,
                status="ready",
                innings_complete=bool(saved.get("innings_complete", innings_complete)),
                batting_team=InningsSummaryTeam.model_validate(batting_team),
                bowling_team=InningsSummaryTeam.model_validate(bowling_team),
                highlights=list(saved.get("highlights", highlights)),
                stats=stats_model,
                grounded_on_seq=int(saved.get("grounded_on_seq", grounded_on_seq)),
                deliveries_count=int(saved.get("deliveries_count", deliveries_count)),
                model=saved.get("model", model_name),
                cached=False,
                message=None,
                generated_at=saved.get("generated_at", now),
            )
