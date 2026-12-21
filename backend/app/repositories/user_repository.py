"""Data access layer for the ``users`` MongoDB collection."""

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from pymongo.errors import DuplicateKeyError

from app.models.auth import UserRole


class DuplicateEmailError(Exception):
    """Raised when inserting a user with an already-registered normalized email."""


class UserRepository:
    """Encapsulates queries against the ``users`` collection."""

    def __init__(self, db: Any) -> None:
        self._collection = db.users

    async def find_by_email(self, email: str) -> dict[str, Any] | None:
        normalized = email.strip().lower()
        return await self._collection.find_one({"email_normalized": normalized})

    async def find_by_id(self, user_id: str) -> dict[str, Any] | None:
        try:
            oid = ObjectId(user_id)
        except (InvalidId, TypeError):
            return None
        return await self._collection.find_one({"_id": oid})

    async def create_user(
        self,
        *,
        email: str,
        username: str,
        password_hash: str,
        role: UserRole,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        cleaned_email = email.strip()
        document: dict[str, Any] = {
            "email": cleaned_email,
            "email_normalized": cleaned_email.lower(),
            "username": username.strip(),
            "password_hash": password_hash,
            "role": role,
            "created_at": now,
            "updated_at": now,
        }
        try:
            result = await self._collection.insert_one(document)
        except DuplicateKeyError as exc:
            raise DuplicateEmailError(cleaned_email.lower()) from exc
        document["_id"] = result.inserted_id
        return document
