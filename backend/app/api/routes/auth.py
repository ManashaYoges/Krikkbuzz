"""Authentication routes: signup and login."""

from typing import Any

from fastapi import APIRouter, Depends, status

from app.core.config import Settings
from app.core.database import get_db
from app.core.security import get_app_settings
from app.models.auth import AuthResponse, LoginRequest, SignupRequest
from app.repositories.user_repository import UserRepository
from app.services.auth_service import AuthService

router = APIRouter(prefix="/api/auth", tags=["auth"])


def get_auth_service(
    db: Any = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> AuthService:
    return AuthService(UserRepository(db), settings)


@router.post("/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
async def signup(
    payload: SignupRequest,
    auth_service: AuthService = Depends(get_auth_service),
) -> AuthResponse:
    """Register a new fan account and return an HS256 JWT."""
    return await auth_service.signup(payload)


@router.post("/login", response_model=AuthResponse, status_code=status.HTTP_200_OK)
async def login(
    payload: LoginRequest,
    auth_service: AuthService = Depends(get_auth_service),
) -> AuthResponse:
    """Authenticate an existing user and return an HS256 JWT."""
    return await auth_service.login(payload)
