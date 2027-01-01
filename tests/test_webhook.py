"""Tests for outbound webhook config, payloads, delivery and retries."""
from __future__ import annotations

import httpx
import pytest

import db
import webhook


class _FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code


class _FakeHttpx:
    def __init__(self):
        self.attempts = []
        self.outcomes = []

    def reset(self, outcomes=None):
        self.attempts.clear()
        self.outcomes = list(outcomes or [])

    def AsyncClient(self, timeout=None):  # noqa: N802 - mimic module attr
        outer = self

        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def post(self, url, json=None, headers=None):
                outer.attempts.append({
                    "url": url, "json": json, "headers": dict(headers or {})})
                outcome = outer.outcomes.pop(0) if outer.outcomes else 200
                if isinstance(outcome, BaseException):
                    raise outcome
                return _FakeResponse(outcome)

        return Client()


@pytest.fixture
def fx(monkeypatch):
    fake = _FakeHttpx()
    monkeypatch.setattr(webhook, "httpx", fake)
    monkeypatch.setattr(webhook, "WEBHOOK_RETRY_BACKOFF_S", (0.0, 0.0))
    db.set_setting("webhook_url", "")
    db.set_setting("webhook_secret", "")
    db.set_setting("webhook_on_scan", "0")
    db.set_setting("webhook_release_day", "0")
    return fake


def test_config_defaults_and_stripping(fx):
    cfg = webhook.get_webhook_config()
    assert cfg == {"url": "", "on_scan": False, "release_day": False, "secret": ""}
    assert webhook.webhook_enabled() is False

    db.set_setting("webhook_url", "  https://example.com/hook  ")
    db.set_setting("webhook_secret", "  s3cret  ")
    db.set_setting("webhook_on_scan", "1")
    cfg = webhook.get_webhook_config()
    assert cfg["url"] == "https://example.com/hook"
    assert cfg["secret"] == "s3cret"
    assert cfg["on_scan"] is True
    assert cfg["release_day"] is False
    assert webhook.webhook_enabled() is True


def test_release_url_precedence():
    assert webhook.release_url({"mb_url": "https://mb.example/x", "source": "itunes"}) == (
        "https://mb.example/x"
    )
    assert webhook.release_url({"mb_url": "", "source": "musicbrainz", "mbid": "abc"}) == (
        "https://musicbrainz.org/release-group/abc"
    )
    assert webhook.release_url({"mb_url": "", "source": "itunes", "mbid": "abc"}) == ""


def test_build_payload_whitelists_fields():
    payload = webhook.build_payload(
        "new_releases",
        [{"id": 7, "artist_name": "A", "title": "T", "release_type": "Album",
          "release_date": "2026-01-01", "source": "itunes", "mb_url": "",
          "notes": "secret", "api_key": "secret"}],
    )
    assert payload["event"] == "new_releases"
    assert payload["app"] == "music-release-tracker"
    assert payload["total"] == 1
    item = payload["releases"][0]
    assert item["release_id"] == 7
    assert item["artist"] == "A"
    assert "notes" not in item and "api_key" not in item


@pytest.mark.anyio
async def test_post_success_and_secret_header(fx):
    db.set_setting("webhook_url", "https://example.com/hook")
    db.set_setting("webhook_secret", "s3cret")
    status, detail = await webhook.post_webhook("test", [])
    assert (status, detail) == (200, "")
    assert len(fx.attempts) == 1
    assert fx.attempts[0]["headers"]["X-Webhook-Secret"] == "s3cret"
    assert fx.attempts[0]["json"]["event"] == "test"


@pytest.mark.anyio
async def test_post_no_url(fx):
    assert await webhook.post_webhook("test", []) == (0, "No webhook URL configured")
    assert fx.attempts == []


@pytest.mark.anyio
async def test_post_retries_5xx_and_network_errors(fx):
    fx.reset([503, httpx.ConnectError("down"), 200])
    status, _ = await webhook.post_webhook("test", [], url="https://example.com/hook")
    assert status == 200
    assert len(fx.attempts) == 3

    fx.reset([400, 200])
    status, detail = await webhook.post_webhook("test", [], url="https://example.com/hook")
    assert status == 400 and detail == "HTTP 400"
    assert len(fx.attempts) == 1  # 4xx never retried

    fx.reset([503, 503, 503])
    status, detail = await webhook.post_webhook("test", [], url="https://example.com/hook")
    assert status == 0 and "HTTP 503" in detail
    assert len(fx.attempts) == 3
