"""Match listing, ball replay history, and admin-only simulation endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status

from app.core.security import require_admin
from app.models.auth import UserPublic
from app.models.match import (
    BallsListResponse,
    MatchListResponse,
    SimulateBallRequest,
    SimulateBallResponse,
)
from app.services.match_service import MatchService

router = APIRouter(prefix="/api/matches", tags=["matches"])


def get_match_service(request: Request) -> MatchService:
    """Return the app-scoped ``MatchService`` initialized during app setup."""
    return request.app.state.match_service


@router.get("", response_model=MatchListResponse, status_code=status.HTTP_200_OK)
async def list_matches(
    match_service: MatchService = Depends(get_match_service),
) -> MatchListResponse:
    """Return available matches and their current scoreboards."""
    return await match_service.list_matches()


@router.get("/{match_id}/balls", response_model=BallsListResponse, status_code=status.HTTP_200_OK)
async def get_match_balls(
    match_id: str,
    since: int = Query(default=0, ge=0, description="Return deliveries with seq > since"),
    limit: int = Query(default=200, ge=1, le=500, description="Maximum deliveries to return"),
    match_service: MatchService = Depends(get_match_service),
) -> BallsListResponse:
    """Return persisted deliveries for ``match_id`` with ``seq > since`` in ascending order."""
    return await match_service.get_balls_since(match_id, since=since, limit=limit)


@router.post(
    "/{match_id}/simulate",
    response_model=SimulateBallResponse,
    status_code=status.HTTP_201_CREATED,
)
async def simulate_ball(
    match_id: str,
    payload: SimulateBallRequest | None = None,
    _admin: UserPublic = Depends(require_admin),
    match_service: MatchService = Depends(get_match_service),
) -> SimulateBallResponse:
    """Inject a validated (or random) delivery immediately — admin role required."""
    return await match_service.record_ball(
        match_id,
        request=payload,
        source="admin_manual",
    )
