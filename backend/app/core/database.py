"""MongoDB connection lifecycle, index creation, and FastAPI dependency."""

import logging
from typing import Any

from fastapi import Request
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pymongo import ASCENDING, DESCENDING

from app.core.config import Settings

logger = logging.getLogger(__name__)


class DatabaseManager:
    """Owns the Motor client and database reference for an app instance."""

    def __init__(self, uri: str, db_name: str) -> None:
        self._uri = uri
        self._db_name = db_name
        self.client: AsyncIOMotorClient | None = None
        self.db: AsyncIOMotorDatabase | None = None

    async def connect(self) -> AsyncIOMotorDatabase:
        """Create Motor client, verify connectivity, and select database."""
        self.client = AsyncIOMotorClient(
            self._uri,
            serverSelectionTimeoutMS=5000,
            uuidRepresentation="standard",
        )
        self.db = self.client[self._db_name]
        logger.info("Initialized MongoDB client for database '%s'", self._db_name)
        return self.db

    async def close(self) -> None:
        """Close the Motor client if initialized."""
        if self.client is not None:
            self.client.close()
            logger.info("Closed MongoDB client connection")
        self.client = None
        self.db = None

    async def ping(self) -> bool:
        """Return True if MongoDB responds to ping, False otherwise."""
        if self.db is None:
            return False
        try:
            await self.db.command("ping")
            return True
        except Exception as exc:
            logger.warning("MongoDB ping failed: %s", exc)
            return False


async def ensure_indexes(db: Any) -> None:
    """Create all indexes defined in DATABASE_SCHEMA.md idempotently."""
    # users
    await db.users.create_index(
        [("email_normalized", ASCENDING)],
        unique=True,
        name="uq_users_email_normalized",
    )

    # matches
    await db.matches.create_index(
        [("status", ASCENDING), ("updated_at", DESCENDING)],
        name="idx_matches_status_updated",
    )

    # balls
    await db.balls.create_index(
        [("match_id", ASCENDING), ("seq", ASCENDING)],
        unique=True,
        name="uq_balls_match_seq",
    )
    await db.balls.create_index(
        [("match_id", ASCENDING), ("cycle", ASCENDING), ("over", ASCENDING), ("seq", ASCENDING)],
        name="idx_balls_match_cycle_over_seq",
    )
    await db.balls.create_index(
        [("match_id", ASCENDING), ("created_at", DESCENDING)],
        name="idx_balls_match_created",
    )
    await db.balls.create_index(
        [("match_id", ASCENDING), ("commentary_status", ASCENDING), ("seq", ASCENDING)],
        name="idx_balls_match_commentary_status",
    )

    # predictions
    await db.predictions.create_index(
        [
            ("match_id", ASCENDING),
            ("cycle", ASCENDING),
            ("innings", ASCENDING),
            ("over", ASCENDING),
            ("user_id", ASCENDING),
        ],
        unique=True,
        name="uq_predictions_match_cycle_innings_over_user",
    )
    await db.predictions.create_index(
        [
            ("match_id", ASCENDING),
            ("cycle", ASCENDING),
            ("innings", ASCENDING),
            ("over", ASCENDING),
            ("status", ASCENDING),
        ],
        name="idx_predictions_settlement_v2",
    )
    await db.predictions.create_index(
        [("match_id", ASCENDING), ("user_id", ASCENDING), ("created_at", DESCENDING)],
        name="idx_predictions_user_history",
    )

    # leaderboard
    await db.leaderboard.create_index(
        [("match_id", ASCENDING), ("user_id", ASCENDING)],
        unique=True,
        name="uq_leaderboard_match_user",
    )
    await db.leaderboard.create_index(
        [
            ("match_id", ASCENDING),
            ("total_points", DESCENDING),
            ("correct_predictions", DESCENDING),
            ("partial_predictions", DESCENDING),
            ("total_predictions", ASCENDING),
            ("updated_at", ASCENDING),
        ],
        name="idx_leaderboard_ranking_v2",
    )

    # chat_messages
    await db.chat_messages.create_index(
        [("match_id", ASCENDING), ("created_at", DESCENDING)],
        name="idx_chat_match_created",
    )
    await db.chat_messages.create_index(
        [("match_id", ASCENDING), ("user_id", ASCENDING), ("created_at", DESCENDING)],
        name="idx_chat_match_user_created",
    )

    # innings_summaries (G2 cached AI innings highlights)
    await db.innings_summaries.create_index(
        [("match_id", ASCENDING), ("cycle", ASCENDING), ("innings", ASCENDING)],
        unique=True,
        name="uq_innings_summaries_match_cycle_innings",
    )

    # push_subscriptions & push_notifications_sent (B1 wicket Web Push)
    await db.push_subscriptions.create_index(
        [("endpoint", ASCENDING)],
        unique=True,
        name="uq_push_subscriptions_endpoint",
    )
    await db.push_subscriptions.create_index(
        [("user_id", ASCENDING)],
        name="idx_push_subscriptions_user",
    )
    await db.push_subscriptions.create_index(
        [("match_id", ASCENDING)],
        name="idx_push_subscriptions_match",
    )
    await db.push_notifications_sent.create_index(
        [("event_id", ASCENDING)],
        unique=True,
        name="uq_push_notifications_event_id",
    )

    logger.info("MongoDB indexes ensured across all 9 collections")


def create_db_manager(settings: Settings) -> DatabaseManager:
    """Factory helper constructing a DatabaseManager from Settings."""
    return DatabaseManager(uri=settings.MONGODB_URI, db_name=settings.MONGODB_DB_NAME)


async def get_db(request: Request) -> Any:
    """FastAPI dependency returning the active database instance."""
    db_manager: DatabaseManager = request.app.state.db_manager
    if db_manager.db is None:
        raise RuntimeError("Database is not initialized.")
    return db_manager.db
