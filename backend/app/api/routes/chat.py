"""Live match chat REST endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status

from app.core.security import get_current_user
from app.models.auth import UserPublic
from app.models.chat import ChatMessageCreateRequest, ChatMessageCreateResponse
from app.services.chat_service import ChatService

router = APIRouter(prefix="/api/matches", tags=["chat"])


def get_chat_service(request: Request) -> ChatService:
    """Return the app-scoped ``ChatService`` initialized during app setup."""
    return request.app.state.chat_service


@router.post(
    "/{match_id}/chat",
    response_model=ChatMessageCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_chat_message(
    match_id: str,
    payload: ChatMessageCreateRequest,
    current_user: UserPublic = Depends(get_current_user),
    chat_service: ChatService = Depends(get_chat_service),
) -> ChatMessageCreateResponse:
    """Submit a live chat message (auth + 5/10s rate limit + Gemini moderation)."""
    return await chat_service.send_message(match_id, payload, current_user)
