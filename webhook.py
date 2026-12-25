"""Outbound webhook notifications (generic JSON POST, fire-and-forget).

Design rules (agreed spec):
- Generic JSON only: one shape for every receiver, no discord/slack/ntfy
  presets and no per-receiver format setting.
- A webhook failure must never crash or slow down a scan: every send is
  wrapped, logged and bounded (timeout + retries with backoff). Retries only
  happen on network errors and 5xx — a 4xx will not fix itself.
- Payload carries artist/title/type/date/source/url only — no notes, no keys.
- Optional shared secret is sent as the ``X-Webhook-Secret`` header.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

import httpx

import db
import logstore

logger = logging.getLogger("music-release-tracker")

WEBHOOK_TIMEOUT_S = 10.0
WEBHOOK_RETRIES = 2                      # extra attempts after the first failure
WEBHOOK_RETRY_BACKOFF_S = (1.0, 3.0)     # between attempts
APP_NAME = "music-release-tracker"
SECRET_HEADER = "X-Webhook-Secret"


def get_webhook_config() -> dict:
    """Read the webhook settings live (never cached across requests)."""
    settings = db.get_all_settings()
    return {
        "url": (settings.get("webhook_url") or "").strip(),
        "on_scan": settings.get("webhook_on_scan") == "1",
        "release_day": settings.get("webhook_release_day") == "1",
        "secret": (settings.get("webhook_secret") or "").strip(),
    }


def webhook_enabled() -> bool:
    return bool(get_webhook_config()["url"])


def release_url(release: dict) -> str:
    """Best public URL for a release row: stored mb_url, else the MusicBrainz
    release-group page when the row came from MusicBrainz, else empty."""
    url = (release.get("mb_url") or "").strip()
    if url:
        return url
    if release.get("source") == "musicbrainz" and release.get("mbid"):
        return f"https://musicbrainz.org/release-group/{release['mbid']}"
    return ""


def _release_item(release: dict) -> dict:
    """Whitelist the fields shipped in a webhook body."""
    return {
        "release_id": release.get("id"),
        "artist": release.get("artist_name") or "",
        "title": release.get("title") or "",
        "release_type": release.get("release_type") or "",
        "release_date": release.get("release_date") or "",
        "source": release.get("source") or "",
        "url": release_url(release),
    }


def build_payload(event: str, releases: list[dict]) -> dict:
    """Generic event envelope shared by every receiver."""
    return {
        "event": event,
        "app": APP_NAME,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total": len(releases),
        "releases": [_release_item(r) for r in releases],
    }


def test_payload() -> dict:
    """Canned sample used by the Settings 'Send test' button."""
    return {
        "event": "test",
        "app": APP_NAME,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total": 1,
        "releases": [{
            "release_id": 0,
            "artist": "Sample Artist",
            "title": "Sample Release",
            "release_type": "Album",
            "release_date": "",
            "source": "musicbrainz",
            "url": "",
        }],
    }


async def post_webhook(event: str, releases: list[dict], *, url: str | None = None,
                       secret: str | None = None) -> tuple[int, str]:
    """POST one event. Returns (http_status, detail); never raises.

    ``url``/``secret`` of None fall back to the stored settings, so callers
    may pass explicit values (e.g. the Settings 'Send test' button).
    """
    cfg = get_webhook_config()
    target = (url if url is not None else cfg["url"]).strip()
    auth = secret if secret is not None else cfg["secret"]
    if not target:
        return 0, "No webhook URL configured"

    payload = test_payload() if event == "test" else build_payload(event, releases)

    headers = {"Content-Type": "application/json"}
    if auth:
        headers[SECRET_HEADER] = auth

    last_detail = ""
    for attempt in range(WEBHOOK_RETRIES + 1):
        try:
            async with httpx.AsyncClient(timeout=WEBHOOK_TIMEOUT_S) as client:
                resp = await client.post(target, json=payload, headers=headers)
            if 200 <= resp.status_code < 300:
                return resp.status_code, ""
            last_detail = f"HTTP {resp.status_code}"
            if resp.status_code < 500:
                # Client error (4xx): retrying will not help.
                return resp.status_code, last_detail
        except Exception as exc:
            last_detail = f"{type(exc).__name__}: {exc}" or type(exc).__name__
        if attempt < WEBHOOK_RETRIES:
            await asyncio.sleep(WEBHOOK_RETRY_BACKOFF_S[attempt])
    return 0, last_detail


def spawn_webhook(event: str, releases: list[dict], *, label: str = "") -> bool:
    """Fire-and-forget: schedule the POST on the running loop. Never raises.

    Returns True when a task was scheduled. Callers should check
    ``webhook_enabled()`` (and the relevant toggle) first.
    """
    if not webhook_enabled():
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.debug("webhook '%s' skipped: no running event loop", event)
        return False
    loop.create_task(_send_and_log(event, releases, label=label))
    return True


async def _send_and_log(event: str, releases: list[dict], *, label: str = "") -> None:
    suffix = f" [{label}]" if label else ""
    try:
        status, detail = await post_webhook(event, releases)
    except Exception as exc:  # defensive: post_webhook never raises by design
        status, detail = 0, f"{type(exc).__name__}: {exc}"
    if 200 <= status < 300:
        logstore.add_log("INFO",
                         f"Webhook '{event}' delivered ({len(releases)} release(s)){suffix}")
    else:
        logstore.add_log("WARNING",
                         f"Webhook '{event}' failed{suffix}",
                         detail=detail or f"HTTP {status}")