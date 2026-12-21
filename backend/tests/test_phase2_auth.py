"""Phase 2 tests: health, MongoDB indexes, signup, login, JWT & RBAC."""

from __future__ import annotations

from datetime import timedelta

from httpx import ASGITransport, AsyncClient
import jwt
from pydantic import ValidationError
import pytest

from app.core.config import Settings
from app.core.security import create_access_token
from app.core.seed import seed_admin_user
from tests.conftest import (
    TEST_ADMIN_EMAIL,
    TEST_ADMIN_PASSWORD,
    TEST_JWT_SECRET,
    FakeDatabase,
)


def _client(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


# --- Configuration & Index Tests ---


def test_config_rejects_short_or_placeholder_secret() -> None:
    with pytest.raises(ValidationError):
        Settings(JWT_SECRET_KEY="too-short")  # type: ignore[call-arg]

    with pytest.raises(ValidationError):
        Settings(JWT_SECRET_KEY="replace-with-a-secure-random-secret-key-at-least-32-chars")  # type: ignore[call-arg]


def test_config_rejects_non_hs256_algorithm() -> None:
    with pytest.raises(ValidationError):
        Settings(JWT_SECRET_KEY=TEST_JWT_SECRET, JWT_ALGORITHM="none")  # type: ignore[call-arg]


async def test_ensure_indexes_creates_all_required_indexes(fake_db: FakeDatabase, app) -> None:
    user_indexes = {idx["name"]: idx for idx in fake_db.users.indexes}
    assert "uq_users_email_normalized" in user_indexes
    assert user_indexes["uq_users_email_normalized"]["unique"] is True

    ball_indexes = {idx["name"]: idx for idx in fake_db.balls.indexes}
    assert ball_indexes["uq_balls_match_seq"]["unique"] is True
    assert "idx_balls_match_cycle_over_seq" in ball_indexes
    assert "idx_balls_match_created" in ball_indexes
    assert "idx_balls_match_commentary_status" in ball_indexes

    pred_indexes = {idx["name"]: idx for idx in fake_db.predictions.indexes}
    assert pred_indexes["uq_predictions_match_cycle_innings_over_user"]["unique"] is True
    assert "idx_predictions_settlement_v2" in pred_indexes
    assert "idx_predictions_user_history" in pred_indexes

    lb_indexes = {idx["name"]: idx for idx in fake_db.leaderboard.indexes}
    assert lb_indexes["uq_leaderboard_match_user"]["unique"] is True
    assert "idx_leaderboard_ranking_v2" in lb_indexes

    chat_indexes = {idx["name"]: idx for idx in fake_db.chat_messages.indexes}
    assert "idx_chat_match_created" in chat_indexes
    assert "idx_chat_match_user_created" in chat_indexes

    match_indexes = {idx["name"]: idx for idx in fake_db.matches.indexes}
    assert "idx_matches_status_updated" in match_indexes


# --- Health Endpoint Tests ---


async def test_health_endpoint_ok(app) -> None:
    async with _client(app) as client:
        resp = await client.get("/api/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "krikbuzz-live"
    assert body["database"] == "connected"
    assert body["simulator"]["match_id"] == "demo"
    assert body["simulator"]["enabled"] is True
    assert body["simulator"]["interval_seconds"] == 3.0
    assert "timestamp" in body


async def test_health_endpoint_degraded_when_db_down(app, fake_db: FakeDatabase) -> None:
    fake_db.ping_ok = False
    async with _client(app) as client:
        resp = await client.get("/api/health")

    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["database"] == "disconnected"


# --- Signup Tests ---


async def test_signup_success_assigns_fan_and_hashes_with_argon2id(app, fake_db: FakeDatabase) -> None:
    async with _client(app) as client:
        resp = await client.post(
            "/api/auth/signup",
            json={
                "email": "Rohit@Example.com",
                "username": "HitmanFan45",
                "password": "StrongPassword!123",
            },
        )

    assert resp.status_code == 201
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 3600
    assert isinstance(body["access_token"], str) and len(body["access_token"]) > 20
    assert body["user"]["email"] == "Rohit@example.com"
    assert body["user"]["username"] == "HitmanFan45"
    assert body["user"]["role"] == "fan"
    assert "password_hash" not in body["user"]
    assert "password" not in body["user"]

    stored = await fake_db.users.find_one({"email_normalized": "rohit@example.com"})
    assert stored is not None
    assert stored["password_hash"].startswith("$argon2id$")
    assert stored["password_hash"] != "StrongPassword!123"
    assert stored["role"] == "fan"


async def test_signup_rejects_user_supplied_role(app, fake_db: FakeDatabase) -> None:
    async with _client(app) as client:
        resp = await client.post(
            "/api/auth/signup",
            json={
                "email": "attacker@example.com",
                "username": "Attacker",
                "password": "StrongPassword!123",
                "role": "admin",
            },
        )

    assert resp.status_code == 422
    assert await fake_db.users.find_one({"email_normalized": "attacker@example.com"}) is None


async def test_signup_rejects_duplicate_email_case_insensitive(app) -> None:
    payload = {
        "email": "fan@example.com",
        "username": "CricketFan",
        "password": "StrongPassword!123",
    }
    async with _client(app) as client:
        first = await client.post("/api/auth/signup", json=payload)
        assert first.status_code == 201

        second = await client.post(
            "/api/auth/signup",
            json={**payload, "email": "FAN@EXAMPLE.COM", "username": "AnotherFan"},
        )

    assert second.status_code == 409
    assert second.json()["code"] == "EMAIL_ALREADY_EXISTS"


async def test_signup_rejects_weak_password(app) -> None:
    async with _client(app) as client:
        resp = await client.post(
            "/api/auth/signup",
            json={"email": "short@example.com", "username": "ShortPwd", "password": "123"},
        )
    assert resp.status_code == 422


# --- Login Tests ---


async def test_login_success_and_jwt_claims(app) -> None:
    async with _client(app) as client:
        await client.post(
            "/api/auth/signup",
            json={
                "email": "virat@example.com",
                "username": "KingFan18",
                "password": "StrongPassword!123",
            },
        )
        resp = await client.post(
            "/api/auth/login",
            json={"email": "VIRAT@example.com", "password": "StrongPassword!123"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["role"] == "fan"
    assert "password_hash" not in body["user"]

    claims = jwt.decode(body["access_token"], TEST_JWT_SECRET, algorithms=["HS256"])
    assert claims["sub"] == body["user"]["id"]
    assert claims["role"] == "fan"
    assert "exp" in claims and "iat" in claims


async def test_login_rejects_wrong_password_and_unknown_email(app) -> None:
    async with _client(app) as client:
        await client.post(
            "/api/auth/signup",
            json={
                "email": "user@example.com",
                "username": "UserOne",
                "password": "CorrectPassword!123",
            },
        )
        wrong_pwd = await client.post(
            "/api/auth/login",
            json={"email": "user@example.com", "password": "WrongPassword!999"},
        )
        unknown_email = await client.post(
            "/api/auth/login",
            json={"email": "nobody@example.com", "password": "CorrectPassword!123"},
        )

    assert wrong_pwd.status_code == 401
    assert unknown_email.status_code == 401
    assert wrong_pwd.json()["detail"] == unknown_email.json()["detail"]
    assert wrong_pwd.json()["code"] == "INVALID_CREDENTIALS"


# --- JWT Validation Tests ---


async def test_missing_and_invalid_jwt_rejected(app) -> None:
    async with _client(app) as client:
        no_auth = await client.get("/api/_test/me")
        assert no_auth.status_code == 401
        assert no_auth.json()["code"] == "NOT_AUTHENTICATED"

        garbage = await client.get(
            "/api/_test/me", headers={"Authorization": "Bearer not.a.real.jwt"}
        )
        assert garbage.status_code == 401
        assert garbage.json()["code"] == "INVALID_TOKEN"

        wrong_sig_token = jwt.encode(
            {"sub": "507f1f77bcf86cd799439011", "role": "fan", "iat": 1000, "exp": 9999999999},
            "completely-different-secret-key-at-least-32-chars",
            algorithm="HS256",
        )
        wrong_sig = await client.get(
            "/api/_test/me", headers={"Authorization": f"Bearer {wrong_sig_token}"}
        )
        assert wrong_sig.status_code == 401
        assert wrong_sig.json()["code"] == "INVALID_TOKEN"

        alg_none_token = jwt.encode(
            {"sub": "507f1f77bcf86cd799439011", "role": "admin", "iat": 1000, "exp": 9999999999},
            "",
            algorithm="none",
        )
        alg_none = await client.get(
            "/api/_test/me", headers={"Authorization": f"Bearer {alg_none_token}"}
        )
        assert alg_none.status_code == 401
        assert alg_none.json()["code"] == "INVALID_TOKEN"


async def test_expired_jwt_rejected(app, test_settings: Settings) -> None:
    async with _client(app) as client:
        signup_resp = await client.post(
            "/api/auth/signup",
            json={
                "email": "exp@example.com",
                "username": "ExpiredUser",
                "password": "StrongPassword!123",
            },
        )
        user = signup_resp.json()["user"]
        expired_token, _ = create_access_token(
            user_id=user["id"],
            email=user["email"],
            username=user["username"],
            role="fan",
            settings=test_settings,
            expires_delta=timedelta(seconds=-10),
        )
        resp = await client.get(
            "/api/_test/me", headers={"Authorization": f"Bearer {expired_token}"}
        )

    assert resp.status_code == 401
    assert resp.json()["code"] == "TOKEN_EXPIRED"


# --- Role-Based Authorization (RBAC) Tests ---


async def test_fan_forbidden_from_admin_route_even_with_forged_role_claim(
    app, test_settings: Settings
) -> None:
    async with _client(app) as client:
        signup_resp = await client.post(
            "/api/auth/signup",
            json={
                "email": "fanonly@example.com",
                "username": "FanOnly",
                "password": "StrongPassword!123",
            },
        )
        token = signup_resp.json()["access_token"]
        user = signup_resp.json()["user"]

        # Normal fan token -> 403
        fan_resp = await client.post(
            "/api/_test/admin-only", headers={"Authorization": f"Bearer {token}"}
        )
        assert fan_resp.status_code == 403
        assert fan_resp.json()["code"] == "FORBIDDEN"

        # Even if a token claims role="admin", server enforces DB-stored role="fan"
        forged_claim_token, _ = create_access_token(
            user_id=user["id"],
            email=user["email"],
            username=user["username"],
            role="admin",
            settings=test_settings,
        )
        forged_resp = await client.post(
            "/api/_test/admin-only",
            headers={"Authorization": f"Bearer {forged_claim_token}"},
        )
        assert forged_resp.status_code == 403


async def test_seeded_admin_login_and_authorization_idempotent(
    app, fake_db: FakeDatabase, test_settings: Settings
) -> None:
    # Repeat seed call must be a no-op (no duplicate error, returns False)
    created_again = await seed_admin_user(fake_db, test_settings)
    assert created_again is False

    async with _client(app) as client:
        login_resp = await client.post(
            "/api/auth/login",
            json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD},
        )
        assert login_resp.status_code == 200
        body = login_resp.json()
        assert body["user"]["role"] == "admin"

        admin_resp = await client.post(
            "/api/_test/admin-only",
            headers={"Authorization": f"Bearer {body['access_token']}"},
        )
        assert admin_resp.status_code == 200
        assert admin_resp.json()["ok"] is True
        assert admin_resp.json()["role"] == "admin"


# --- Official Competition Auth Contract Tests ---


async def test_official_competition_signup_login_name_and_token_contract(
    app, fake_db: FakeDatabase
) -> None:
    """Verify official {email, password, name} -> {token, user: {name}} contract."""
    async with _client(app) as client:
        signup_resp = await client.post(
            "/api/auth/signup",
            json={
                "email": "official@example.com",
                "password": "StrongPassword!123",
                "name": "MS Dhoni",
            },
        )
        assert signup_resp.status_code == 201
        s_body = signup_resp.json()
        assert isinstance(s_body["token"], str) and len(s_body["token"]) > 20
        assert s_body["token"] == s_body["access_token"]
        assert s_body["token_type"] == "bearer"
        assert s_body["user"]["name"] == "MS Dhoni"
        assert s_body["user"]["username"] == "MS Dhoni"
        assert s_body["user"]["email"] == "official@example.com"
        assert s_body["user"]["role"] == "fan"
        assert "password_hash" not in s_body["user"]

        login_resp = await client.post(
            "/api/auth/login",
            json={
                "email": "official@example.com",
                "password": "StrongPassword!123",
            },
        )
        assert login_resp.status_code == 200
        l_body = login_resp.json()
        assert isinstance(l_body["token"], str) and len(l_body["token"]) > 20
        assert l_body["token"] == l_body["access_token"]
        assert l_body["user"]["name"] == "MS Dhoni"
        assert l_body["user"]["username"] == "MS Dhoni"
        assert l_body["user"]["role"] == "fan"

        # Returned `token` authenticates cleanly on protected routes
        me_resp = await client.get(
            "/api/_test/me",
            headers={"Authorization": f"Bearer {l_body['token']}"},
        )
        assert me_resp.status_code == 200
        assert me_resp.json()["name"] == "MS Dhoni"
        assert me_resp.json()["username"] == "MS Dhoni"


async def test_signup_name_username_validation_edge_cases(app) -> None:
    async with _client(app) as client:
        # Missing both name and username -> 422
        missing_both = await client.post(
            "/api/auth/signup",
            json={"email": "noname@example.com", "password": "StrongPassword!123"},
        )
        assert missing_both.status_code == 422

        # Conflicting name and username -> 422
        conflict = await client.post(
            "/api/auth/signup",
            json={
                "email": "conflict@example.com",
                "password": "StrongPassword!123",
                "name": "Player One",
                "username": "Player Two",
            },
        )
        assert conflict.status_code == 422

        # Role injection with official `name` field -> still rejected 422
        role_spoof = await client.post(
            "/api/auth/signup",
            json={
                "email": "spoof@example.com",
                "password": "StrongPassword!123",
                "name": "Bad Actor",
                "role": "admin",
            },
        )
        assert role_spoof.status_code == 422

        # Matching name and username -> 201
        matching = await client.post(
            "/api/auth/signup",
            json={
                "email": "match@example.com",
                "password": "StrongPassword!123",
                "name": "Valid Fan",
                "username": "Valid Fan",
            },
        )
        assert matching.status_code == 201
        assert matching.json()["user"]["name"] == "Valid Fan"
        assert matching.json()["user"]["username"] == "Valid Fan"
