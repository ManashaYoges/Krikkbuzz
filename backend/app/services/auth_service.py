"""Business logic for user registration and login."""

import logging

from fastapi import status

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.security import create_access_token, hash_password, verify_password
from app.models.auth import AuthResponse, LoginRequest, SignupRequest, UserPublic
from app.repositories.user_repository import DuplicateEmailError, UserRepository

logger = logging.getLogger(__name__)


class AuthService:
    """Handles fan signup and credential login with Argon2id + HS256 JWT."""

    def __init__(self, user_repository: UserRepository, settings: Settings) -> None:
        self._users = user_repository
        self._settings = settings

    async def signup(self, payload: SignupRequest) -> AuthResponse:
        """Register a new account. Always assigns ``role="fan"`` server-side."""
        existing = await self._users.find_by_email(payload.email)
        if existing is not None:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
                code="EMAIL_ALREADY_EXISTS",
            )

        password_hash = hash_password(payload.password)
        display_name = payload.name or payload.username or ""
        try:
            user_doc = await self._users.create_user(
                email=payload.email,
                username=display_name,
                password_hash=password_hash,
                role="fan",
            )
        except DuplicateEmailError as exc:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
                code="EMAIL_ALREADY_EXISTS",
            ) from exc

        logger.info("Registered new fan account user_id=%s", user_doc["_id"])
        return self._build_auth_response(user_doc)

    async def login(self, payload: LoginRequest) -> AuthResponse:
        """Authenticate an existing user and issue a signed HS256 JWT."""
        user_doc = await self._users.find_by_email(payload.email)
        if user_doc is None or not verify_password(payload.password, user_doc["password_hash"]):
            raise AppError(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
                code="INVALID_CREDENTIALS",
                headers={"WWW-Authenticate": "Bearer"},
            )

        logger.info("Authenticated user_id=%s role=%s", user_doc["_id"], user_doc["role"])
        return self._build_auth_response(user_doc)

    def _build_auth_response(self, user_doc: dict) -> AuthResponse:
        public_user = UserPublic(
            id=str(user_doc["_id"]),
            email=user_doc["email"],
            username=user_doc["username"],
            name=user_doc["username"],
            role=user_doc["role"],
        )
        token, expires_in = create_access_token(
            user_id=public_user.id,
            email=public_user.email,
            username=public_user.username,
            role=public_user.role,
            settings=self._settings,
        )
        return AuthResponse(
            token=token,
            access_token=token,
            token_type="bearer",
            expires_in=expires_in,
            user=public_user,
        )
