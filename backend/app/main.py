"""FastAPI application factory and lifespan management."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.auth import router as auth_router
from app.api.routes.chat import router as chat_router
from app.api.routes.health import router as health_router
from app.api.routes.matches import router as matches_router
from app.api.routes.predictions import router as predictions_router
from app.api.routes.ws import router as ws_router
from app.core.config import Settings, get_settings
from app.core.database import DatabaseManager, create_db_manager, ensure_indexes
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.seed import seed_admin_user
from app.repositories.ball_repository import BallRepository
from app.repositories.chat_repository import ChatRepository
from app.repositories.leaderboard_repository import LeaderboardRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.prediction_repository import PredictionRepository
from app.services.chat_service import ChatService
from app.services.match_service import MatchService
from app.services.moderation_service import GeminiModerationService
from app.services.prediction_service import PredictionService
from app.services.simulator_service import DemoSimulatorService
from app.ws.manager import ConnectionManager

logger = logging.getLogger(__name__)


def create_app(
    settings_override: Settings | None = None,
    db_manager_override: DatabaseManager | None = None,
    ws_manager_override: ConnectionManager | None = None,
    start_simulator: bool | None = None,
) -> FastAPI:
    """Construct and configure the Krikbuzz Live FastAPI application."""
    settings = settings_override if settings_override is not None else get_settings()
    configure_logging(settings.LOG_LEVEL)
    db_manager = db_manager_override if db_manager_override is not None else create_db_manager(settings)
    ws_manager = ws_manager_override if ws_manager_override is not None else ConnectionManager()
    auto_simulate = settings.SIMULATOR_ENABLED if start_simulator is None else start_simulator

    def _set_simulator_running(value: bool) -> None:
        app.state.simulator_running = value

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger.info("Starting %s in %s mode", settings.APP_NAME, settings.APP_ENV)
        db = await db_manager.connect()
        match_repo = MatchRepository(db)
        ball_repo = BallRepository(db)
        prediction_service = PredictionService(
            match_repo,
            ball_repo,
            PredictionRepository(db),
            LeaderboardRepository(db),
            ws_manager=ws_manager,
            client=db_manager.client,
        )
        match_service = MatchService(
            match_repo,
            ball_repo,
            ws_manager=ws_manager,
            client=db_manager.client,
            prediction_service=prediction_service,
        )
        prediction_service.bind_match_service(match_service)
        moderation_service = GeminiModerationService(settings)
        chat_service = ChatService(
            match_repo,
            ChatRepository(db),
            moderation_service,
            ws_manager=ws_manager,
            match_service=match_service,
            client=db_manager.client,
        )
        simulator = DemoSimulatorService(
            match_service,
            interval_seconds=settings.SIMULATOR_INTERVAL_SECONDS,
            on_status_change=_set_simulator_running,
        )
        app.state.match_service = match_service
        app.state.prediction_service = prediction_service
        app.state.moderation_service = moderation_service
        app.state.chat_service = chat_service
        app.state.simulator = simulator

        if await db_manager.ping():
            await ensure_indexes(db)
            await seed_admin_user(db, settings)
            await match_service.ensure_demo_match()
            await prediction_service.reconcile_pending_predictions("demo")
            if auto_simulate:
                await simulator.start()
        else:
            logger.warning(
                "MongoDB unreachable during startup; index creation, admin seed, demo match, and simulator were skipped."
            )
        try:
            yield
        finally:
            await simulator.stop()
            await ws_manager.close_all()
            await db_manager.close()
            logger.info("Shutdown complete for %s", settings.APP_NAME)

    app = FastAPI(
        title="Krikbuzz Live API",
        version="0.5.0",
        description="Real-time cricket match centre backend (Phase 5: Match Engine, WS, Predictions & Moderated Chat).",
        lifespan=lifespan,
    )

    app.state.settings = settings
    app.state.db_manager = db_manager
    app.state.ws_manager = ws_manager
    app.state.simulator_running = False
    app.state.match_service = None
    app.state.prediction_service = None
    app.state.moderation_service = None
    app.state.chat_service = None
    app.state.simulator = None

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)

    # Phase 2, 3, 4 & 5 routers
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(matches_router)
    app.include_router(predictions_router)
    app.include_router(chat_router)
    app.include_router(ws_router)

    return app


def __getattr__(name: str) -> FastAPI:
    """Lazily build the default ``app`` so importing ``create_app`` never fails without .env."""
    if name == "app":
        return create_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
