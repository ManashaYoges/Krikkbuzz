"""Stage 0 security remediation tests.

Covers JWT rotation, post-connect WebSocket authentication, MongoDB user checks,
log redaction, endpoint rate limits, production CORS validation, fail-closed
moderation enforcement, security headers, and admin RBAC.
"""

from __future__ import annotations

import logging

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from starlette.websockets import WebSocketDisconnect

from app.core.config import Settings
from app.core.logging import SensitiveDataFilter, redact_sensitive_text
from app.core.security import create_access_token
from app.main import create_app
from app.models.chat import ModerationDecision
from app.services.moderation_service import ModerationUnavailableError
from app.ws.manager import ConnectionManager
from tests.conftest import (
    TEST_ADMIN_EMAIL,
    TEST_ADMIN_PASSWORD,
    TEST_JWT_SECRET,
    FakeDatabase,
    FakeDatabaseManager,
)

ROTATED_JWT_SECRET = "rotated-new-secret-key-with-plenty-of-entropy-987654321"


def _make_app(fake_db: FakeDatabase, **settings_overrides):
    defaults = dict(
        APP_ENV="test",
        JWT_SECRET_KEY=TEST_JWT_SECRET,
        JWT_ALGORITHM="HS256",
        JWT_EXPIRE_MINUTES=60,
        SEED_ADMIN_EMAIL=TEST_ADMIN_EMAIL,
        SEED_ADMIN_PASSWORD=TEST_ADMIN_PASSWORD,
        SIMULATOR_ENABLED=False,
        REDIS_URL="",
        LOG_LEVEL="WARNING",
        WS_AUTH_TIMEOUT_SECONDS=0.25,
    )
    defaults.update(settings_overrides)
    settings = Settings(**defaults)
    app = create_app(
        settings_override=settings,
        db_manager_override=FakeDatabaseManager(fake_db),
        ws_manager_override=ConnectionManager(),
        start_simulator=False,
    )
    return app, settings


def _signup(client: TestClient, email: str = "fan@example.com", name: str = "Fan One") -> dict:
    resp = client.post(
        "/api/auth/signup",
        json={"email": email, "name": name, "password": "StrongPassword!123"},
    )
    assert resp.status_code == 201
    return resp.json()


def test_jwt_rotation_invalidates_old_tokens_and_fresh_login_works() -> None:
    fake_db = FakeDatabase(ping_ok=True)
    old_app, old_settings = _make_app(fake_db, JWT_SECRET_KEY=TEST_JWT_SECRET)

    with TestClient(old_app) as old_client:
        auth = _signup(old_client, "rotate@example.com", "Rotate Fan")
        old_token = auth["access_token"]
        # Works under old secret.
        r_ok = old_client.post(
            "/api/matches/demo/ask",
            json={"question": "How many runs?"},
            headers={"Authorization": f"Bearer {old_token}"},
        )
        # 503 means auth passed (only AI key is absent).
        assert r_ok.status_code != 401

    # Restart app with rotated JWT secret against same DB.
    new_app, _ = _make_app(fake_db, JWT_SECRET_KEY=ROTATED_JWT_SECRET)
    with TestClient(new_app) as new_client:
        # Old token MUST be rejected everywhere (REST + WS).
        r_old_rest = new_client.post(
            "/api/matches/demo/ask",
            json={"question": "How many runs?"},
            headers={"Authorization": f"Bearer {old_token}"},
        )
        assert r_old_rest.status_code == 401

        with pytest.raises(WebSocketDisconnect) as exc:
            with new_client.websocket_connect("/ws?matchId=demo&since=0") as ws:
                ws.send_json({"type": "auth", "token": old_token})
                ws.receive_json()
        assert exc.value.code == 4401

        # Fresh login succeeds and works on WS.
        login = new_client.post(
            "/api/auth/login",
            json={"email": "rotate@example.com", "password": "StrongPassword!123"},
        )
        assert login.status_code == 200
        new_token = login.json()["access_token"]
        assert new_token != old_token

        with new_client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            ws.send_json({"type": "auth", "token": new_token})
            first = ws.receive_json()
            assert first["type"] == "sync_start"


def test_ws_rejects_query_tokens_unauthenticated_and_deleted_users() -> None:
    fake_db = FakeDatabase(ping_ok=True)
    app, settings = _make_app(fake_db)

    with TestClient(app) as client:
        auth = _signup(client, "wssec@example.com", "WS User")
        valid_token = auth["access_token"]

        # 1. Token in query string rejected before accept.
        for param in ("token", "access_token"):
            with pytest.raises(WebSocketDisconnect) as exc:
                with client.websocket_connect(f"/ws?matchId=demo&since=0&{param}={valid_token}"):
                    pass
            assert exc.value.code == 1008

        # 2. No auth frame -> timeout closes 4401 with zero app frames emitted.
        with pytest.raises(WebSocketDisconnect) as exc_timeout:
            with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
                ws.receive_json()
        assert exc_timeout.value.code == 4401

        # 3. Wrong first frame type -> closes 4401.
        with pytest.raises(WebSocketDisconnect) as exc_wrong:
            with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
                ws.send_json({"type": "pong"})
                ws.receive_json()
        assert exc_wrong.value.code == 4401

        # 4. Missing token field -> closes 4401.
        with pytest.raises(WebSocketDisconnect) as exc_empty:
            with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
                ws.send_json({"type": "auth", "token": ""})
                ws.receive_json()
        assert exc_empty.value.code == 4401

        # 5. Validly signed token for a user that does NOT exist in MongoDB -> closes 4401.
        ghost_token, _ = create_access_token(
            user_id="64aaaaaaaaaaaaaaaaaaaaaa",
            email="ghost@example.com",
            username="Ghost",
            role="fan",
            settings=settings,
        )
        with pytest.raises(WebSocketDisconnect) as exc_ghost:
            with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
                ws.send_json({"type": "auth", "token": ghost_token})
                ws.receive_json()
        assert exc_ghost.value.code == 4401

        # 6. No leaked data when simulating while an unauthenticated socket waits.
        admin_login = client.post(
            "/api/auth/login",
            json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
        )
        admin_token = admin_login.json()["access_token"]
        with pytest.raises(WebSocketDisconnect) as exc_no_leak:
            with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
                client.post(
                    "/api/matches/demo/simulate",
                    json={"event_type": "six"},
                    headers={"Authorization": f"Bearer {admin_token}"},
                )
                # Socket never authenticated, so must NOT receive the live ball.
                ws.receive_json()
        assert exc_no_leak.value.code == 4401


def test_auth_and_ask_rate_limiting() -> None:
    fake_db = FakeDatabase(ping_ok=True)
    app, _ = _make_app(
        fake_db,
        AUTH_SIGNUP_RATE_LIMIT=2,
        AUTH_SIGNUP_WINDOW_SECONDS=60.0,
        AUTH_LOGIN_RATE_LIMIT=2,
        AUTH_LOGIN_WINDOW_SECONDS=60.0,
        ASK_RATE_LIMIT=2,
        ASK_RATE_WINDOW_SECONDS=60.0,
    )

    with TestClient(app) as client:
        # Signup limit: 2 allowed, 3rd returns 429 + Retry-After.
        assert client.post(
            "/api/auth/signup",
            json={"email": "s1@example.com", "name": "User One", "password": "StrongPassword!123"},
        ).status_code == 201
        r2 = client.post(
            "/api/auth/signup",
            json={"email": "s2@example.com", "name": "User Two", "password": "StrongPassword!123"},
        )
        assert r2.status_code == 201
        token = r2.json()["access_token"]

        r3 = client.post(
            "/api/auth/signup",
            json={"email": "s3@example.com", "name": "User Three", "password": "StrongPassword!123"},
        )
        assert r3.status_code == 429
        assert "Retry-After" in r3.headers
        assert r3.json()["code"] == "AUTH_RATE_LIMITED"

        # Login limit: 2 allowed, 3rd returns 429.
        assert client.post(
            "/api/auth/login",
            json={"email": "s1@example.com", "password": "WrongPassword!"},
        ).status_code == 401
        assert client.post(
            "/api/auth/login",
            json={"email": "s1@example.com", "password": "WrongPassword!"},
        ).status_code == 401
        rl = client.post(
            "/api/auth/login",
            json={"email": "s1@example.com", "password": "StrongPassword!123"},
        )
        assert rl.status_code == 429
        assert "Retry-After" in rl.headers

        # Ask limit: 2 allowed (503 since no live key), 3rd returns 429.
        headers = {"Authorization": f"Bearer {token}"}
        assert client.post("/api/matches/demo/ask", json={"question": "Score?"}, headers=headers).status_code in (200, 503)
        assert client.post("/api/matches/demo/ask", json={"question": "Wickets?"}, headers=headers).status_code in (200, 503)
        ra = client.post("/api/matches/demo/ask", json={"question": "Run rate?"}, headers=headers)
        assert ra.status_code == 429
        assert "Retry-After" in ra.headers
        assert ra.json()["code"] == "ASK_RATE_LIMITED"


def test_production_cors_and_fail_closed_moderation_config() -> None:
    # Rejects wildcard, http://, localhost, and empty CORS in production.
    for bad_origins in (
        "",
        "*",
        "https://*.example.com",
        "http://krikbuzz.example.com",
        "https://localhost:5173",
        "https://127.0.0.1:5173",
    ):
        with pytest.raises(ValidationError):
            Settings(
                APP_ENV="production",
                JWT_SECRET_KEY=TEST_JWT_SECRET,
                CORS_ORIGINS=bad_origins,
            )

    # Accepts valid HTTPS origin(s) in production.
    prod = Settings(
        APP_ENV="production",
        JWT_SECRET_KEY=TEST_JWT_SECRET,
        CORS_ORIGINS="https://krikbuzz.example.com,https://app.krikbuzz.example.com",
    )
    assert prod.cors_origins_list == [
        "https://krikbuzz.example.com",
        "https://app.krikbuzz.example.com",
    ]

    # Rejects MODERATION_FAIL_CLOSED=false.
    with pytest.raises(ValidationError):
        Settings(
            JWT_SECRET_KEY=TEST_JWT_SECRET,
            MODERATION_FAIL_CLOSED=False,  # type: ignore[arg-type]
        )


def test_sensitive_data_log_redaction_filter() -> None:
    fake_jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcDEF123456_-"
    raw = f'GET /ws?matchId=demo&token={fake_jwt} Authorization: Bearer {fake_jwt}'
    masked = redact_sensitive_text(raw)
    assert fake_jwt not in masked
    assert "token=[REDACTED]" in masked
    assert "Authorization: [REDACTED]" in masked

    # Simulates Uvicorn access logger passing request target inside record.args.
    filt = SensitiveDataFilter()
    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:1234", "GET", f"/ws?matchId=demo&access_token={fake_jwt}", "1.1", 101),
        exc_info=None,
    )
    assert filt.filter(record) is True
    assert fake_jwt not in str(record.args)
    assert "access_token=[REDACTED]" in str(record.args)


def test_chat_moderation_fails_closed_admin_rbac_and_security_headers() -> None:
    fake_db = FakeDatabase(ping_ok=True)
    app, _ = _make_app(fake_db)

    class _UnavailableModeration:
        provider_name = "gemini"

        async def evaluate_message(self, text: str) -> ModerationDecision:
            raise ModerationUnavailableError("upstream down")

    with TestClient(app) as client:
        app.state.chat_service._moderation = _UnavailableModeration()

        fan = _signup(client, "rbacfan@example.com", "RBAC Fan")
        fan_headers = {"Authorization": f"Bearer {fan['access_token']}"}

        # Security headers returned on API responses.
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.headers.get("X-Content-Type-Options") == "nosniff"
        assert health.headers.get("X-Frame-Options") == "DENY"
        assert "default-src 'none'" in health.headers.get("Content-Security-Policy", "")

        # Chat moderation fails closed with HTTP 503.
        chat = client.post("/api/matches/demo/chat", json={"text": "Hello!"}, headers=fan_headers)
        assert chat.status_code == 503
        assert chat.json()["code"] == "CHAT_MODERATION_UNAVAILABLE"

        # Admin RBAC strictly enforced.
        assert client.post("/api/matches/demo/simulate", json={}).status_code == 401
        assert client.post("/api/matches/demo/simulate", json={}, headers=fan_headers).status_code == 403
        admin_login = client.post(
            "/api/auth/login",
            json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
        )
        admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}
        assert client.post("/api/matches/demo/simulate", json={"event_type": "dot"}, headers=admin_headers).status_code == 201
