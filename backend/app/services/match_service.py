"""Core match engine: initialization, atomic ball ingestion, scoring, and replay queries."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import random
from typing import Any

from fastapi import status

from app.core.exceptions import AppError
from app.models.match import (
    BallPublic,
    BallSource,
    BallsListResponse,
    CompletedInningsSummary,
    ExtrasBreakdown,
    MatchListResponse,
    MatchPublic,
    MatchTeams,
    Scoreboard,
    ScoreboardSnapshot,
    SimulateBallRequest,
    SimulateBallResponse,
)
from app.repositories.ball_repository import BallRepository
from app.repositories.match_repository import MatchRepository
from app.services.cricket_rules import (
    DEFAULT_MAX_OVERS,
    NormalizedDelivery,
    apply_delivery_to_scoreboard,
    build_initial_scoreboard,
    build_scoreboard_snapshot,
    normalize_delivery_request,
)
from app.ws.manager import ConnectionManager

logger = logging.getLogger(__name__)


def _to_iso_utc(value: Any) -> str:
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value)


def _match_doc_to_public(doc: dict[str, Any]) -> MatchPublic:
    sb_raw = dict(doc.get("scoreboard") or {})
    runs = int(sb_raw.get("runs", 0))
    extras = int(sb_raw.get("extras", 0))
    sb_raw.setdefault("runs_batter", max(0, runs - extras))
    sb_raw.setdefault("extras_breakdown", ExtrasBreakdown().model_dump())
    sb_raw.setdefault("delivery_attempt_in_over", 0)
    sb_raw.setdefault("next_batter_index", 2)
    sb_raw.setdefault("bowler_index", 0)

    cycle = int(doc.get("cycle", 1))
    innings = int(doc.get("innings", 1 if cycle % 2 == 1 else 2))
    prev_raw = doc.get("previous_innings")
    prev_summary = (
        CompletedInningsSummary.model_validate(prev_raw)
        if isinstance(prev_raw, dict)
        else None
    )

    return MatchPublic(
        id=str(doc["_id"]),
        title=str(doc["title"]),
        format=str(doc.get("format", "T20")),
        status=doc.get("status", "live"),
        venue=str(doc.get("venue", "")),
        max_overs=int(doc.get("max_overs", DEFAULT_MAX_OVERS)),
        teams=MatchTeams.model_validate(doc["teams"]),
        cycle=cycle,
        innings=innings,
        last_seq=int(doc.get("last_seq", 0)),
        scoreboard=Scoreboard.model_validate(sb_raw),
        previous_innings=prev_summary,
        is_demo=bool(doc.get("is_demo", False)),
        updated_at=doc["updated_at"],
    )


def _ball_doc_to_public(doc: dict[str, Any]) -> BallPublic:
    snap_raw = dict(doc.get("scoreboard_snapshot") or {})
    snap_runs = int(snap_raw.get("runs", 0))
    snap_extras = int(snap_raw.get("extras", 0))
    snap_raw.setdefault("runs_batter", max(0, snap_runs - snap_extras))
    snap_raw.setdefault("extras", snap_extras)
    snap_raw.setdefault("current_over", int(doc.get("over", 1)))

    cycle = int(doc.get("cycle", 1))
    innings = int(doc.get("innings", 1 if cycle % 2 == 1 else 2))

    return BallPublic(
        seq=int(doc["seq"]),
        match_id=str(doc["match_id"]),
        cycle=cycle,
        innings=innings,
        over=int(doc["over"]),
        ball_in_over=int(doc["ball_in_over"]),
        delivery_attempt=int(doc.get("delivery_attempt", doc["ball_in_over"])),
        over_ball_label=str(doc["over_ball_label"]),
        is_legal=bool(doc["is_legal"]),
        event_type=doc["event_type"],
        runs_batter=int(doc.get("runs_batter", 0)),
        runs_extra=int(doc.get("runs_extra", 0)),
        runs_total=int(doc["runs_total"]),
        extra_type=doc.get("extra_type"),
        is_wicket=bool(doc.get("is_wicket", False)),
        wicket_kind=doc.get("wicket_kind"),
        batter=str(doc["batter"]),
        bowler=str(doc["bowler"]),
        description=str(doc.get("description", "")),
        scoreboard_snapshot=ScoreboardSnapshot.model_validate(snap_raw),
        commentary=doc.get("commentary"),
        commentary_status=doc.get("commentary_status", "pending"),
        commentary_source=doc.get("commentary_source"),
        source=doc.get("source", "simulator"),
        created_at=doc["created_at"],
    )


def ball_public_to_ws_dict(ball: BallPublic) -> dict[str, Any]:
    """Serialize a ``BallPublic`` to a JSON-safe dictionary for WebSocket frames."""
    return ball.model_dump(mode="json")


class MatchService:
    """Coordinates match initialization, serialized atomic ingestion, and broadcasts.

    Atomicity & consistency strategy (matching ``DATABASE_SCHEMA.md`` §3):
    1. Per-match ``asyncio.Lock`` serializes ball ingestion in the single-process
       backend so sequence allocation, scoreboard math, and ball inserts stay aligned.
    2. ``matches.last_seq`` is incremented atomically via ``find_one_and_update`` (``$inc``).
    3. ``balls`` enforces uniqueness with the compound unique index ``(match_id, seq)``.
    4. ``matches.scoreboard`` / ``cycle`` / ``innings`` are updated after the ball insert
       succeeds, and ``reconcile_match_state`` recovers from any interrupted startup state.
    """

    def __init__(
        self,
        match_repo: MatchRepository,
        ball_repo: BallRepository,
        ws_manager: ConnectionManager | None = None,
    ) -> None:
        self._match_repo = match_repo
        self._ball_repo = ball_repo
        self._ws_manager = ws_manager
        self._match_locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, match_id: str) -> asyncio.Lock:
        lock = self._match_locks.get(match_id)
        if lock is None:
            lock = asyncio.Lock()
            self._match_locks[match_id] = lock
        return lock

    async def ensure_demo_match(self) -> MatchPublic:
        """Ensure the ``demo`` match exists and reconcile state if needed."""
        doc = await self._match_repo.ensure_demo_match()
        reconciled = await self.reconcile_match_state(str(doc["_id"]))
        return _match_doc_to_public(reconciled if reconciled is not None else doc)

    @staticmethod
    def _build_completed_innings_summary(
        *,
        cycle: int,
        innings: int,
        teams: dict[str, Any],
        scoreboard: dict[str, Any],
        reason: str,
        ended_at_seq: int,
    ) -> dict[str, Any]:
        runs = int(scoreboard["runs"])
        extras = int(scoreboard.get("extras", 0))
        return CompletedInningsSummary(
            cycle=cycle,
            innings=innings,
            batting_team=teams["batting"],
            bowling_team=teams["bowling"],
            runs=runs,
            runs_batter=int(scoreboard.get("runs_batter", max(0, runs - extras))),
            wickets=int(scoreboard["wickets"]),
            legal_balls=int(scoreboard["legal_balls"]),
            overs_display=str(scoreboard["overs_display"]),
            run_rate=float(scoreboard["run_rate"]),
            extras=extras,
            fours=int(scoreboard.get("fours", 0)),
            sixes=int(scoreboard.get("sixes", 0)),
            reason="all_out" if reason == "all_out" else "overs_completed",
            ended_at_seq=ended_at_seq,
            target_runs=(runs + 1) if innings == 1 else None,
        ).model_dump(mode="json")

    async def reconcile_match_state(self, match_id: str) -> dict[str, Any] | None:
        """Recover match ``last_seq`` / ``scoreboard`` if a prior write halted mid-way."""
        async with self._lock_for(match_id):
            match_doc = await self._match_repo.find_by_id(match_id)
            if match_doc is None:
                return None

            latest_ball = await self._ball_repo.get_latest_ball(match_id)
            if latest_ball is None:
                return match_doc

            latest_seq = int(latest_ball["seq"])
            match_seq = int(match_doc.get("last_seq", 0))
            ball_cycle = int(latest_ball.get("cycle", match_doc.get("cycle", 1)))
            match_cycle = int(match_doc.get("cycle", 1))
            sb_doc = match_doc.get("scoreboard") or {}
            snap_doc = latest_ball.get("scoreboard_snapshot") or {}

            # Detect stale scoreboard even when last_seq already incremented before a crash
            # between insert_ball and update_state.
            scoreboard_drifted = (
                match_cycle == ball_cycle
                and (
                    int(sb_doc.get("runs", 0)) != int(snap_doc.get("runs", 0))
                    or int(sb_doc.get("wickets", 0)) != int(snap_doc.get("wickets", 0))
                    or int(sb_doc.get("legal_balls", 0)) != int(snap_doc.get("legal_balls", 0))
                    or int(sb_doc.get("extras", 0)) != int(snap_doc.get("extras", 0))
                )
            )
            if latest_seq <= match_seq and not scoreboard_drifted:
                return match_doc

            logger.warning(
                "Reconciling match '%s' state from latest ball seq=%d (was last_seq=%d, drifted=%s)",
                match_id,
                latest_seq,
                match_seq,
                scoreboard_drifted,
            )
            teams = match_doc["teams"]
            max_overs = int(match_doc.get("max_overs", DEFAULT_MAX_OVERS))
            cycle = ball_cycle
            innings = int(latest_ball.get("innings", match_doc.get("innings", 1 if cycle % 2 == 1 else 2)))

            # Match document teams reflect the currently active cycle; if the crash happened
            # after rolling into a new cycle ball, infer swapped teams when cycle changed.
            if (cycle - match_cycle) % 2 == 1:
                teams = {
                    "batting": dict(teams["bowling"]),
                    "bowling": dict(teams["batting"]),
                }

            cycle_balls = await self._ball_repo.get_balls_for_cycle(match_id, cycle)
            rebuilt_sb = build_initial_scoreboard(
                str(teams["batting"]["code"]),
                str(teams["bowling"]["code"]),
            )
            last_result = None
            if cycle_balls:
                for b in cycle_balls:
                    delivery = NormalizedDelivery(
                        event_type=b["event_type"],
                        is_legal=bool(b["is_legal"]),
                        runs_batter=int(b.get("runs_batter", 0)),
                        runs_extra=int(b.get("runs_extra", 0)),
                        runs_total=int(b.get("runs_total", 0)),
                        extra_type=b.get("extra_type"),
                        is_wicket=bool(b.get("is_wicket", False)),
                        wicket_kind=b.get("wicket_kind"),
                        batter=str(b.get("batter", rebuilt_sb["striker"])),
                        bowler=str(b.get("bowler", rebuilt_sb["bowler"])),
                        description=str(b.get("description", "")),
                    )
                    last_result = apply_delivery_to_scoreboard(
                        scoreboard=rebuilt_sb,
                        delivery=delivery,
                        batting_code=str(teams["batting"]["code"]),
                        bowling_code=str(teams["bowling"]["code"]),
                        max_overs=max_overs,
                    )
                    rebuilt_sb = last_result.next_scoreboard
            else:
                snap = latest_ball.get("scoreboard_snapshot") or {}
                legal_balls = int(snap.get("legal_balls", 0))
                rebuilt_sb["runs"] = int(snap.get("runs", 0))
                rebuilt_sb["runs_batter"] = int(snap.get("runs_batter", rebuilt_sb["runs"] - int(snap.get("extras", 0))))
                rebuilt_sb["extras"] = int(snap.get("extras", 0))
                rebuilt_sb["wickets"] = int(snap.get("wickets", 0))
                rebuilt_sb["legal_balls"] = legal_balls
                rebuilt_sb["overs_display"] = str(snap.get("overs_display", "0.0"))
                rebuilt_sb["run_rate"] = float(snap.get("run_rate", 0.0))
                rebuilt_sb["current_over"] = (legal_balls // 6) + 1
                rebuilt_sb["next_ball_in_over"] = (legal_balls % 6) + 1
                rebuilt_sb["last_ball_summary"] = f"Resumed at seq {latest_seq}"

            next_status = str(match_doc.get("status", "live"))
            prev_innings: Any = match_doc.get("previous_innings")
            if last_result is not None and last_result.innings_completed:
                if match_doc.get("is_demo", False):
                    completed_summary = self._build_completed_innings_summary(
                        cycle=cycle,
                        innings=innings,
                        teams=teams,
                        scoreboard=rebuilt_sb,
                        reason=last_result.completion_reason or "overs_completed",
                        ended_at_seq=latest_seq,
                    )
                    prev_innings = completed_summary if innings == 1 else None
                    cycle += 1
                    innings = 2 if innings == 1 else 1
                    teams = {
                        "batting": dict(teams["bowling"]),
                        "bowling": dict(teams["batting"]),
                    }
                    rebuilt_sb = build_initial_scoreboard(
                        str(teams["batting"]["code"]),
                        str(teams["bowling"]["code"]),
                    )
                else:
                    next_status = "completed"

            updated = await self._match_repo.update_state(
                match_id,
                scoreboard=rebuilt_sb,
                cycle=cycle,
                innings=innings,
                status=next_status,
                teams=teams,
                updated_at=datetime.now(timezone.utc),
                last_seq=latest_seq,
                previous_innings=prev_innings,
            )
            return updated

    async def list_matches(self) -> MatchListResponse:
        docs = await self._match_repo.list_matches()
        return MatchListResponse(matches=[_match_doc_to_public(doc) for doc in docs])

    async def get_match(self, match_id: str) -> MatchPublic:
        doc = await self._match_repo.find_by_id(match_id)
        if doc is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Match '{match_id}' was not found.",
                code="MATCH_NOT_FOUND",
            )
        return _match_doc_to_public(doc)

    async def get_match_doc(self, match_id: str) -> dict[str, Any] | None:
        return await self._match_repo.find_by_id(match_id)

    async def get_balls_since(
        self,
        match_id: str,
        *,
        since: int = 0,
        limit: int = 200,
    ) -> BallsListResponse:
        match_doc = await self._match_repo.find_by_id(match_id)
        if match_doc is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Match '{match_id}' was not found.",
                code="MATCH_NOT_FOUND",
            )

        safe_since = max(0, since)
        safe_limit = max(1, min(limit, 500))
        latest_seq = int(match_doc.get("last_seq", 0))

        # Fetch one extra row to determine has_more accurately without an extra count query.
        raw_balls = await self._ball_repo.get_balls_since(
            match_id,
            safe_since,
            limit=min(500, safe_limit + 1),
        )
        has_more = len(raw_balls) > safe_limit
        if has_more:
            raw_balls = raw_balls[:safe_limit]
        elif safe_limit == 500 and raw_balls and int(raw_balls[-1]["seq"]) < latest_seq:
            has_more = True

        sb_snapshot = ScoreboardSnapshot.model_validate(
            build_scoreboard_snapshot(match_doc["scoreboard"])
        )
        return BallsListResponse(
            match_id=match_id,
            since=safe_since,
            latest_seq=latest_seq,
            has_more=has_more,
            scoreboard=sb_snapshot,
            balls=[_ball_doc_to_public(doc) for doc in raw_balls],
        )

    async def get_replay_balls(
        self,
        match_id: str,
        *,
        since: int = 0,
        max_batch: int = 500,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]], bool, int | None]:
        """Load match snapshot and balls for WebSocket catch-up replay.

        Returns ``(match_doc, serialized_balls, resync_required, oldest_replayed_seq)``.
        """
        match_doc = await self._match_repo.find_by_id(match_id)
        if match_doc is None:
            return None, [], False, None

        safe_since = max(0, since)
        latest_seq = int(match_doc.get("last_seq", 0))
        gap = max(0, latest_seq - safe_since)

        if gap > max_batch:
            raw_balls = await self._ball_repo.get_latest_balls(match_id, limit=max_batch)
            resync_required = True
        else:
            raw_balls = await self._ball_repo.get_balls_since(match_id, safe_since, limit=max_batch)
            resync_required = False

        serialized = [ball_public_to_ws_dict(_ball_doc_to_public(doc)) for doc in raw_balls]
        oldest_seq = serialized[0]["seq"] if serialized else None
        return match_doc, serialized, resync_required, oldest_seq

    async def record_ball(
        self,
        match_id: str,
        request: SimulateBallRequest | None = None,
        *,
        source: BallSource = "simulator",
        rng: random.Random | None = None,
    ) -> SimulateBallResponse:
        """Validate, atomically persist, update scoreboard, and broadcast one delivery."""
        async with self._lock_for(match_id):
            match_doc = await self._match_repo.find_by_id(match_id)
            if match_doc is None:
                raise AppError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Match '{match_id}' was not found.",
                    code="MATCH_NOT_FOUND",
                )

            if match_doc.get("status") == "completed" and not match_doc.get("is_demo", False):
                raise AppError(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Match is already completed.",
                    code="MATCH_COMPLETED",
                )

            now = datetime.now(timezone.utc)
            teams = match_doc["teams"]
            batting_code = str(teams["batting"]["code"])
            bowling_code = str(teams["bowling"]["code"])
            max_overs = int(match_doc.get("max_overs", DEFAULT_MAX_OVERS))
            current_cycle = int(match_doc.get("cycle", 1))
            current_innings = int(match_doc.get("innings", 1 if current_cycle % 2 == 1 else 2))

            delivery = normalize_delivery_request(request, match_doc["scoreboard"], rng=rng)
            # Compute scoring before allocating seq so pure logic errors never burn a sequence number.
            app_result = apply_delivery_to_scoreboard(
                scoreboard=match_doc["scoreboard"],
                delivery=delivery,
                batting_code=batting_code,
                bowling_code=bowling_code,
                max_overs=max_overs,
            )

            updated_seq_doc = await self._match_repo.allocate_next_seq(match_id, now)
            if updated_seq_doc is None:
                raise AppError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Match '{match_id}' was not found.",
                    code="MATCH_NOT_FOUND",
                )
            seq = int(updated_seq_doc["last_seq"])

            ball_doc: dict[str, Any] = {
                "match_id": match_id,
                "seq": seq,
                "cycle": current_cycle,
                "innings": current_innings,
                **app_result.ball_fields,
                "commentary": None,
                "commentary_status": "pending",
                "commentary_source": None,
                "commentary_generated_at": None,
                "source": source,
                "created_at": now,
            }
            persisted_ball = await self._ball_repo.insert_ball(ball_doc)

            cycle_reset_data: dict[str, Any] | None = None
            next_cycle = current_cycle
            next_innings = current_innings
            next_teams = teams
            next_status = "live"
            next_scoreboard = app_result.next_scoreboard
            next_previous_innings: Any = match_doc.get("previous_innings")

            if app_result.innings_completed:
                if match_doc.get("is_demo", False):
                    completed_summary = self._build_completed_innings_summary(
                        cycle=current_cycle,
                        innings=current_innings,
                        teams=teams,
                        scoreboard=app_result.next_scoreboard,
                        reason=app_result.completion_reason or "overs_completed",
                        ended_at_seq=seq,
                    )
                    # Preserve the 1st innings summary throughout the 2nd innings;
                    # clear it when a brand-new 1st innings (new match) begins.
                    next_previous_innings = completed_summary if current_innings == 1 else None
                    next_cycle = current_cycle + 1
                    next_innings = 2 if current_innings == 1 else 1
                    next_teams = {
                        "batting": dict(teams["bowling"]),
                        "bowling": dict(teams["batting"]),
                    }
                    next_scoreboard = build_initial_scoreboard(
                        str(next_teams["batting"]["code"]),
                        str(next_teams["bowling"]["code"]),
                    )
                    cycle_reset_data = {
                        "previous_cycle": current_cycle,
                        "previous_innings": current_innings,
                        "previous_innings_summary": completed_summary,
                        "reason": app_result.completion_reason,
                        "new_cycle": next_cycle,
                        "new_innings": next_innings,
                        "teams": next_teams,
                        "scoreboard": build_scoreboard_snapshot(next_scoreboard),
                    }
                    logger.info(
                        "Demo match '%s' rolled over: cycle %d -> %d (innings %d -> %d, reason=%s, seq=%d)",
                        match_id,
                        current_cycle,
                        next_cycle,
                        current_innings,
                        next_innings,
                        app_result.completion_reason,
                        seq,
                    )
                else:
                    next_status = "completed"

            await self._match_repo.update_state(
                match_id,
                scoreboard=next_scoreboard,
                cycle=next_cycle,
                innings=next_innings,
                status=next_status,
                teams=next_teams,
                updated_at=now,
                previous_innings=next_previous_innings,
            )

            ball_public = _ball_doc_to_public(persisted_ball)

            # Broadcast strictly AFTER persistence and while holding the match lock
            # (enqueue/buffer is non-blocking in-memory) so live clients receive seqs in order.
            if self._ws_manager is not None:
                try:
                    await self._ws_manager.broadcast_ball(
                        match_id,
                        ball_public_to_ws_dict(ball_public),
                        cycle_reset_data=cycle_reset_data,
                    )
                except Exception as exc:
                    logger.warning(
                        "WebSocket broadcast failed for match '%s' seq=%d: %s",
                        match_id,
                        seq,
                        type(exc).__name__,
                    )

        return SimulateBallResponse(
            match_id=match_id,
            ball=ball_public,
            cycle_reset=cycle_reset_data is not None,
        )
