"""Pydantic schemas and pure scoring rules for over-based predictions and leaderboard."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PredictionBucket = Literal["0-5", "6-10", "11+"]
PredictionStatus = Literal["pending", "scored", "void"]
PredictionResult = Literal["exact", "partial", "miss"]

BUCKET_ORDER: tuple[PredictionBucket, ...] = ("0-5", "6-10", "11+")
_BUCKET_INDEX: dict[PredictionBucket, int] = {b: i for i, b in enumerate(BUCKET_ORDER)}

POINTS_EXACT = 10
POINTS_PARTIAL = 3
POINTS_MISS = 0


def bucket_for_runs(actual_runs: int) -> PredictionBucket:
    """Map actual total runs in an over (including all extras) to its bucket.

    Buckets are strictly non-overlapping:
    - ``0-5``: 0 to 5 runs
    - ``6-10``: 6 to 10 runs
    - ``11+``: 11 or more runs
    """
    if actual_runs < 0:
        raise ValueError("actual_runs cannot be negative.")
    if actual_runs <= 5:
        return "0-5"
    if actual_runs <= 10:
        return "6-10"
    return "11+"


def score_prediction(
    predicted_bucket: PredictionBucket,
    actual_runs: int,
) -> tuple[PredictionBucket, PredictionResult, int]:
    """Return ``(actual_bucket, result, points)`` for a prediction.

    Scoring rules (ordered buckets ``0-5 -> 6-10 -> 11+``):
    - Exact bucket (distance 0): 10 points (``"exact"``)
    - Adjacent bucket (distance 1): 3 points (``"partial"``)
    - Incorrect bucket (distance 2): 0 points (``"miss"``)
    """
    actual_bucket = bucket_for_runs(actual_runs)
    distance = abs(_BUCKET_INDEX[predicted_bucket] - _BUCKET_INDEX[actual_bucket])
    if distance == 0:
        return actual_bucket, "exact", POINTS_EXACT
    if distance == 1:
        return actual_bucket, "partial", POINTS_PARTIAL
    return actual_bucket, "miss", POINTS_MISS


class PredictionCreateRequest(BaseModel):
    """Fan request payload for ``POST /api/matches/{id}/predictions``.

    ``extra="forbid"`` ensures clients cannot supply ``user_id``, ``cycle``,
    ``actual_runs``, ``points``, or ``status``. Over numbers are 1-indexed
    matching the match engine (``1..max_overs``).
    """

    model_config = ConfigDict(extra="forbid")

    innings: Literal[1, 2]
    over: int = Field(..., ge=1, description="1-indexed target over number")
    bucket: PredictionBucket


class PredictionPublic(BaseModel):
    """Public representation of a persisted prediction."""

    id: str
    match_id: str
    cycle: int
    innings: int
    over: int
    user_id: str
    display_name: str
    bucket: PredictionBucket
    status: PredictionStatus
    actual_runs: int | None = None
    actual_bucket: PredictionBucket | None = None
    result: PredictionResult | None = None
    points: int = 0
    created_at: datetime
    scored_at: datetime | None = None


class PredictionCreateResponse(BaseModel):
    """Response schema for ``POST /api/matches/{id}/predictions``."""

    prediction: PredictionPublic


class LeaderboardEntry(BaseModel):
    """Public leaderboard row — never exposes email, password_hash, or JWT."""

    rank: int
    user_id: str
    display_name: str
    total_points: int
    correct_predictions: int
    partial_predictions: int
    total_predictions: int
    updated_at: datetime


class LeaderboardResponse(BaseModel):
    """Response schema for ``GET /api/matches/{id}/leaderboard``.

    The leaderboard is cumulative per ``match_id`` across repeated simulator
    cycles; individual predictions remain isolated by ``(match_id, cycle, innings, over)``.
    """

    match_id: str
    scope: Literal["cumulative_match"] = "cumulative_match"
    cycle: int
    updated_at: datetime
    entries: list[LeaderboardEntry]
