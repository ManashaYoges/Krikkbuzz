"""Idempotent database seed utilities (admin account bootstrap)."""

import logging
from typing import Any

from app.core.config import Settings
from app.core.security import hash_password
from app.repositories.user_repository import DuplicateEmailError, UserRepository

logger = logging.getLogger(__name__)


async def seed_admin_user(db: Any, settings: Settings) -> bool:
    """Create the configured initial admin account if missing.

    Returns True if a new admin account was created, False otherwise.
    Never logs passwords or overwrites an existing account.
    """
    email = settings.SEED_ADMIN_EMAIL
    password = settings.SEED_ADMIN_PASSWORD

    if not email or not password:
        logger.info("Admin seed skipped (SEED_ADMIN_EMAIL / SEED_ADMIN_PASSWORD not set)")
        return False

    repo = UserRepository(db)
    existing = await repo.find_by_email(email)
    if existing is not None:
        logger.info("Admin seed skipped (account already exists with role=%s)", existing.get("role"))
        return False

    password_hash = hash_password(password)
    try:
        user_doc = await repo.create_user(
            email=email,
            username="KrikbuzzAdmin",
            password_hash=password_hash,
            role="admin",
        )
    except DuplicateEmailError:
        logger.info("Admin seed skipped (duplicate email race)")
        return False

    logger.info("Seeded initial admin account user_id=%s", user_doc["_id"])
    return True
