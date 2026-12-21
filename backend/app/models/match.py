"""Pydantic schemas for matches, scoreboards, deliveries, and WebSocket envelopes."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MatchStatus = Literal["scheduled", "live", "completed"]
BallEventType = Literal[
    "dot",
    "run",
    "four",
    "six",
    "wicket",
    "wide",
    "no_ball",
    "bye",
    "leg_bye",
]
ExtraType = Literal["wide", "no_ball", "bye", "leg_bye"]
CommentaryStatus = Literal["pending", "generated", "failed", "ready", "fallback"]
BallSource = Literal["simulator", "admin_manual"]
WSEventType = Literal[
    "sync_start",
    "ball",
    "replay_complete",
    "commentary_update",
    "chat_message",
    "prediction_settled",
    "leaderboard_update",
    "match_cycle_reset",
    "ping",
    "error",
]


class TeamInfo(BaseModel):
    """Basic team metadata."""

    code: str
    name: str


class MatchTeams(BaseModel):
    """Batting and bowling side metadata."""

    batting: TeamInfo
    bowling: TeamInfo


class ExtrasBreakdown(BaseModel):
    """Categorized extras totals for the current innings/cycle."""

    wides: int = 0
    no_balls: int = 0
    byes: int = 0
    leg_byes: int = 0


class Scoreboard(BaseModel):
    """Materialized scoreboard state for a match cycle."""

    runs: int = 0
    runs_batter: int = 0
    wickets: int = 0
    legal_balls: int = 0
    overs_display: str = "0.0"
    run_rate: float = 0.0
    extras: int = 0
    extras_breakdown: ExtrasBreakdown = Field(default_factory=ExtrasBreakdown)
    current_over: int = 1
    next_ball_in_over: int = 1
    delivery_attempt_in_over: int = 0
    fours: int = 0
    sixes: int = 0
    striker: str = ""
    non_striker: str = ""
    bowler: str = ""
    next_batter_index: int = 2
    bowler_index: int = 0
    last_ball_summary: str = "Match about to begin"


class ScoreboardSnapshot(BaseModel):
    """Compact cumulative scoreboard snapshot embedded inside each ball record."""

    runs: int
    runs_batter: int
    wickets: int
    legal_balls: int
    overs_display: str
    run_rate: float
    extras: int
    current_over: int


class CompletedInningsSummary(BaseModel):
    """Preserved summary of a completed innings (e.g., 1st innings during 2nd innings)."""

    cycle: int
    innings: int
    batting_team: TeamInfo
    bowling_team: TeamInfo
    runs: int
    runs_batter: int
    wickets: int
    legal_balls: int
    overs_display: str
    run_rate: float
    extras: int
    fours: int
    sixes: int
    reason: Literal["all_out", "overs_completed"]
    ended_at_seq: int
    target_runs: int | None = None


class MatchPublic(BaseModel):
    """Public match representation returned by GET /api/matches."""

    id: str
    title: str
    format: str
    status: MatchStatus
    venue: str
    max_overs: int
    teams: MatchTeams
    cycle: int
    innings: int
    last_seq: int
    scoreboard: Scoreboard
    previous_innings: CompletedInningsSummary | None = None
    is_demo: bool
    updated_at: datetime


class MatchListResponse(BaseModel):
    """Response schema for GET /api/matches."""

    matches: list[MatchPublic]


class BallPublic(BaseModel):
    """Public representation of a persisted delivery."""

    seq: int
    match_id: str
    cycle: int
    innings: int
    over: int
    ball_in_over: int
    delivery_attempt: int
    over_ball_label: str
    is_legal: bool
    event_type: BallEventType
    runs_batter: int
    runs_extra: int
    runs_total: int
    extra_type: ExtraType | None = None
    is_wicket: bool = False
    wicket_kind: str | None = None
    batter: str
    bowler: str
    description: str
    scoreboard_snapshot: ScoreboardSnapshot
    commentary: str | None = None
    commentary_status: CommentaryStatus = "pending"
    commentary_source: str | None = None
    commentary_generated_at: datetime | None = None
    source: BallSource = "simulator"
    created_at: datetime


class BallsListResponse(BaseModel):
    """Response schema for GET /api/matches/{id}/balls."""

    match_id: str
    since: int
    latest_seq: int
    has_more: bool
    scoreboard: ScoreboardSnapshot
    balls: list[BallPublic]


class SimulateBallRequest(BaseModel):
    """Optional payload for admin-only POST /api/matches/{id}/simulate.

    Uses ``extra="forbid"`` so unexpected or privileged fields (e.g., ``role``,
    ``seq``) are rejected with HTTP 422 rather than silently accepted.
    If ``event_type`` is omitted, a realistic random delivery is generated.
    """

    model_config = ConfigDict(extra="forbid")

    event_type: BallEventType | None = None
    runs_batter: int | None = Field(default=None, ge=0, le=6)
    runs_extra: int | None = Field(default=None, ge=0, le=6)
    extra_type: ExtraType | None = None
    is_wicket: bool | None = None
    wicket_kind: str | None = Field(default=None, min_length=2, max_length=40)
    batter: str | None = Field(default=None, min_length=1, max_length=60)
    bowler: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = Field(default=None, min_length=1, max_length=240)

    @model_validator(mode="after")
    def validate_delivery_combination(self) -> SimulateBallRequest:
        if self.event_type is None:
            # If no event_type is supplied, reject contradictory outcome-specific fields.
            if any(
                val is not None
                for val in (self.runs_batter, self.runs_extra, self.extra_type, self.is_wicket, self.wicket_kind)
            ):
                raise ValueError("event_type is required when specifying runs, extras, or wicket fields.")
            return self

        if self.is_wicket is not True and self.wicket_kind is not None and self.event_type != "wicket":
            raise ValueError("wicket_kind cannot be set when is_wicket is not true.")

        et = self.event_type
        if et == "dot":
            if self.runs_batter not in (None, 0):
                raise ValueError("dot ball must have runs_batter=0.")
            if self.runs_extra not in (None, 0):
                raise ValueError("dot ball must have runs_extra=0.")
            if self.extra_type is not None:
                raise ValueError("dot ball cannot have extra_type.")
            if self.is_wicket is True:
                raise ValueError("dot ball cannot have is_wicket=true.")
        elif et == "run":
            if self.runs_batter is not None and self.runs_batter < 1:
                raise ValueError("run event must have runs_batter >= 1.")
            if self.runs_extra not in (None, 0):
                raise ValueError("run event must have runs_extra=0.")
            if self.extra_type is not None:
                raise ValueError("run event cannot have extra_type.")
            if self.is_wicket is True:
                raise ValueError("run event cannot have is_wicket=true.")
        elif et == "four":
            if self.runs_batter not in (None, 4):
                raise ValueError("four event must have runs_batter=4.")
            if self.runs_extra not in (None, 0):
                raise ValueError("four event must have runs_extra=0.")
            if self.extra_type is not None:
                raise ValueError("four event cannot have extra_type.")
            if self.is_wicket is True:
                raise ValueError("four event cannot have is_wicket=true.")
        elif et == "six":
            if self.runs_batter not in (None, 6):
                raise ValueError("six event must have runs_batter=6.")
            if self.runs_extra not in (None, 0):
                raise ValueError("six event must have runs_extra=0.")
            if self.extra_type is not None:
                raise ValueError("six event cannot have extra_type.")
            if self.is_wicket is True:
                raise ValueError("six event cannot have is_wicket=true.")
        elif et == "wicket":
            if self.is_wicket is False:
                raise ValueError("wicket event cannot have is_wicket=false.")
            if self.runs_extra not in (None, 0):
                raise ValueError("wicket event must have runs_extra=0.")
            if self.extra_type is not None:
                raise ValueError("wicket event cannot have extra_type.")
            if self.runs_batter is not None and self.runs_batter > 3:
                raise ValueError("wicket event runs_batter must be between 0 and 3.")
        elif et == "wide":
            if self.runs_batter not in (None, 0):
                raise ValueError("wide cannot credit batter runs (runs_batter must be 0).")
            if self.runs_extra is not None and self.runs_extra < 1:
                raise ValueError("wide must have runs_extra >= 1.")
            if self.extra_type not in (None, "wide"):
                raise ValueError("wide must have extra_type='wide'.")
        elif et == "no_ball":
            if self.runs_extra is not None and self.runs_extra < 1:
                raise ValueError("no_ball must have runs_extra >= 1.")
            if self.extra_type not in (None, "no_ball"):
                raise ValueError("no_ball must have extra_type='no_ball'.")
        elif et in ("bye", "leg_bye"):
            if self.runs_batter not in (None, 0):
                raise ValueError(f"{et} cannot credit batter runs (runs_batter must be 0).")
            if self.runs_extra is not None and self.runs_extra < 1:
                raise ValueError(f"{et} must have runs_extra >= 1.")
            if self.extra_type not in (None, et):
                raise ValueError(f"{et} must have extra_type='{et}'.")

        return self


class SimulateBallResponse(BaseModel):
    """Response schema for POST /api/matches/{id}/simulate."""

    match_id: str
    ball: BallPublic
    cycle_reset: bool = False


class WSEventEnvelope(BaseModel):
    """Standard server-to-client WebSocket event envelope (WEBSOCKET_DESIGN.md)."""

    type: WSEventType
    match_id: str
    seq: int | None = None
    replayed: bool = False
    timestamp: datetime
    data: dict[str, Any] = Field(default_factory=dict)
