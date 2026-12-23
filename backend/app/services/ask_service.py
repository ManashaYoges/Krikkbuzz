"""Grounded Ask the Match service with backend-computed exact cricket statistics."""

from __future__ import annotations

from collections import defaultdict
import logging
from typing import Any

from fastapi import status

from app.core.exceptions import AppError
from app.models.ai import AskCitation, AskRequest, AskResponse
from app.repositories.ball_repository import BallRepository
from app.repositories.match_repository import MatchRepository
from app.services.ai_service import AIServiceUnavailableError, AskProvider
from app.services.cricket_rules import compute_overs_display, compute_run_rate

logger = logging.getLogger(__name__)


def _aggregate_innings_stats(balls: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute exact batting, bowling, boundary, extras, and last-over stats in Python."""
    batter_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"runs": 0, "balls_faced": 0, "fours": 0, "sixes": 0, "dismissed": False}
    )
    bowler_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"runs_conceded": 0, "wickets": 0, "legal_balls": 0}
    )
    overs_map: dict[int, dict[str, Any]] = defaultdict(
        lambda: {"over": 0, "runs": 0, "wickets": 0, "legal_balls": 0, "events": []}
    )

    runs_total = 0
    runs_batter = 0
    extras_total = 0
    extras_breakdown = {"wides": 0, "no_balls": 0, "byes": 0, "leg_byes": 0}
    wickets = 0
    legal_balls = 0
    fours = 0
    sixes = 0

    for ball in balls:
        rt = int(ball.get("runs_total", 0))
        rb = int(ball.get("runs_batter", 0))
        re = int(ball.get("runs_extra", 0))
        et = str(ball.get("event_type", "dot"))
        extra_type = ball.get("extra_type")
        is_legal = bool(ball.get("is_legal", True))
        is_wicket = bool(ball.get("is_wicket", False))
        batter = str(ball.get("batter", ""))
        bowler = str(ball.get("bowler", ""))
        over_num = int(ball.get("over", 1))

        runs_total += rt
        runs_batter += rb
        extras_total += re
        if extra_type == "wide":
            extras_breakdown["wides"] += re
        elif extra_type == "no_ball":
            extras_breakdown["no_balls"] += re
        elif extra_type == "bye":
            extras_breakdown["byes"] += re
        elif extra_type == "leg_bye":
            extras_breakdown["leg_byes"] += re

        if is_wicket:
            wickets += 1
        if is_legal:
            legal_balls += 1
        if rb == 4:
            fours += 1
        elif rb == 6:
            sixes += 1

        if batter:
            bs = batter_stats[batter]
            bs["runs"] += rb
            if extra_type != "wide":
                bs["balls_faced"] += 1
            if rb == 4:
                bs["fours"] += 1
            elif rb == 6:
                bs["sixes"] += 1
            if is_wicket:
                bs["dismissed"] = True

        if bowler:
            bws = bowler_stats[bowler]
            # Byes & leg-byes are not charged against the bowler.
            if extra_type not in ("bye", "leg_bye"):
                bws["runs_conceded"] += rt
            if is_legal:
                bws["legal_balls"] += 1
            if is_wicket and ball.get("wicket_kind") != "run out":
                bws["wickets"] += 1

        ov = overs_map[over_num]
        ov["over"] = over_num
        ov["runs"] += rt
        ov["wickets"] += 1 if is_wicket else 0
        ov["legal_balls"] += 1 if is_legal else 0
        ov["events"].append(
            {
                "seq": int(ball["seq"]),
                "over_ball": str(ball.get("over_ball_label", "")),
                "event_type": et,
                "runs_total": rt,
                "is_wicket": is_wicket,
                "batter": batter,
                "bowler": bowler,
            }
        )

    top_batter: dict[str, Any] | None = None
    if batter_stats:
        name, stats = max(
            batter_stats.items(),
            key=lambda kv: (kv[1]["runs"], -kv[1]["balls_faced"], kv[0]),
        )
        top_batter = {"batter": name, **stats}

    last_over_summary: dict[str, Any] | None = None
    if overs_map:
        last_over_num = max(overs_map.keys())
        last_over_summary = overs_map[last_over_num]

    bowlers_list = [
        {
            "bowler": name,
            "runs_conceded": st["runs_conceded"],
            "wickets": st["wickets"],
            "overs_display": compute_overs_display(st["legal_balls"]),
        }
        for name, st in sorted(bowler_stats.items())
    ]

    batters_list = [
        {"batter": name, **st}
        for name, st in sorted(
            batter_stats.items(),
            key=lambda kv: (-kv[1]["runs"], kv[1]["balls_faced"], kv[0]),
        )
    ]

    return {
        "runs": runs_total,
        "runs_batter": runs_batter,
        "extras": extras_total,
        "extras_breakdown": extras_breakdown,
        "wickets": wickets,
        "legal_balls": legal_balls,
        "overs_display": compute_overs_display(legal_balls),
        "completed_overs": legal_balls // 6,
        "run_rate": compute_run_rate(runs_total, legal_balls),
        "fours": fours,
        "sixes": sixes,
        "top_batter": top_batter,
        "batters": batters_list,
        "bowlers": bowlers_list,
        "last_over": last_over_summary,
    }


def _build_previous_innings_context(
    match_doc: dict[str, Any],
    prev_cycle_balls: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Build exact previous-innings summary (only during innings 2)."""
    cycle = int(match_doc.get("cycle", 1))
    innings = int(match_doc.get("innings", 1 if cycle % 2 == 1 else 2))
    if innings != 2 or cycle <= 1:
        return None

    stored_prev = match_doc.get("previous_innings")
    if isinstance(stored_prev, dict):
        return {
            "cycle": int(stored_prev["cycle"]),
            "innings": int(stored_prev["innings"]),
            "batting_team": stored_prev.get("batting_team"),
            "bowling_team": stored_prev.get("bowling_team"),
            "runs": int(stored_prev["runs"]),
            "runs_batter": int(stored_prev.get("runs_batter", 0)),
            "extras": int(stored_prev.get("extras", 0)),
            "wickets": int(stored_prev["wickets"]),
            "legal_balls": int(stored_prev["legal_balls"]),
            "overs_display": str(stored_prev["overs_display"]),
            "run_rate": float(stored_prev["run_rate"]),
            "fours": int(stored_prev.get("fours", 0)),
            "sixes": int(stored_prev.get("sixes", 0)),
            "target_runs": stored_prev.get("target_runs"),
            "reason": stored_prev.get("reason"),
            "ended_at_seq": stored_prev.get("ended_at_seq"),
        }

    # Legacy fallback (e.g. matches rolled over before previous_innings was added)
    if not prev_cycle_balls:
        return None
    agg = _aggregate_innings_stats(prev_cycle_balls)
    teams = match_doc["teams"]
    return {
        "cycle": cycle - 1,
        "innings": 1,
        "batting_team": dict(teams["bowling"]),
        "bowling_team": dict(teams["batting"]),
        "runs": agg["runs"],
        "runs_batter": agg["runs_batter"],
        "extras": agg["extras"],
        "wickets": agg["wickets"],
        "legal_balls": agg["legal_balls"],
        "overs_display": agg["overs_display"],
        "run_rate": agg["run_rate"],
        "fours": agg["fours"],
        "sixes": agg["sixes"],
        "target_runs": agg["runs"] + 1,
        "ended_at_seq": int(prev_cycle_balls[-1]["seq"]),
    }


class AskService:
    """Answers natural-language match questions strictly grounded in MongoDB state."""

    def __init__(
        self,
        match_repo: MatchRepository,
        ball_repo: BallRepository,
        ask_provider: AskProvider,
    ) -> None:
        self._match_repo = match_repo
        self._ball_repo = ball_repo
        self._provider = ask_provider

    async def build_match_context(
        self,
        match_id: str,
    ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        """Build verified structured context for ``match_id`` and a seq citation index.

        Returns ``(context_dict, citations_by_seq)``.
        """
        match_doc = await self._match_repo.find_by_id(match_id)
        if match_doc is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Match '{match_id}' was not found.",
                code="MATCH_NOT_FOUND",
            )

        cycle = int(match_doc.get("cycle", 1))
        innings = int(match_doc.get("innings", 1 if cycle % 2 == 1 else 2))
        teams = match_doc["teams"]
        scoreboard = match_doc.get("scoreboard") or {}

        cycle_balls = await self._ball_repo.get_balls_for_cycle(match_id, cycle)
        current_agg = _aggregate_innings_stats(cycle_balls)

        prev_cycle_balls: list[dict[str, Any]] = []
        if innings == 2 and cycle > 1 and not isinstance(match_doc.get("previous_innings"), dict):
            prev_cycle_balls = await self._ball_repo.get_balls_for_cycle(match_id, cycle - 1)
        prev_context = _build_previous_innings_context(match_doc, prev_cycle_balls)

        recent_balls = [
            {
                "seq": int(b["seq"]),
                "over_ball": str(b.get("over_ball_label", "")),
                "event_type": str(b["event_type"]),
                "runs_batter": int(b.get("runs_batter", 0)),
                "runs_extra": int(b.get("runs_extra", 0)),
                "runs_total": int(b.get("runs_total", 0)),
                "extra_type": b.get("extra_type"),
                "is_wicket": bool(b.get("is_wicket", False)),
                "wicket_kind": b.get("wicket_kind"),
                "batter": str(b["batter"]),
                "bowler": str(b["bowler"]),
            }
            for b in cycle_balls[-18:]
        ]

        citations_by_seq: dict[str, dict[str, Any]] = {}
        for b in cycle_balls:
            seq_str = str(int(b["seq"]))
            citations_by_seq[seq_str] = {
                "seq": int(b["seq"]),
                "over_ball": str(b.get("over_ball_label", "")),
                "event_type": b["event_type"],
            }
        for b in prev_cycle_balls:
            seq_str = str(int(b["seq"]))
            citations_by_seq[seq_str] = {
                "seq": int(b["seq"]),
                "over_ball": str(b.get("over_ball_label", "")),
                "event_type": b["event_type"],
            }
        if prev_context and prev_context.get("ended_at_seq") is not None:
            end_seq = int(prev_context["ended_at_seq"])
            if str(end_seq) not in citations_by_seq:
                citations_by_seq[str(end_seq)] = {
                    "seq": end_seq,
                    "over_ball": str(prev_context.get("overs_display", "")),
                    "event_type": "dot",
                }

        context: dict[str, Any] = {
            "match_id": match_id,
            "title": str(match_doc.get("title", "")),
            "format": str(match_doc.get("format", "T20")),
            "status": str(match_doc.get("status", "live")),
            "max_overs": int(match_doc.get("max_overs", 20)),
            "cycle": cycle,
            "innings": innings,
            "grounded_on_seq": int(match_doc.get("last_seq", 0)),
            "current_innings": {
                "batting_team": dict(teams["batting"]),
                "bowling_team": dict(teams["bowling"]),
                "striker": str(scoreboard.get("striker", "")),
                "non_striker": str(scoreboard.get("non_striker", "")),
                "current_bowler": str(scoreboard.get("bowler", "")),
                "current_over": int(scoreboard.get("current_over", 1)),
                **current_agg,
            },
            "previous_innings": prev_context,
            "recent_deliveries": recent_balls,
            "available_data_scope": (
                "Only stored scoreboard totals, current innings deliveries, batter/bowler stats "
                "for the current cycle, last over, and previous innings summary (if in innings 2) "
                "are available. Weather, player thoughts, personal opinions, future predictions, "
                "and external history are NOT stored."
            ),
        }
        return context, citations_by_seq

    async def ask(self, match_id: str, payload: AskRequest) -> AskResponse:
        """Answer ``payload.question`` using strictly verified MongoDB match facts."""
        context, citations_by_seq = await self.build_match_context(match_id)

        try:
            model_output = await self._provider.answer_question(payload.question, context)
        except AIServiceUnavailableError as exc:
            raise AppError(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Ask the Match AI service is temporarily unavailable. Please try again shortly.",
                code="ASK_SERVICE_UNAVAILABLE",
            ) from exc

        verified_citations: list[AskCitation] = []
        if model_output.supported:
            seen: set[int] = set()
            for seq_val in model_output.cited_seqs:
                if seq_val in seen:
                    continue
                meta = citations_by_seq.get(str(seq_val))
                if meta is not None:
                    seen.add(seq_val)
                    verified_citations.append(AskCitation(**meta))

        return AskResponse(
            match_id=match_id,
            question=payload.question,
            answer=model_output.answer,
            supported=model_output.supported,
            citations=verified_citations,
            grounded_on_seq=int(context["grounded_on_seq"]),
            cycle=int(context["cycle"]),
            innings=int(context["innings"]),
            model=getattr(self._provider, "model_name", "gemini-3.5-flash-lite"),
            fallback=False,
        )
