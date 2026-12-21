"""Over-based prediction submission and live leaderboard REST endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status

from app.core.security import get_current_user
from app.models.auth import UserPublic
from app.models.prediction import (
    LeaderboardResponse,
    PredictionCreateRequest,
    PredictionCreateResponse,
)
from app.services.prediction_service import PredictionService

router = APIRouter(prefix="/api/matches", tags=["predictions"])


def get_prediction_service(request: Request) -> PredictionService:
    """Return the app-scoped ``PredictionService`` initialized during app setup."""
    return request.app.state.prediction_service


@router.post(
    "/{match_id}/predictions",
    response_model=PredictionCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_prediction(
    match_id: str,
    payload: PredictionCreateRequest,
    current_user: UserPublic = Depends(get_current_user),
    prediction_service: PredictionService = Depends(get_prediction_service),
) -> PredictionCreateResponse:
    """Submit a prediction for an upcoming over — authentication required."""
    return await prediction_service.create_prediction(match_id, payload, current_user)


@router.get(
    "/{match_id}/leaderboard",
    response_model=LeaderboardResponse,
    status_code=status.HTTP_200_OK,
)
async def get_leaderboard(
    match_id: str,
    limit: int = Query(default=20, ge=1, le=100, description="Maximum leaderboard entries"),
    prediction_service: PredictionService = Depends(get_prediction_service),
) -> LeaderboardResponse:
    """Return the cumulative match leaderboard ranked deterministically."""
    return await prediction_service.get_leaderboard(match_id, limit=limit)
