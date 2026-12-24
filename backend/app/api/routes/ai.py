"""AI commentary history and grounded Ask the Match REST endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status

from app.core.exceptions import AppError
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.security import get_current_user
from app.models.ai import (
    AskRequest,
    AskResponse,
    CommentaryHistoryResponse,
    CommentaryItem,
    InningsSummaryResponse,
)
from app.models.auth import UserPublic
from app.repositories.ball_repository import BallRepository
from app.services.ask_service import AskService
from app.services.innings_summary_service import InningsSummaryService
from app.services.match_service import MatchService

router = APIRouter(prefix="/api/matches", tags=["ai"])


def get_ask_service(request: Request) -> AskService:
    """Return the app-scoped ``AskService`` initialized during app setup."""
    return request.app.state.ask_service


def get_innings_summary_service(request: Request) -> InningsSummaryService:
    """Return the app-scoped ``InningsSummaryService`` initialized during app setup."""
    return request.app.state.innings_summary_service


def get_match_service(request: Request) -> MatchService:
    return request.app.state.match_service


def get_ball_repository(request: Request) -> BallRepository:
    return request.app.state.ball_repo


@router.get(
    "/{match_id}/commentary",
    response_model=CommentaryHistoryResponse,
    status_code=status.HTTP_200_OK,
)
async def get_commentary_history(
    match_id: str,
    limit: int = Query(default=50, ge=1, le=200, description="Maximum commentary items to return"),
    cycle: int | None = Query(default=None, ge=1, description="Optional cycle filter"),
    innings: int | None = Query(default=None, ge=1, le=2, description="Optional innings filter"),
    match_service: MatchService = Depends(get_match_service),
    ball_repo: BallRepository = Depends(get_ball_repository),
) -> CommentaryHistoryResponse:
    """Return bounded match-specific commentary history ordered ascending by ``seq``."""
    match_doc = await match_service.get_match_doc(match_id)
    if match_doc is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Match '{match_id}' was not found.",
            code="MATCH_NOT_FOUND",
        )

    docs = await ball_repo.get_commentary_history(
        match_id,
        limit=limit,
        cycle=cycle,
        innings=innings,
    )
    items = [
        CommentaryItem(
            seq=int(doc["seq"]),
            match_id=str(doc["match_id"]),
            cycle=int(doc.get("cycle", 1)),
            innings=int(doc.get("innings", 1)),
            over=int(doc["over"]),
            ball_in_over=int(doc["ball_in_over"]),
            over_ball_label=str(doc["over_ball_label"]),
            event_type=doc["event_type"],
            runs_total=int(doc.get("runs_total", 0)),
            is_wicket=bool(doc.get("is_wicket", False)),
            batter=str(doc["batter"]),
            bowler=str(doc["bowler"]),
            commentary=doc.get("commentary"),
            commentary_status=doc.get("commentary_status", "pending"),
            commentary_source=doc.get("commentary_source"),
            commentary_generated_at=doc.get("commentary_generated_at"),
        )
        for doc in docs
    ]
    return CommentaryHistoryResponse(
        match_id=match_id,
        cycle=cycle,
        innings=innings,
        count=len(items),
        items=items,
    )


@router.post(
    "/{match_id}/ask",
    response_model=AskResponse,
    status_code=status.HTTP_200_OK,
)
async def ask_the_match(
    match_id: str,
    request: Request,
    payload: AskRequest,
    current_user: UserPublic = Depends(get_current_user),
    ask_service: AskService = Depends(get_ask_service),
) -> AskResponse:
    """Answer a question strictly from stored match facts (fan & admin auth required)."""
    limiter: SlidingWindowRateLimiter = request.app.state.ask_limiter
    limiter.check_and_record(f"ask:{current_user.id}")
    return await ask_service.ask(match_id, payload)


@router.get(
    "/{match_id}/innings-summary",
    response_model=InningsSummaryResponse,
    status_code=status.HTTP_200_OK,
)
async def get_innings_summary(
    match_id: str,
    innings: int | None = Query(default=None, ge=1, le=2, description="Optional innings filter (1 or 2)"),
    cycle: int | None = Query(default=None, ge=1, description="Optional match cycle filter"),
    summary_service: InningsSummaryService = Depends(get_innings_summary_service),
) -> InningsSummaryResponse:
    """Return 3 grounded AI highlights for the requested match innings (cached in MongoDB)."""
    return await summary_service.get_summary(match_id, innings=innings, cycle=cycle)
