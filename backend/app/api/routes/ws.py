"""Native FastAPI WebSocket endpoint with post-connect auth and zero-gap replay."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.security import decode_access_token
from app.repositories.user_repository import UserRepository
from app.services.cricket_rules import build_scoreboard_snapshot
from app.services.match_service import MatchService
from app.ws.manager import MAX_REPLAY_BATCH_SIZE, ConnectionManager, build_ws_event

logger = logging.getLogger(__name__)

router = APIRouter(tags=["websocket"])


def _parse_since(raw_since: str | None) -> int | None:
    if raw_since is None or raw_since == "":
        return 0
    try:
        value = int(raw_since)
    except ValueError:
        return None
    if value < 0:
        return None
    return value


async def _authenticate_ws_post_connect(
    websocket: WebSocket,
    settings: Settings,
) -> str | None:
    """Authenticate a newly accepted WebSocket via its first JSON message.

    Expects ``{"type": "auth", "token": "<jwt>"}`` within ``WS_AUTH_TIMEOUT_SECONDS``.
    Verifies HS256 signature/expiry AND confirms the user still exists in MongoDB.
    Never logs token strings or raw auth frame payloads.
    """
    try:
        auth_frame: Any = await asyncio.wait_for(
            websocket.receive_json(),
            timeout=settings.WS_AUTH_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        await websocket.close(code=4401, reason="Authentication timeout")
        return None
    except WebSocketDisconnect:
        return None
    except Exception:
        await websocket.close(code=4401, reason="Invalid authentication frame")
        return None

    if not isinstance(auth_frame, dict) or auth_frame.get("type") != "auth":
        await websocket.close(code=4401, reason="Authentication required")
        return None

    raw_token = auth_frame.get("token")
    if not isinstance(raw_token, str) or not raw_token.strip():
        await websocket.close(code=4401, reason="Authentication token missing")
        return None

    try:
        payload = decode_access_token(raw_token.strip(), settings)
    except AppError:
        await websocket.close(code=4401, reason="Invalid or expired authentication token")
        return None

    user_id = str(payload.get("sub", "")).strip()
    if not user_id:
        await websocket.close(code=4401, reason="Invalid authentication token")
        return None

    db = websocket.app.state.db_manager.db
    if db is None:
        await websocket.close(code=1011, reason="Database unavailable")
        return None

    user_doc = await UserRepository(db).find_by_id(user_id)
    if user_doc is None:
        await websocket.close(code=4401, reason="User account not found")
        return None

    return str(user_doc["_id"])


@router.websocket("/ws")
async def match_websocket(websocket: WebSocket) -> None:
    """Stream live deliveries after post-connect JWT auth with zero-gap replay."""
    params = websocket.query_params

    # Strictly forbid bearer tokens in URL query strings so they never leak into logs.
    if "token" in params or "access_token" in params:
        await websocket.close(
            code=1008,
            reason="Query string tokens are forbidden; authenticate via first WebSocket message",
        )
        return

    match_id = (params.get("matchId") or "").strip()
    if not match_id:
        await websocket.close(code=1008, reason="Missing required query parameter: matchId")
        return

    since = _parse_since(params.get("since"))
    if since is None:
        await websocket.close(
            code=1008,
            reason="Invalid query parameter: since must be a non-negative integer",
        )
        return

    settings: Settings = websocket.app.state.settings
    match_service: MatchService = websocket.app.state.match_service
    ws_manager: ConnectionManager = websocket.app.state.ws_manager

    existing_match = await match_service.get_match_doc(match_id)
    if existing_match is None:
        await websocket.close(code=4404, reason="Match not found")
        return

    await websocket.accept()

    # Authenticate BEFORE registering in any room or emitting any match/replay data.
    user_id = await _authenticate_ws_post_connect(websocket, settings)
    if user_id is None:
        return

    # Step 1: Register in 'replaying' mode BEFORE querying MongoDB so live balls are buffered.
    conn = await ws_manager.register(websocket, match_id, user_id=user_id)
    heartbeat_task: asyncio.Task[None] | None = None

    try:
        match_doc, replay_balls, resync_required, oldest_seq = await match_service.get_replay_balls(
            match_id,
            since=since,
            max_batch=MAX_REPLAY_BATCH_SIZE,
        )
        if match_doc is None:
            await websocket.close(code=4404, reason="Match not found")
            return

        latest_seq = int(match_doc.get("last_seq", 0))
        await ws_manager.enqueue_replay(
            conn,
            build_ws_event(
                event_type="sync_start",
                match_id=match_id,
                seq=latest_seq,
                replayed=False,
                data={
                    "since": since,
                    "latest_seq": latest_seq,
                    "cycle": int(match_doc.get("cycle", 1)),
                    "innings": int(match_doc.get("innings", 1)),
                    "teams": match_doc["teams"],
                    "scoreboard": build_scoreboard_snapshot(match_doc["scoreboard"]),
                    "previous_innings": match_doc.get("previous_innings"),
                    "resync_required": resync_required,
                    "oldest_replayed_seq": oldest_seq,
                    "replayed_count": len(replay_balls),
                },
            ),
        )

        if resync_required:
            await ws_manager.enqueue_replay(
                conn,
                build_ws_event(
                    event_type="error",
                    match_id=match_id,
                    seq=latest_seq,
                    replayed=False,
                    data={
                        "code": "RESYNC_REQUIRED",
                        "message": f"Gap exceeded {MAX_REPLAY_BATCH_SIZE} balls; replayed latest {len(replay_balls)} balls.",
                        "oldest_replayed_seq": oldest_seq,
                    },
                ),
            )

        # Step 2: Enqueue missed persisted balls in ascending sequence order (deduped).
        sent_ball_seqs: set[int] = set()
        highest_sent_seq = since
        for ball in replay_balls:
            ball_seq = int(ball["seq"])
            if ball_seq <= since or ball_seq in sent_ball_seqs:
                continue
            sent_ball_seqs.add(ball_seq)
            highest_sent_seq = max(highest_sent_seq, ball_seq)
            ok = await ws_manager.enqueue_replay(
                conn,
                build_ws_event(
                    event_type="ball",
                    match_id=match_id,
                    seq=ball_seq,
                    replayed=True,
                    data=ball,
                ),
            )
            if not ok:
                return

        # Drain queued historical frames before flushing replay_buffer into outbound.
        if not await ws_manager.wait_for_outbound_drain(conn):
            return

        # Step 3: Flush buffered live deliveries (deduplicated) and switch to live mode.
        await ws_manager.flush_and_go_live(
            conn,
            sent_ball_seqs=sent_ball_seqs,
            highest_sent_seq=highest_sent_seq,
            since=since,
        )

        # Step 4: Start heartbeat task and keep socket alive processing client pong frames.
        async def _heartbeat() -> None:
            interval = ws_manager.heartbeat_interval_seconds
            timeout = ws_manager.heartbeat_timeout_seconds
            while not conn.closed and not conn.evicted:
                await asyncio.sleep(interval)
                if conn.closed or conn.evicted:
                    break
                if time.monotonic() - conn.last_pong_at > timeout:
                    try:
                        await websocket.close(code=4408, reason="Heartbeat timeout")
                    except Exception:
                        pass
                    break
                ws_manager.enqueue_direct(
                    conn,
                    build_ws_event(
                        event_type="ping",
                        match_id=match_id,
                        seq=None,
                        replayed=False,
                        data={},
                    ),
                )

        heartbeat_task = asyncio.create_task(_heartbeat())

        while not conn.closed and not conn.evicted:
            message: Any = await websocket.receive_json()
            if isinstance(message, dict) and message.get("type") == "pong":
                conn.last_pong_at = time.monotonic()
    except WebSocketDisconnect:
        logger.debug("WebSocket client disconnected from match '%s'", match_id)
    except ValueError:
        logger.debug("Malformed WebSocket JSON received for match '%s'", match_id)
        try:
            await websocket.close(code=1003, reason="Invalid JSON message")
        except Exception:
            pass
    except Exception as exc:
        logger.warning(
            "WebSocket session error for match '%s': %s",
            match_id,
            type(exc).__name__,
        )
    finally:
        if heartbeat_task is not None and not heartbeat_task.done():
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except (asyncio.CancelledError, Exception):
                pass
        await ws_manager.unregister(conn)
