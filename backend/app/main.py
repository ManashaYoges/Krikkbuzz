"""FastAPI application factory and lifespan management."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request as StarletteRequest
from starlette.responses import Response as StarletteResponse

from app.api.routes.ai import router as ai_router
from app.api.routes.auth import router as auth_router
from app.api.routes.chat import router as chat_router
from app.api.routes.health import router as health_router
from app.api.routes.matches import router as matches_router
from app.api.routes.predictions import router as predictions_router
from app.api.routes.push import router as push_router
from app.api.routes.ws import router as ws_router
from app.core.config import Settings, get_settings
from app.core.database import DatabaseManager, create_db_manager, ensure_indexes
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.seed import seed_admin_user
from app.repositories.ball_repository import BallRepository
from app.repositories.chat_repository import ChatRepository
from app.repositories.innings_summary_repository import InningsSummaryRepository
from app.repositories.leaderboard_repository import LeaderboardRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.prediction_repository import PredictionRepository
from app.repositories.push_repository import PushSubscriptionRepository
from app.services.ai_service import (
    GeminiAskService,
    GeminiCommentaryService,
    GeminiInningsSummaryService,
)
from app.services.ask_service import AskService
from app.services.chat_service import ChatService
from app.services.commentary_worker import CommentaryWorker
from app.services.innings_summary_service import InningsSummaryService
from app.services.match_service import MatchService
from app.services.moderation_service import GeminiModerationService
from app.services.prediction_service import PredictionService
from app.services.push_service import PyWebPushProvider
from app.services.push_worker import WicketPushWorker
from app.services.simulator_service import DemoSimulatorService
from app.ws.manager import ConnectionManager
from app.ws.redis_bus import RedisEventBus

logger = logging.getLogger(__name__)


def create_app(
    settings_override: Settings | None = None,
    db_manager_override: DatabaseManager | None = None,
    ws_manager_override: ConnectionManager | None = None,
    event_bus_override: RedisEventBus | None = None,
    start_simulator: bool | None = None,
) -> FastAPI:
    """Construct and configure the Krikbuzz Live FastAPI application."""
    settings = settings_override if settings_override is not None else get_settings()
    configure_logging(settings.LOG_LEVEL)
    db_manager = db_manager_override if db_manager_override is not None else create_db_manager(settings)
    ws_manager = ws_manager_override if ws_manager_override is not None else ConnectionManager()
    event_bus = (
        event_bus_override
        if event_bus_override is not None
        else RedisEventBus(
            redis_url=settings.REDIS_URL,
            channel_prefix=settings.REDIS_CHANNEL_PREFIX,
            instance_id=settings.INSTANCE_ID,
            connect_timeout_seconds=settings.REDIS_CONNECT_TIMEOUT_SECONDS,
            socket_timeout_seconds=settings.REDIS_SOCKET_TIMEOUT_SECONDS,
            reconnect_min_seconds=settings.REDIS_RECONNECT_MIN_SECONDS,
            reconnect_max_seconds=settings.REDIS_RECONNECT_MAX_SECONDS,
        )
    )
    ws_manager.bind_event_bus(event_bus)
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
        commentary_provider = GeminiCommentaryService(settings)
        commentary_worker = CommentaryWorker(
            ball_repo,
            commentary_provider,
            ws_manager=ws_manager,
            max_queue_size=settings.COMMENTARY_QUEUE_MAXSIZE,
        )
        ask_provider = GeminiAskService(settings)
        ask_service = AskService(match_repo, ball_repo, ask_provider)
        innings_summary_provider = GeminiInningsSummaryService(settings)
        innings_summary_service = InningsSummaryService(
            match_repo,
            ball_repo,
            InningsSummaryRepository(db),
            innings_summary_provider,
        )
        push_repo = PushSubscriptionRepository(db)
        push_provider = PyWebPushProvider(settings)
        push_worker = WicketPushWorker(
            match_repo,
            ball_repo,
            push_repo,
            push_provider,
            max_queue_size=settings.PUSH_QUEUE_MAXSIZE,
        )

        def _on_ball_persisted(match_id: str, seq: int) -> None:
            if settings.COMMENTARY_ENABLED:
                commentary_worker.enqueue(match_id, seq)
            if push_worker.enabled:
                push_worker.enqueue_ball(match_id, seq)

        match_service = MatchService(
            match_repo,
            ball_repo,
            ws_manager=ws_manager,
            client=db_manager.client,
            prediction_service=prediction_service,
            on_ball_persisted=_on_ball_persisted,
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
        app.state.ball_repo = ball_repo
        app.state.match_service = match_service
        app.state.prediction_service = prediction_service
        app.state.moderation_service = moderation_service
        app.state.chat_service = chat_service
        app.state.commentary_worker = commentary_worker
        app.state.ask_service = ask_service
        app.state.innings_summary_service = innings_summary_service
        app.state.push_repo = push_repo
        app.state.push_worker = push_worker
        app.state.simulator = simulator

        if await db_manager.ping():
            await ensure_indexes(db)
            await seed_admin_user(db, settings)
            await match_service.ensure_demo_match()
            await prediction_service.reconcile_pending_predictions("demo")
            if event_bus.enabled:
                await event_bus.start()
            if settings.COMMENTARY_ENABLED:
                await commentary_worker.start()
                await commentary_worker.recover_pending_commentary("demo")
            if push_worker.enabled:
                await push_worker.start()
            if auto_simulate:
                await simulator.start()
        else:
            if event_bus.enabled:
                await event_bus.start()
            logger.warning(
                "MongoDB unreachable during startup; index creation, admin seed, demo match, and simulator were skipped."
            )
        try:
            yield
        finally:
            await simulator.stop()
            await commentary_worker.stop()
            await push_worker.stop()
            await event_bus.stop()
            await ws_manager.close_all()
            await db_manager.close()
            logger.info("Shutdown complete for %s", settings.APP_NAME)

    app = FastAPI(
        title="Krikbuzz Live API",
        version="0.6.0",
        description="Real-time cricket match centre backend (Phase 6: Live WS, Predictions, Chat, AI Commentary & Ask the Match).",
        lifespan=lifespan,
    )

    app.state.settings = settings
    app.state.db_manager = db_manager
    app.state.ws_manager = ws_manager
    app.state.event_bus = event_bus
    app.state.simulator_running = False
    app.state.ball_repo = None
    app.state.match_service = None
    app.state.prediction_service = None
    app.state.moderation_service = None
    app.state.chat_service = None
    app.state.commentary_worker = None
    app.state.ask_service = None
    app.state.innings_summary_service = None
    app.state.push_repo = None
    app.state.push_worker = None
    app.state.simulator = None
    app.state.signup_limiter = SlidingWindowRateLimiter(
        max_requests=settings.AUTH_SIGNUP_RATE_LIMIT,
        window_seconds=settings.AUTH_SIGNUP_WINDOW_SECONDS,
        code="AUTH_RATE_LIMITED",
        detail="Too many signup attempts. Please wait and try again.",
    )
    app.state.login_limiter = SlidingWindowRateLimiter(
        max_requests=settings.AUTH_LOGIN_RATE_LIMIT,
        window_seconds=settings.AUTH_LOGIN_WINDOW_SECONDS,
        code="AUTH_RATE_LIMITED",
        detail="Too many login attempts. Please wait and try again.",
    )
    app.state.ask_limiter = SlidingWindowRateLimiter(
        max_requests=settings.ASK_RATE_LIMIT,
        window_seconds=settings.ASK_RATE_WINDOW_SECONDS,
        code="ASK_RATE_LIMITED",
        detail="Too many Ask the Match questions. Please wait before asking again.",
    )

    class SecurityHeadersMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: StarletteRequest, call_next):  # type: ignore[override]
            response: StarletteResponse = await call_next(request)
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("X-Frame-Options", "DENY")
            response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
            response.headers.setdefault("X-XSS-Protection", "0")
            if not request.url.path.startswith(("/docs", "/redoc", "/openapi.json")):
                response.headers.setdefault(
                    "Content-Security-Policy",
                    "default-src 'none'; frame-ancestors 'none'",
                )
            return response

    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept"],
        expose_headers=["Retry-After"],
    )

    register_exception_handlers(app)

    # Phase 2, 3, 4, 5 & 6 routers
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(matches_router)
    app.include_router(predictions_router)
    app.include_router(chat_router)
    app.include_router(ai_router)
    app.include_router(push_router)
    app.include_router(ws_router)

    return app


def __getattr__(name: str) -> FastAPI:
    """Lazily build the default ``app`` so importing ``create_app`` never fails without .env."""
    if name == "app":
        return create_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
