"""Web Push notification payload builder and VAPID sender provider (B1)."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Protocol

from pywebpush import WebPushException, webpush

from app.core.config import Settings

logger = logging.getLogger(__name__)


class ExpiredSubscriptionError(Exception):
    """Raised when the push service returns 404/410 indicating an expired/invalid endpoint."""


class PushDeliveryError(Exception):
    """Raised on transient or non-fatal push provider failures."""


class WebPushProvider(Protocol):
    """Abstract sender for browser Web Push notifications."""

    @property
    def enabled(self) -> bool: ...

    async def send(self, subscription: dict[str, Any], payload: dict[str, Any]) -> None: ...


def build_wicket_event_id(ball_doc: dict[str, Any]) -> str:
    """Construct a deterministic, unique identifier for a persisted wicket delivery."""
    match_id = str(ball_doc["match_id"])
    cycle = int(ball_doc.get("cycle", 1))
    innings = int(ball_doc.get("innings", 1))
    seq = int(ball_doc["seq"])
    return f"wicket:{match_id}:{cycle}:{innings}:{seq}"


def build_wicket_notification_payload(
    ball_doc: dict[str, Any],
    match_doc: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a concise wicket notification using ONLY fields actually persisted.

    Never invents missing batter names, dismissal types, team codes, or match titles.
    """
    match_id = str(ball_doc["match_id"])
    seq = int(ball_doc["seq"])
    event_id = build_wicket_event_id(ball_doc)

    match_title = str(match_doc.get("title", "")).strip() if isinstance(match_doc, dict) else ""
    teams = (match_doc.get("teams") or {}) if isinstance(match_doc, dict) else {}
    batting_team = teams.get("batting") or {}
    batting_code = str(batting_team.get("code", "")).strip()
    batting_name = str(batting_team.get("name", "")).strip()

    batter = str(ball_doc.get("batter", "")).strip()
    wicket_kind = str(ball_doc.get("wicket_kind", "")).strip() if ball_doc.get("wicket_kind") else ""
    over_ball = str(ball_doc.get("over_ball_label", "")).strip()

    snap = ball_doc.get("scoreboard_snapshot") or {}
    runs = snap.get("runs")
    wickets = snap.get("wickets")
    overs_display = str(snap.get("overs_display", "")).strip()

    # Title
    if batting_code:
        title = f"WICKET! {batting_code}"
    elif batting_name:
        title = f"WICKET! {batting_name}"
    else:
        title = "WICKET!"

    # Body (strictly factual parts only)
    parts: list[str] = []
    if batter and wicket_kind:
        parts.append(f"{batter} ({wicket_kind})")
    elif batter:
        parts.append(batter)
    elif wicket_kind:
        parts.append(f"Wicket ({wicket_kind})")
    else:
        parts.append("Wicket fallen")

    if isinstance(runs, int) and isinstance(wickets, int):
        score_text = f"{runs}/{wickets}"
        if overs_display:
            score_text += f" ({overs_display} ov)"
        parts.append(score_text)
    elif over_ball:
        parts.append(f"Ov {over_ball}")

    if match_title:
        parts.append(match_title)

    body = " — ".join(parts)

    return {
        "event_id": event_id,
        "type": "wicket",
        "match_id": match_id,
        "seq": seq,
        "title": title,
        "body": body,
        "tag": event_id,
        "url": f"/matches/{match_id}",
    }


class PyWebPushProvider:
    """Production Web Push sender backed by ``pywebpush`` + VAPID authentication."""

    def __init__(self, settings: Settings) -> None:
        self._public_key = settings.VAPID_PUBLIC_KEY
        self._private_key = settings.VAPID_PRIVATE_KEY
        self._subject = settings.VAPID_SUBJECT
        self._timeout = settings.PUSH_TIMEOUT_SECONDS
        self._push_enabled = bool(settings.PUSH_ENABLED)

    @property
    def enabled(self) -> bool:
        return bool(self._push_enabled and self._public_key and self._private_key)

    def _send_sync(self, subscription_info: dict[str, Any], payload_json: str) -> None:
        webpush(
            subscription_info=subscription_info,
            data=payload_json,
            vapid_private_key=self._private_key,
            vapid_claims={"sub": self._subject},
            timeout=self._timeout,
            ttl=60,
        )

    async def send(self, subscription: dict[str, Any], payload: dict[str, Any]) -> None:
        if not self.enabled:
            return
        sub_info = {
            "endpoint": subscription["endpoint"],
            "keys": {
                "p256dh": subscription["keys"]["p256dh"],
                "auth": subscription["keys"]["auth"],
            },
        }
        payload_json = json.dumps(payload, separators=(",", ":"))
        try:
            await asyncio.to_thread(self._send_sync, sub_info, payload_json)
        except WebPushException as exc:
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            if status_code in (404, 410):
                raise ExpiredSubscriptionError(f"Push endpoint expired (status={status_code})") from exc
            raise PushDeliveryError(f"WebPush failed (status={status_code})") from exc
        except Exception as exc:
            raise PushDeliveryError(type(exc).__name__) from exc
