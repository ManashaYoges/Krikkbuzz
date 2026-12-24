"""REST endpoints for Web Push VAPID config and user subscription management (B1)."""

from __future__ import annotations

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, Request, status

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.security import get_app_settings, get_current_user
from app.models.auth import UserPublic
from app.models.push import (
    PushConfigResponse,
    PushDeleteRequest,
    PushDeleteResponse,
    PushSubscriptionListResponse,
    PushSubscriptionPublic,
    PushSubscriptionRequest,
    PushSubscriptionStatusResponse,
)
from app.repositories.push_repository import PushSubscriptionRepository
from app.services.match_service import MatchService

router = APIRouter(prefix="/api/push", tags=["push"])


def get_push_repo(request: Request) -> PushSubscriptionRepository:
    return request.app.state.push_repo


def get_match_service(request: Request) -> MatchService:
    return request.app.state.match_service


@router.get("/config", response_model=PushConfigResponse, status_code=status.HTTP_200_OK)
async def get_push_config(
    settings: Settings = Depends(get_app_settings),
) -> PushConfigResponse:
    """Return public Web Push availability and VAPID public key (never private key)."""
    enabled = bool(settings.PUSH_ENABLED and settings.VAPID_PUBLIC_KEY and settings.VAPID_PRIVATE_KEY)
    return PushConfigResponse(
        enabled=enabled,
        vapid_public_key=settings.VAPID_PUBLIC_KEY if enabled else None,
    )


@router.post(
    "/subscriptions",
    response_model=PushSubscriptionStatusResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_push_subscription(
    payload: PushSubscriptionRequest,
    current_user: UserPublic = Depends(get_current_user),
    push_repo: PushSubscriptionRepository = Depends(get_push_repo),
    match_service: MatchService = Depends(get_match_service),
) -> PushSubscriptionStatusResponse:
    """Register or update the authenticated user's Web Push subscription."""
    if payload.match_id is not None:
        match_doc = await match_service.get_match_doc(payload.match_id)
        if match_doc is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Match '{payload.match_id}' was not found.",
                code="MATCH_NOT_FOUND",
            )

    doc = await push_repo.upsert_subscription(
        user_id=current_user.id,
        endpoint=payload.endpoint,
        keys=payload.keys.model_dump(),
        match_id=payload.match_id,
    )
    return PushSubscriptionStatusResponse(
        subscribed=True,
        id=str(doc["_id"]),
        endpoint_hash=str(doc["endpoint_hash"]),
        match_id=doc.get("match_id"),
    )


@router.get(
    "/subscriptions",
    response_model=PushSubscriptionListResponse,
    status_code=status.HTTP_200_OK,
)
async def list_my_push_subscriptions(
    current_user: UserPublic = Depends(get_current_user),
    push_repo: PushSubscriptionRepository = Depends(get_push_repo),
) -> PushSubscriptionListResponse:
    """List ONLY the authenticated user's own push subscriptions (no raw secrets)."""
    docs = await push_repo.list_for_user(current_user.id)
    items = [
        PushSubscriptionPublic(
            id=str(doc["_id"]),
            endpoint_hash=str(doc["endpoint_hash"]),
            match_id=doc.get("match_id"),
            created_at=doc["created_at"],
            updated_at=doc["updated_at"],
        )
        for doc in docs
    ]
    return PushSubscriptionListResponse(count=len(items), subscriptions=items)


@router.delete(
    "/subscriptions",
    response_model=PushDeleteResponse,
    status_code=status.HTTP_200_OK,
)
async def delete_push_subscription_by_endpoint(
    payload: PushDeleteRequest,
    current_user: UserPublic = Depends(get_current_user),
    push_repo: PushSubscriptionRepository = Depends(get_push_repo),
) -> PushDeleteResponse:
    """Remove a push subscription owned by the authenticated user."""
    removed = await push_repo.delete_for_user_by_endpoint(current_user.id, payload.endpoint)
    return PushDeleteResponse(removed=removed)


@router.delete(
    "/subscriptions/{subscription_id}",
    response_model=PushDeleteResponse,
    status_code=status.HTTP_200_OK,
)
async def delete_push_subscription_by_id(
    subscription_id: str,
    current_user: UserPublic = Depends(get_current_user),
    push_repo: PushSubscriptionRepository = Depends(get_push_repo),
) -> PushDeleteResponse:
    """Remove a push subscription by ID strictly scoped to the authenticated user."""
    try:
        oid = ObjectId(subscription_id)
    except (InvalidId, TypeError) as exc:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Subscription not found.",
            code="SUBSCRIPTION_NOT_FOUND",
        ) from exc

    removed = await push_repo.delete_for_user_by_id(current_user.id, oid)
    if not removed:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Subscription not found.",
            code="SUBSCRIPTION_NOT_FOUND",
        )
    return PushDeleteResponse(removed=True)
