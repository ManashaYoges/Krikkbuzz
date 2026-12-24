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
from pymongo import DESCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.config import Settings
from app.core.database import DatabaseManager, ensure_indexes
from app.core.security import get_current_user, require_admin
from app.core.seed import seed_admin_user
from app.main import create_app
from app.models.ai import AskModelOutput
from app.models.auth import UserPublic
from app.models.chat import ModerationDecision
from app.repositories.ball_repository import BallRepository
from app.repositories.chat_repository import ChatRepository
from app.repositories.innings_summary_repository import InningsSummaryRepository
from app.repositories.leaderboard_repository import LeaderboardRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.prediction_repository import PredictionRepository
from app.repositories.push_repository import PushSubscriptionRepository
from app.services.ask_service import AskService
from app.services.chat_service import ChatService
from app.services.commentary_worker import CommentaryWorker
from app.services.innings_summary_service import InningsSummaryService
from app.services.match_service import MatchService
from app.services.prediction_service import PredictionService
from app.services.push_worker import WicketPushWorker
from app.ws.manager import ConnectionManager


TEST_JWT_SECRET = "unit-test-secret-key-with-sufficient-entropy-123456"
TEST_ADMIN_EMAIL = "admin@example.com"
TEST_ADMIN_PASSWORD = "AdminStrongPassword!99"


@dataclass
class _InsertResult:
    inserted_id: Any


@dataclass
class _UpdateResult:
    matched_count: int
    modified_count: int


@dataclass
class _DeleteResult:
    deleted_count: int


def _matches_query(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    for key, condition in query.items():
        value = doc.get(key)
        if isinstance(condition, dict):
            for op, expected in condition.items():
                if op == "$gt":
                    if value is None or not (value > expected):
                        return False
                elif op == "$gte":
                    if value is None or not (value >= expected):
                        return False
                elif op == "$lt":
                    if value is None or not (value < expected):
                        return False
                elif op == "$lte":
                    if value is None or not (value <= expected):
                        return False
                elif op == "$in":
                    if value not in expected:
                        return False
                else:
                    raise NotImplementedError(f"Unsupported operator: {op}")
        else:
            if value != condition:
                return False
    return True


def _apply_update(doc: dict[str, Any], update: dict[str, Any], *, is_insert: bool = False) -> None:
    if is_insert and "$setOnInsert" in update:
        for key, val in update["$setOnInsert"].items():
            doc[key] = deepcopy(val)
    if "$inc" in update:
        for key, delta in update["$inc"].items():
            doc[key] = doc.get(key, 0) + delta
    if "$set" in update:
        for key, val in update["$set"].items():
            doc[key] = deepcopy(val)


class FakeCursor:
    """Minimal async cursor mimicking Motor's ``find().sort().limit().to_list()``."""

    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs
        self._sort_keys: list[tuple[str, int]] = []
        self._limit: int | None = None

    def sort(self, keys: list[tuple[str, int]]) -> FakeCursor:
        self._sort_keys = list(keys)
        return self

    def limit(self, count: int) -> FakeCursor:
        self._limit = count
        return self

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        results = list(self._docs)
        for field_name, direction in reversed(self._sort_keys):
            reverse = direction == DESCENDING
            results.sort(key=lambda d: d.get(field_name), reverse=reverse)
        cap = self._limit
        if length is not None:
            cap = length if cap is None else min(cap, length)
        if cap is not None:
            results = results[:cap]
        return [deepcopy(doc) for doc in results]


class FakeSession:
    """Minimal async session double providing snapshot/rollback ACID transactions."""

    def __init__(self, db: FakeDatabase) -> None:
        self._db = db
        self._snapshots: dict[str, list[dict[str, Any]]] | None = None

    async def __aenter__(self) -> FakeSession:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if self._snapshots is not None:
            # Uncommitted transaction rolls back on context exit.
            self._rollback()
        return False

    def _snapshot(self) -> dict[str, list[dict[str, Any]]]:
        return {
            name: deepcopy(getattr(self._db, name)._docs)
            for name in (
                "users",
                "matches",
                "balls",
                "predictions",
                "leaderboard",
                "chat_messages",
                "chat_rate_limits",
                "innings_summaries",
                "push_subscriptions",
                "push_notifications_sent",
            )
        }

    def _rollback(self) -> None:
        if self._snapshots is not None:
            for name, docs in self._snapshots.items():
                getattr(self._db, name)._docs = deepcopy(docs)
            self._snapshots = None

    async def with_transaction(
        self,
        callback: Any,
        *,
        read_concern: Any = None,
        write_concern: Any = None,
    ) -> Any:
        self._snapshots = self._snapshot()
        try:
            result = await callback(self)
        except BaseException:
            self._rollback()
            raise
        # Commit succeeds atomically: discard rollback snapshot.
        self._snapshots = None
        return result


class FakeClient:
    """Minimal async MongoDB client double supporting ``start_session()``."""

    def __init__(self, db: FakeDatabase) -> None:
        self._db = db

    async def start_session(self) -> FakeSession:
        return FakeSession(self._db)


class FakeCollection:
    """Minimal async MongoDB collection double supporting Phase 2 & 3 operations."""

    def __init__(self, name: str, database: FakeDatabase | None = None) -> None:
        self.name = name
        self.database = database
        self._docs: list[dict[str, Any]] = []
        self.indexes: list[dict[str, Any]] = []
        self._unique_fields: list[tuple[str, ...]] = [("_id",)]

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

    async def find_one(self, query: dict[str, Any], **kwargs: Any) -> dict[str, Any] | None:
        for doc in self._docs:
            if _matches_query(doc, query):
                return deepcopy(doc)
        return None

    def find(self, query: dict[str, Any], **kwargs: Any) -> FakeCursor:
        matched = [doc for doc in self._docs if _matches_query(doc, query)]
        return FakeCursor(matched)

    async def insert_one(self, document: dict[str, Any], **kwargs: Any) -> _InsertResult:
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

    async def find_one_and_update(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        *,
        return_document: Any = ReturnDocument.BEFORE,
        **kwargs: Any,
    ) -> dict[str, Any] | None:
        for doc in self._docs:
            if _matches_query(doc, query):
                before = deepcopy(doc)
                _apply_update(doc, update)
                return deepcopy(doc) if return_document == ReturnDocument.AFTER else before
        return None

    async def update_one(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        *,
        upsert: bool = False,
        **kwargs: Any,
    ) -> _UpdateResult:
        for doc in self._docs:
            if _matches_query(doc, query):
                _apply_update(doc, update, is_insert=False)
                return _UpdateResult(matched_count=1, modified_count=1)
        if upsert:
            new_doc: dict[str, Any] = {
                k: deepcopy(v) for k, v in query.items() if not isinstance(v, dict)
            }
            new_doc.setdefault("_id", ObjectId())
            _apply_update(new_doc, update, is_insert=True)
            for field_tuple in self._unique_fields:
                new_key = tuple(new_doc.get(f) for f in field_tuple)
                for existing in self._docs:
                    if new_key == tuple(existing.get(f) for f in field_tuple):
                        raise DuplicateKeyError(f"Duplicate key on {self.name}: {field_tuple}")
            self._docs.append(new_doc)
            return _UpdateResult(matched_count=0, modified_count=1)
        return _UpdateResult(matched_count=0, modified_count=0)

    async def delete_one(self, query: dict[str, Any], **kwargs: Any) -> _DeleteResult:
        for idx, doc in enumerate(self._docs):
            if _matches_query(doc, query):
                del self._docs[idx]
                return _DeleteResult(deleted_count=1)
        return _DeleteResult(deleted_count=0)


class FakeDatabase:
    """Minimal async database double exposing collections used by ensure_indexes."""

    def __init__(self, *, ping_ok: bool = True, replica_set: bool = True) -> None:
        self.ping_ok = ping_ok
        self.replica_set = replica_set
        self.client = FakeClient(self)
        self.users = FakeCollection("users", self)
        self.matches = FakeCollection("matches", self)
        self.balls = FakeCollection("balls", self)
        self.predictions = FakeCollection("predictions", self)
        self.leaderboard = FakeCollection("leaderboard", self)
        self.chat_messages = FakeCollection("chat_messages", self)
        self.chat_rate_limits = FakeCollection("chat_rate_limits", self)
        self.innings_summaries = FakeCollection("innings_summaries", self)
        self.push_subscriptions = FakeCollection("push_subscriptions", self)
        self.push_notifications_sent = FakeCollection("push_notifications_sent", self)

    async def command(self, name: str) -> dict[str, Any]:
        if name == "ping":
            if not self.ping_ok:
                raise ConnectionError("Simulated MongoDB outage")
            return {"ok": 1}
        if name == "hello":
            if self.replica_set:
                return {"ok": 1, "setName": "fake-rs", "isWritablePrimary": True}
            return {"ok": 1, "isWritablePrimary": True}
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
        REDIS_URL="",
        PUSH_ENABLED=False,
        LOG_LEVEL="WARNING",
    )


@pytest.fixture
def fake_db() -> FakeDatabase:
    return FakeDatabase(ping_ok=True)


@pytest.fixture
async def app(test_settings: Settings, fake_db: FakeDatabase):
    db_manager = FakeDatabaseManager(fake_db)
    ws_manager = ConnectionManager()
    application = create_app(
        settings_override=test_settings,
        db_manager_override=db_manager,
        ws_manager_override=ws_manager,
        start_simulator=False,
    )

    # Test-only routes to verify reusable auth/RBAC dependencies before Phase 4+ routes exist
    @application.get("/api/_test/me")
    async def test_me(current_user: UserPublic = Depends(get_current_user)):
        return current_user.model_dump()

    @application.post("/api/_test/admin-only")
    async def test_admin_only(current_user: UserPublic = Depends(require_admin)):
        return {"ok": True, "admin_id": current_user.id, "role": current_user.role}

    await db_manager.connect()
    await ensure_indexes(fake_db)
    await seed_admin_user(fake_db, test_settings)
    match_repo = MatchRepository(fake_db)
    ball_repo = BallRepository(fake_db)
    prediction_service = PredictionService(
        match_repo,
        ball_repo,
        PredictionRepository(fake_db),
        LeaderboardRepository(fake_db),
        ws_manager=ws_manager,
        client=fake_db.client,
    )
    match_service = MatchService(
        match_repo,
        ball_repo,
        ws_manager=ws_manager,
        client=fake_db.client,
        prediction_service=prediction_service,
    )
    prediction_service.bind_match_service(match_service)

    class _AllowAllMockModeration:
        provider_name = "mock_gemini"

        async def evaluate_message(self, text: str) -> ModerationDecision:
            return ModerationDecision(allowed=True, reason=None)

    moderation_service = _AllowAllMockModeration()
    chat_service = ChatService(
        match_repo,
        ChatRepository(fake_db),
        moderation_service,
        ws_manager=ws_manager,
        match_service=match_service,
        client=fake_db.client,
    )
    class _MockCommentaryProvider:
        provider_name = "mock_gemini"

        async def generate_commentary(self, delivery_facts, *, recent_lines=None) -> str:
            return f"{delivery_facts['batter']} faces {delivery_facts['bowler']} — {delivery_facts['event_type']}."

    class _MockAskProvider:
        model_name = "mock-gemini-2.5-flash"

        async def answer_question(self, question: str, match_context: dict) -> AskModelOutput:
            ci = match_context["current_innings"]
            return AskModelOutput(
                supported=True,
                answer=f"The current team has scored {ci['runs']} runs for {ci['wickets']} wickets.",
                cited_seqs=[match_context["grounded_on_seq"]] if match_context["grounded_on_seq"] else [],
            )

    class _MockInningsSummaryProvider:
        model_name = "mock-gemini-3.5-flash-lite"

        async def generate_innings_highlights(self, ctx: dict) -> list[str]:
            st = ctx["stats"]
            team = ctx["batting_team"]["name"]
            return [
                f"{team} reached {st['runs']}/{st['wickets']} in {st['overs_display']} overs.",
                f"Run rate stands at {st['run_rate']:.2f} across {st['deliveries_count']} deliveries.",
                f"Extras contributed {st['extras']} runs in innings {ctx['innings']}.",
            ]

    commentary_worker = CommentaryWorker(
        ball_repo,
        _MockCommentaryProvider(),
        ws_manager=ws_manager,
    )
    ask_service = AskService(match_repo, ball_repo, _MockAskProvider())
    innings_summary_service = InningsSummaryService(
        match_repo,
        ball_repo,
        InningsSummaryRepository(fake_db),
        _MockInningsSummaryProvider(),
    )

    class _DisabledPushProvider:
        enabled = False

        async def send(self, subscription, payload) -> None:
            pass

    push_repo = PushSubscriptionRepository(fake_db)
    push_worker = WicketPushWorker(match_repo, ball_repo, push_repo, _DisabledPushProvider())

    await match_service.ensure_demo_match()
    await prediction_service.reconcile_pending_predictions("demo")
    application.state.ball_repo = ball_repo
    application.state.match_service = match_service
    application.state.prediction_service = prediction_service
    application.state.moderation_service = moderation_service
    application.state.chat_service = chat_service
    application.state.commentary_worker = commentary_worker
    application.state.ask_service = ask_service
    application.state.innings_summary_service = innings_summary_service
    application.state.push_repo = push_repo
    application.state.push_worker = push_worker
    yield application
    await ws_manager.close_all()
    await db_manager.close()
