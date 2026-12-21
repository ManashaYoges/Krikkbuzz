"""Shared pytest fixtures for Phase 2 backend tests.

Uses an explicit in-memory MongoDB double mimicking Motor's async collection
interface so unit/API tests execute deterministically without a live mongod.
Live MongoDB tests can be run separately when a MongoDB server is available.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from bson import ObjectId
from fastapi import Depends
import pytest
from pymongo.errors import DuplicateKeyError

from app.core.config import Settings
from app.core.database import DatabaseManager, ensure_indexes
from app.core.security import get_current_user, require_admin
from app.core.seed import seed_admin_user
from app.main import create_app
from app.models.auth import UserPublic


TEST_JWT_SECRET = "unit-test-secret-key-with-sufficient-entropy-123456"
TEST_ADMIN_EMAIL = "admin@example.com"
TEST_ADMIN_PASSWORD = "AdminStrongPassword!99"


@dataclass
class _InsertResult:
    inserted_id: Any


class FakeCollection:
    """Minimal async MongoDB collection double supporting Phase 2 operations."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._docs: list[dict[str, Any]] = []
        self.indexes: list[dict[str, Any]] = []
        self._unique_fields: list[tuple[str, ...]] = []

    async def create_index(self, keys: list[tuple[str, int]], **kwargs: Any) -> str:
        spec = {
            "keys": list(keys),
            "unique": bool(kwargs.get("unique", False)),
            "name": kwargs.get("name"),
        }
        self.indexes.append(spec)
        if spec["unique"]:
            field_tuple = tuple(k for k, _ in keys)
            if field_tuple not in self._unique_fields:
                self._unique_fields.append(field_tuple)
        return spec["name"] or "_".join(k for k, _ in keys)

    async def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        for doc in self._docs:
            if all(doc.get(k) == v for k, v in query.items()):
                return deepcopy(doc)
        return None

    async def insert_one(self, document: dict[str, Any]) -> _InsertResult:
        doc = deepcopy(document)
        if "_id" not in doc:
            doc["_id"] = ObjectId()

        for field_tuple in self._unique_fields:
            new_key = tuple(doc.get(f) for f in field_tuple)
            for existing in self._docs:
                existing_key = tuple(existing.get(f) for f in field_tuple)
                if new_key == existing_key:
                    raise DuplicateKeyError(f"Duplicate key on {self.name}: {field_tuple}")

        self._docs.append(doc)
        return _InsertResult(inserted_id=doc["_id"])


class FakeDatabase:
    """Minimal async database double exposing collections used by ensure_indexes."""

    def __init__(self, *, ping_ok: bool = True) -> None:
        self.ping_ok = ping_ok
        self.users = FakeCollection("users")
        self.matches = FakeCollection("matches")
        self.balls = FakeCollection("balls")
        self.predictions = FakeCollection("predictions")
        self.leaderboard = FakeCollection("leaderboard")
        self.chat_messages = FakeCollection("chat_messages")

    async def command(self, name: str) -> dict[str, int]:
        if name == "ping":
            if not self.ping_ok:
                raise ConnectionError("Simulated MongoDB outage")
            return {"ok": 1}
        raise NotImplementedError(name)


class FakeDatabaseManager(DatabaseManager):
    """Drop-in DatabaseManager backed by FakeDatabase."""

    def __init__(self, fake_db: FakeDatabase) -> None:
        super().__init__(uri="mongodb://fake-in-memory", db_name="krikbuzz_test")
        self.fake_db = fake_db
        self.db = fake_db  # type: ignore[assignment]

    async def connect(self) -> Any:
        self.db = self.fake_db  # type: ignore[assignment]
        return self.fake_db

    async def close(self) -> None:
        self.db = None

    async def ping(self) -> bool:
        if self.db is None:
            return False
        try:
            await self.db.command("ping")
            return True
        except Exception:
            return False


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        APP_ENV="test",
        JWT_SECRET_KEY=TEST_JWT_SECRET,
        JWT_ALGORITHM="HS256",
        JWT_EXPIRE_MINUTES=60,
        SEED_ADMIN_EMAIL=TEST_ADMIN_EMAIL,
        SEED_ADMIN_PASSWORD=TEST_ADMIN_PASSWORD,
        SIMULATOR_ENABLED=True,
        SIMULATOR_INTERVAL_SECONDS=3.0,
        LOG_LEVEL="WARNING",
    )


@pytest.fixture
def fake_db() -> FakeDatabase:
    return FakeDatabase(ping_ok=True)


@pytest.fixture
async def app(test_settings: Settings, fake_db: FakeDatabase):
    db_manager = FakeDatabaseManager(fake_db)
    application = create_app(settings_override=test_settings, db_manager_override=db_manager)

    # Test-only routes to verify reusable auth/RBAC dependencies before Phase 3 routes exist
    @application.get("/api/_test/me")
    async def test_me(current_user: UserPublic = Depends(get_current_user)):
        return current_user.model_dump()

    @application.post("/api/_test/admin-only")
    async def test_admin_only(current_user: UserPublic = Depends(require_admin)):
        return {"ok": True, "admin_id": current_user.id, "role": current_user.role}

    await db_manager.connect()
    await ensure_indexes(fake_db)
    await seed_admin_user(fake_db, test_settings)
    yield application
    await db_manager.close()
