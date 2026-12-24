"""Pydantic schemas for AI ball-by-ball commentary and Ask the Match."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.match import BallEventType, CommentaryStatus

MAX_ASK_QUESTION_LENGTH = 300


class CommentaryItem(BaseModel):
    """Public commentary record attached to a persisted delivery."""

    seq: int
    match_id: str
    cycle: int
    innings: int
    over: int
    ball_in_over: int
    over_ball_label: str
    event_type: BallEventType
    runs_total: int
    is_wicket: bool
    batter: str
    bowler: str
    commentary: str | None = None
    commentary_status: CommentaryStatus
    commentary_source: str | None = None
    commentary_generated_at: datetime | None = None


class CommentaryHistoryResponse(BaseModel):
    """Response schema for ``GET /api/matches/{id}/commentary``."""

    match_id: str
    cycle: int | None = None
    innings: int | None = None
    count: int
    items: list[CommentaryItem]


class AskRequest(BaseModel):
    """Request payload for ``POST /api/matches/{id}/ask``.

    ``extra="forbid"`` rejects unexpected or spoofed fields such as ``user_id``,
    ``match_context``, or ``system_instruction``.
    """

    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=3, max_length=MAX_ASK_QUESTION_LENGTH)

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Question must be at least 3 non-whitespace characters.")
        if len(cleaned) > MAX_ASK_QUESTION_LENGTH:
            raise ValueError(f"Question must be at most {MAX_ASK_QUESTION_LENGTH} characters.")
        return cleaned


class AskCitation(BaseModel):
    """Verified persisted delivery cited in an Ask the Match answer."""

    seq: int
    over_ball: str
    event_type: BallEventType


class AskModelOutput(BaseModel):
    """Structured JSON output expected from Gemini for Ask the Match."""

    supported: bool
    answer: str
    cited_seqs: list[int] = Field(default_factory=list)


class AskResponse(BaseModel):
    """Response schema for ``POST /api/matches/{id}/ask``."""

    match_id: str
    question: str
    answer: str
    supported: bool
    citations: list[AskCitation] = Field(default_factory=list)
    grounded_on_seq: int
    cycle: int
    innings: int
    model: str
    fallback: bool = False


class CommentaryStatusSummary(BaseModel):
    """Internal helper summary for commentary recovery operations."""

    recovered_count: int
    status: Literal["scheduled", "idle"]


InningsSummaryStatus = Literal["ready", "empty", "insufficient_data"]


class InningsSummaryModelOutput(BaseModel):
    """Structured JSON output expected from Gemini for AI innings summary (G2)."""

    highlights: list[str] = Field(..., min_length=3, max_length=3)


class InningsSummaryTeam(BaseModel):
    """Team code and display name included in an innings summary."""

    code: str
    name: str


class InningsSummaryBatterStat(BaseModel):
    """Top batter statistics computed deterministically in Python."""

    batter: str
    runs: int
    balls_faced: int
    fours: int
    sixes: int
    dismissed: bool


class InningsSummaryBowlerStat(BaseModel):
    """Best bowler statistics computed deterministically in Python."""

    bowler: str
    runs_conceded: int
    wickets: int
    overs_display: str


class InningsSummaryOverStat(BaseModel):
    """Highest-scoring over statistics computed deterministically in Python."""

    over: int
    runs: int
    wickets: int
    legal_balls: int


class InningsSummaryStats(BaseModel):
    """Deterministic innings statistics computed exclusively in Python."""

    runs: int
    wickets: int
    overs_display: str
    run_rate: float
    fours: int
    sixes: int
    extras: int
    deliveries_count: int
    top_batter: InningsSummaryBatterStat | None = None
    best_bowler: InningsSummaryBowlerStat | None = None
    highest_over: InningsSummaryOverStat | None = None


class InningsSummaryResponse(BaseModel):
    """Response schema for ``GET /api/matches/{id}/innings-summary``."""

    match_id: str
    cycle: int
    innings: int
    status: InningsSummaryStatus
    innings_complete: bool
    batting_team: InningsSummaryTeam | None = None
    bowling_team: InningsSummaryTeam | None = None
    highlights: list[str] = Field(default_factory=list)
    stats: InningsSummaryStats | None = None
    grounded_on_seq: int
    deliveries_count: int
    model: str | None = None
    cached: bool = False
    message: str | None = None
    generated_at: datetime | None = None
