"""Health check endpoint."""

from datetime import datetime, timezone

from fastapi import APIRouter, Request, Response, status

from app.core.config import Settings
from app.core.database import DatabaseManager
from app.models.auth import HealthResponse, RedisHealth, SimulatorHealth

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def get_health(request: Request, response: Response) -> HealthResponse:
    """Return service, database connectivity, Redis Pub/Sub, and simulator status."""
    settings: Settings = request.app.state.settings
    db_manager: DatabaseManager = request.app.state.db_manager

    db_connected = await db_manager.ping()
    if not db_connected:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    event_bus = getattr(request.app.state, "event_bus", None)
    redis_health = (
        RedisHealth(
            enabled=bool(event_bus.enabled),
            connected=bool(event_bus.connected),
            instance_id=str(event_bus.instance_id),
        )
        if event_bus is not None
        else None
    )

    simulator_running = bool(getattr(request.app.state, "simulator_running", False))

    return HealthResponse(
        status="ok" if db_connected else "degraded",
        service=settings.APP_NAME,
        database="connected" if db_connected else "disconnected",
        redis=redis_health,
        simulator=SimulatorHealth(
            enabled=settings.SIMULATOR_ENABLED,
            running=simulator_running,
            match_id="demo",
            interval_seconds=settings.SIMULATOR_INTERVAL_SECONDS,
        ),
        timestamp=datetime.now(timezone.utc),
    )
