"""FastAPI application factory and lifespan management."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.auth import router as auth_router
from app.api.routes.health import router as health_router
from app.core.config import Settings, get_settings
from app.core.database import DatabaseManager, create_db_manager, ensure_indexes
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.seed import seed_admin_user

logger = logging.getLogger(__name__)


def create_app(
    settings_override: Settings | None = None,
    db_manager_override: DatabaseManager | None = None,
) -> FastAPI:
    """Construct and configure the Krikbuzz Live FastAPI application."""
    settings = settings_override if settings_override is not None else get_settings()
    configure_logging(settings.LOG_LEVEL)
    db_manager = db_manager_override if db_manager_override is not None else create_db_manager(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger.info("Starting %s in %s mode", settings.APP_NAME, settings.APP_ENV)
        db = await db_manager.connect()
        if await db_manager.ping():
            await ensure_indexes(db)
            await seed_admin_user(db, settings)
        else:
            logger.warning(
                "MongoDB unreachable during startup; index creation and admin seed were skipped."
            )
        yield
        await db_manager.close()
        logger.info("Shutdown complete for %s", settings.APP_NAME)

    app = FastAPI(
        title="Krikbuzz Live API",
        version="0.2.0",
        description="Real-time cricket match centre backend (Phase 2: Core, MongoDB, Auth).",
        lifespan=lifespan,
    )

    app.state.settings = settings
    app.state.db_manager = db_manager
    app.state.simulator_running = False

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)

    # Phase 2 routers
    app.include_router(health_router)
    app.include_router(auth_router)

    return app


def __getattr__(name: str) -> FastAPI:
    """Lazily build the default ``app`` so importing ``create_app`` never fails without .env."""
    if name == "app":
        return create_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
