"""Password hashing (Argon2id), HS256 JWT helpers, and RBAC dependencies."""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from jwt.exceptions import ExpiredSignatureError, InvalidTokenError

from app.core.config import Settings
from app.core.database import get_db
from app.core.exceptions import AppError
from app.models.auth import UserPublic, UserRole
from app.repositories.user_repository import UserRepository

# Argon2id with library defaults (memory_cost=65536 KiB, time_cost=3, parallelism=4)
_password_hasher = PasswordHasher()

_bearer_scheme = HTTPBearer(auto_error=False)


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def create_access_token(
    *,
    user_id: str,
    email: str,
    username: str,
    role: UserRole,
    settings: Settings,
    expires_delta: timedelta | None = None,
) -> tuple[str, int]:
    """Sign an HS256 JWT access token and return ``(token, expires_in_seconds)``."""
    now = datetime.now(timezone.utc)
    delta = expires_delta if expires_delta is not None else timedelta(minutes=settings.JWT_EXPIRE_MINUTES)
    exp = now + delta
    payload: dict[str, Any] = {
        "sub": user_id,
        "email": email,
        "username": username,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(
        payload,
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    return token, max(0, int(delta.total_seconds()))


def decode_access_token(token: str, settings: Settings) -> dict[str, Any]:
    """Validate HS256 signature and expiry, returning decoded claims."""
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": ["sub", "exp", "iat", "role"]},
        )
    except ExpiredSignatureError as exc:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has expired.",
            code="TOKEN_EXPIRED",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except InvalidTokenError as exc:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
            code="INVALID_TOKEN",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    if payload.get("role") not in ("fan", "admin"):
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
            code="INVALID_TOKEN",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return payload


def get_app_settings(request: Request) -> Settings:
    """Return runtime Settings stored on app.state."""
    return request.app.state.settings


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    settings: Settings = Depends(get_app_settings),
    db: Any = Depends(get_db),
) -> UserPublic:
    """Resolve and verify the authenticated user from a Bearer JWT.

    Always re-loads the user record from MongoDB so deleted accounts are
    rejected and the server-stored role is enforced as the source of truth.
    """
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided.",
            code="NOT_AUTHENTICATED",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(credentials.credentials, settings)
    user_id = str(payload.get("sub", ""))

    user_repo = UserRepository(db)
    user_doc = await user_repo.find_by_id(user_id)
    if user_doc is None:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found or no longer active.",
            code="INVALID_TOKEN",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return UserPublic(
        id=str(user_doc["_id"]),
        email=user_doc["email"],
        username=user_doc["username"],
        name=user_doc["username"],
        role=user_doc["role"],
    )


def require_roles(*allowed_roles: UserRole) -> Callable[..., Any]:
    """Build a reusable FastAPI dependency enforcing allowed user roles."""

    async def _check_role(current_user: UserPublic = Depends(get_current_user)) -> UserPublic:
        if current_user.role not in allowed_roles:
            raise AppError(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
                code="FORBIDDEN",
            )
        return current_user

    return _check_role


require_admin = require_roles("admin")
