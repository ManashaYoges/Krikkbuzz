"""Stage 2 (B1) Wicket Push Notification unit tests and isolated Atlas integration test.

All tests mock the external push service — zero external push calls are made.
The ``@pytest.mark.atlas`` test uses isolated database ``krikbuzz_live_test_stage2_b1``
and never touches ``krikbuzz_live``.
"""

from __future__ import annotations

import asyncio
from typing import Any

from httpx import ASGITransport, AsyncClient
import pytest

from app.core.config import Settings, get_settings
from app.core.database import DatabaseManager, ensure_indexes
from app.main import create_app
from app.models.match import SimulateBallRequest
from app.repositories.push_repository import PushSubscriptionRepository
from app.services.push_service import (
    ExpiredSubscriptionError,
    PushDeliveryError,
    build_wicket_notification_payload,
)
from app.services.push_worker import WicketPushWorker
from tests.conftest import (
    TEST_ADMIN_EMAIL,
    TEST_ADMIN_PASSWORD,
    TEST_JWT_SECRET,
    FakeDatabase,
    FakeDatabaseManager,
)

ISOLATED_B1_DB = "krikbuzz_live_test_stage2_b1"
FAKE_VAPID_PUBLIC = "BEl62iUYgUivxIkv69yViEuiBIa-Ib9-SkvMeAtA3LFgDzkrxZJjSgSnfckjBJuBkr3qBUYIHBQFLXYp5Nksh8U"
FAKE_VAPID_PRIVATE = "fake-unit-test-vapid-private-key-never-real-12345"

SAMPLE_ENDPOINT_A = "https://push.example.test/sub/fan-a-secret-token"
SAMPLE_ENDPOINT_B = "https://push.example.test/sub/fan-b-secret-token"
SAMPLE_KEYS = {
    "p256dh": "BP_fake_p256dh_key_value_1234567890abcdef",
    "auth": "fake_auth_secret_123",
}


def _client(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _signup(client: AsyncClient, email: str, name: str) -> str:
    resp = await client.post(
        "/api/auth/signup",
        json={"email": email, "name": name, "password": "StrongFanPassword!123"},
    )
    assert resp.status_code == 201
    return resp.json()["access_token"]


class _RecordingPushProvider:
    def __init__(self, handler=None) -> None:
        self.enabled = True
        self._handler = handler
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def send(self, subscription: dict[str, Any], payload: dict[str, Any]) -> None:
        if self._handler is not None:
            await self._handler(subscription, payload)
        self.sent.append((subscription["endpoint"], payload))


def test_build_wicket_payload_never_invents_missing_fields() -> None:
    # Full persisted data
    full = build_wicket_notification_payload(
        {
            "match_id": "demo",
            "cycle": 1,
            "innings": 1,
            "seq": 5,
            "batter": "R. Sharma",
            "wicket_kind": "bowled",
            "over_ball_label": "0.5",
            "scoreboard_snapshot": {"runs": 12, "wickets": 1, "overs_display": "0.5"},
        },
        {"title": "India vs Australia", "teams": {"batting": {"code": "IND", "name": "India"}}},
    )
    assert full["event_id"] == "wicket:demo:1:1:5"
    assert full["title"] == "WICKET! IND"
    assert "R. Sharma (bowled)" in full["body"]
    assert "12/1 (0.5 ov)" in full["body"]
    assert "India vs Australia" in full["body"]
    assert full["url"] == "/matches/demo"

    # Minimal data (no batter, no dismissal kind, no match doc)
    minimal = build_wicket_notification_payload(
        {"match_id": "m2", "cycle": 1, "innings": 1, "seq": 1},
        None,
    )
    assert minimal["title"] == "WICKET!"
    assert minimal["body"] == "Wicket fallen"
    assert minimal["event_id"] == "wicket:m2:1:1:1"
    assert minimal["url"] == "/matches/m2"


async def test_push_config_exposes_public_key_only_never_private_key() -> None:
    settings = Settings(
        APP_ENV="test",
        JWT_SECRET_KEY=TEST_JWT_SECRET,
        SEED_ADMIN_EMAIL=TEST_ADMIN_EMAIL,
        SEED_ADMIN_PASSWORD=TEST_ADMIN_PASSWORD,
        SIMULATOR_ENABLED=False,
        COMMENTARY_ENABLED=False,
        REDIS_URL="",
        PUSH_ENABLED=True,
        VAPID_PUBLIC_KEY=FAKE_VAPID_PUBLIC,
        VAPID_PRIVATE_KEY=FAKE_VAPID_PRIVATE,
        LOG_LEVEL="WARNING",
    )
    app = create_app(
        settings_override=settings,
        db_manager_override=FakeDatabaseManager(FakeDatabase(ping_ok=True)),
        start_simulator=False,
    )
    async with app.router.lifespan_context(app):
        async with _client(app) as client:
            resp = await client.get("/api/push/config")
            assert resp.status_code == 200
            body = resp.json()
            assert body == {"enabled": True, "vapid_public_key": FAKE_VAPID_PUBLIC}
            assert FAKE_VAPID_PRIVATE not in resp.text


async def test_push_subscription_auth_validation_isolation_and_removal(app) -> None:
    async with _client(app) as client:
        # Unauthenticated requests rejected with 401.
        assert (
            await client.post(
                "/api/push/subscriptions",
                json={"endpoint": SAMPLE_ENDPOINT_A, "keys": SAMPLE_KEYS},
            )
        ).status_code == 401
        assert (await client.get("/api/push/subscriptions")).status_code == 401
        assert (
            await client.request(
                "DELETE",
                "/api/push/subscriptions",
                json={"endpoint": SAMPLE_ENDPOINT_A},
            )
        ).status_code == 401

        tok_a = await _signup(client, "pusha@example.com", "Push Fan A")
        tok_b = await _signup(client, "pushb@example.com", "Push Fan B")
        hdr_a = {"Authorization": f"Bearer {tok_a}"}
        hdr_b = {"Authorization": f"Bearer {tok_b}"}

        # Payload validation: reject non-HTTPS endpoint, spoofed user_id, unknown match.
        assert (
            await client.post(
                "/api/push/subscriptions",
                json={"endpoint": "http://insecure.example/sub", "keys": SAMPLE_KEYS},
                headers=hdr_a,
            )
        ).status_code == 422
        assert (
            await client.post(
                "/api/push/subscriptions",
                json={"endpoint": SAMPLE_ENDPOINT_A, "keys": SAMPLE_KEYS, "user_id": "spoof"},
                headers=hdr_a,
            )
        ).status_code == 422
        assert (
            await client.post(
                "/api/push/subscriptions",
                json={"endpoint": SAMPLE_ENDPOINT_A, "keys": SAMPLE_KEYS, "match_id": "nonexistent"},
                headers=hdr_a,
            )
        ).status_code == 404

        # User A registers a subscription; response never echoes raw endpoint/keys.
        reg = await client.post(
            "/api/push/subscriptions",
            json={"endpoint": SAMPLE_ENDPOINT_A, "keys": SAMPLE_KEYS, "match_id": "demo"},
            headers=hdr_a,
        )
        assert reg.status_code == 201
        reg_body = reg.json()
        assert reg_body["subscribed"] is True
        assert SAMPLE_ENDPOINT_A not in reg.text
        assert SAMPLE_KEYS["p256dh"] not in reg.text
        assert SAMPLE_KEYS["auth"] not in reg.text
        sub_id_a = reg_body["id"]

        # User B cannot see or delete User A's subscription.
        list_b = await client.get("/api/push/subscriptions", headers=hdr_b)
        assert list_b.status_code == 200
        assert list_b.json()["count"] == 0
        assert (
            await client.delete(f"/api/push/subscriptions/{sub_id_a}", headers=hdr_b)
        ).status_code == 404
        del_b = await client.request(
            "DELETE",
            "/api/push/subscriptions",
            json={"endpoint": SAMPLE_ENDPOINT_A},
            headers=hdr_b,
        )
        assert del_b.status_code == 200
        assert del_b.json()["removed"] is False

        # User A sees own subscription (hashed endpoint only) and can remove it.
        list_a = await client.get("/api/push/subscriptions", headers=hdr_a)
        assert list_a.status_code == 200
        assert list_a.json()["count"] == 1
        assert SAMPLE_ENDPOINT_A not in list_a.text

        del_a = await client.request(
            "DELETE",
            "/api/push/subscriptions",
            json={"endpoint": SAMPLE_ENDPOINT_A},
            headers=hdr_a,
        )
        assert del_a.status_code == 200
        assert del_a.json()["removed"] is True
        assert (await client.get("/api/push/subscriptions", headers=hdr_a)).json()["count"] == 0


async def test_wicket_push_worker_filters_deduplicates_cleans_expired_and_handles_errors(app) -> None:
    push_repo: PushSubscriptionRepository = app.state.push_repo
    match_repo = app.state.match_service._match_repo
    ball_repo = app.state.ball_repo

    await push_repo.upsert_subscription(
        user_id="user-ok",
        endpoint="https://push.example.test/ok",
        keys=SAMPLE_KEYS,
        match_id="demo",
    )
    await push_repo.upsert_subscription(
        user_id="user-expired",
        endpoint="https://push.example.test/expired",
        keys=SAMPLE_KEYS,
        match_id=None,
    )
    await push_repo.upsert_subscription(
        user_id="user-fail",
        endpoint="https://push.example.test/fail",
        keys=SAMPLE_KEYS,
        match_id="demo",
    )

    async def handler(sub: dict[str, Any], payload: dict[str, Any]) -> None:
        if sub["endpoint"].endswith("/expired"):
            raise ExpiredSubscriptionError("gone")
        if sub["endpoint"].endswith("/fail"):
            raise PushDeliveryError("temporary 500")

    provider = _RecordingPushProvider(handler=handler)
    worker = WicketPushWorker(match_repo, ball_repo, push_repo, provider)

    # Non-wicket deliveries must NOT trigger notifications.
    dot_resp = await app.state.match_service.record_ball("demo", SimulateBallRequest(event_type="dot"))
    four_resp = await app.state.match_service.record_ball("demo", SimulateBallRequest(event_type="four"))
    assert (await worker.process_ball("demo", dot_resp.ball.seq))["reason"] == "not_wicket"
    assert (await worker.process_ball("demo", four_resp.ball.seq))["reason"] == "not_wicket"
    assert provider.sent == []

    # Wicket delivery triggers push, deletes expired sub, survives provider failure.
    wicket_resp = await app.state.match_service.record_ball(
        "demo",
        SimulateBallRequest(event_type="wicket", wicket_kind="bowled"),
    )
    res1 = await worker.process_ball("demo", wicket_resp.ball.seq)
    assert res1["sent"] == 1
    assert res1["removed"] == 1
    assert res1["failed"] == 1
    assert len(provider.sent) == 1
    assert provider.sent[0][0] == "https://push.example.test/ok"
    assert provider.sent[0][1]["event_id"] == f"wicket:demo:1:1:{wicket_resp.ball.seq}"

    # Expired subscription was removed from MongoDB.
    remaining = await push_repo.find_targets_for_match("demo")
    assert {s["endpoint"] for s in remaining} == {
        "https://push.example.test/ok",
        "https://push.example.test/fail",
    }

    # Re-processing the same wicket event MUST NOT send duplicate notifications.
    res_dup = await worker.process_ball("demo", wicket_resp.ball.seq)
    assert res_dup["skipped"] is True
    assert res_dup["reason"] == "duplicate"
    assert len(provider.sent) == 1


async def test_slow_push_provider_does_not_block_ball_recording() -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_handler(sub, payload) -> None:
        started.set()
        await release.wait()

    fake_db = FakeDatabase(ping_ok=True)
    settings = Settings(
        APP_ENV="test",
        JWT_SECRET_KEY=TEST_JWT_SECRET,
        SIMULATOR_ENABLED=False,
        COMMENTARY_ENABLED=False,
        REDIS_URL="",
        PUSH_ENABLED=True,
        VAPID_PUBLIC_KEY=FAKE_VAPID_PUBLIC,
        VAPID_PRIVATE_KEY=FAKE_VAPID_PRIVATE,
        LOG_LEVEL="WARNING",
    )
    app = create_app(
        settings_override=settings,
        db_manager_override=FakeDatabaseManager(fake_db),
        start_simulator=False,
    )
    async with app.router.lifespan_context(app):
        provider = _RecordingPushProvider(handler=slow_handler)
        app.state.push_worker._provider = provider
        await app.state.push_repo.upsert_subscription(
            user_id="user-1",
            endpoint=SAMPLE_ENDPOINT_A,
            keys=SAMPLE_KEYS,
            match_id="demo",
        )

        # Persist wicket -> returns immediately even though push provider blocks!
        w = await asyncio.wait_for(
            app.state.match_service.record_ball("demo", SimulateBallRequest(event_type="wicket")),
            timeout=1.0,
        )
        assert w.ball.seq == 1
        await asyncio.wait_for(started.wait(), timeout=2.0)

        # Subsequent live delivery ALSO completes immediately while push is still stalled!
        nxt = await asyncio.wait_for(
            app.state.match_service.record_ball("demo", SimulateBallRequest(event_type="six")),
            timeout=1.0,
        )
        assert nxt.ball.seq == 2
        release.set()


@pytest.mark.atlas
async def test_atlas_push_indexes_upsert_dedup_and_cleanup() -> None:
    settings = get_settings()
    if not settings.MONGODB_URI or "localhost" in settings.MONGODB_URI:
        pytest.skip("Real MongoDB Atlas URI not configured in backend/.env")

    mgr = DatabaseManager(uri=settings.MONGODB_URI, db_name=ISOLATED_B1_DB)
    db = await mgr.connect()
    if not await mgr.ping():
        await mgr.close()
        pytest.skip("MongoDB Atlas unreachable")

    collections = ("push_subscriptions", "push_notifications_sent")
    try:
        await ensure_indexes(db)
        for name in collections:
            await db[name].delete_many({})

        sub_idxs = await db.push_subscriptions.index_information()
        assert "uq_push_subscriptions_endpoint" in sub_idxs
        assert sub_idxs["uq_push_subscriptions_endpoint"].get("unique") is True

        sent_idxs = await db.push_notifications_sent.index_information()
        assert "uq_push_notifications_event_id" in sent_idxs
        assert sent_idxs["uq_push_notifications_event_id"].get("unique") is True

        repo = PushSubscriptionRepository(db)
        await repo.upsert_subscription(
            user_id="atlas-u1",
            endpoint=SAMPLE_ENDPOINT_B,
            keys=SAMPLE_KEYS,
            match_id="demo",
        )
        # Atomic claim succeeds once, duplicate fails cleanly.
        assert await repo.try_claim_event(event_id="wicket:demo:1:1:9", match_id="demo", seq=9) is True
        assert await repo.try_claim_event(event_id="wicket:demo:1:1:9", match_id="demo", seq=9) is False

        # Wrong user cannot delete; owner/expired cleanup succeeds.
        assert await repo.delete_for_user_by_endpoint("other-user", SAMPLE_ENDPOINT_B) is False
        assert await repo.delete_for_user_by_endpoint("atlas-u1", SAMPLE_ENDPOINT_B) is True
    finally:
        for name in collections:
            await db[name].delete_many({})
        await mgr.close()
