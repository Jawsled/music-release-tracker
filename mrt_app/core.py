from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import socket
import sys
import time
import webbrowser
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from typing import Optional
from urllib.parse import quote, unquote, urlparse

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

import db
import musicbrainz
import mb_submission
import itunes
import soundcloud
import bandcamp
import deezer
import artist_notes
import assistant_tools
import llm
import websearch
import spotify
import external_links
import logstore
import covers
import artwork
import calendar_feed
import cache
import dedup_ai
import webhook
import sys

if sys.platform == "win32" and (3, 13) <= sys.version_info < (3, 14):
    # Python 3.13's ProactorEventLoop logs "Exception in callback
    # _ProactorBasePipeTransport._call_connection_lost" when an HTTP keep-alive
    # peer resets the socket during shutdown (WinError 10054). The error is
    # harmless and CPython 3.14+ already catches ConnectionError there; backport
    # the same guard so the reset doesn't spam the console.
    import asyncio.proactor_events as _proactor_events

    def _call_connection_lost(self, exc):
        if self._called_connection_lost:
            return
        try:
            self._protocol.connection_lost(exc)
        finally:
            if hasattr(self._sock, "shutdown") and self._sock.fileno() != -1:
                try:
                    self._sock.shutdown(socket.SHUT_RDWR)
                except ConnectionError:
                    pass
            self._sock.close()
            self._sock = None
            server = self._server
            if server is not None:
                server._detach(self)
                self._server = None
            self._called_connection_lost = True

    _proactor_events._ProactorBasePipeTransport._call_connection_lost = _call_connection_lost

HOST = "127.0.0.1"
DEFAULT_PORT = 7070
# Set to the actual listening port in __main__ (may differ on fallback).
PORT = DEFAULT_PORT
MIN_PORT, MAX_PORT = 1024, 65535
def _valid_port(value) -> int | None:
    """Return value as a usable TCP port, or None when it is invalid."""
    try:
        port = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return port if MIN_PORT <= port <= MAX_PORT else None


def _stored_port() -> int | None:
    """Read the port saved in Settings without initializing the database."""
    try:
        if not os.path.exists(db.DB_PATH) or os.path.getsize(db.DB_PATH) == 0:
            return None
    except OSError:
        return None
    import sqlite3

    try:
        conn = sqlite3.connect(db.DB_PATH)
        try:
            row = conn.execute(
                "SELECT value FROM meta WHERE key = 'setting_port'"
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    return _valid_port(row[0]) if row else None


def _preferred_port() -> int:
    """Resolve the port preference: --port, env var, Settings, then 7070."""
    import argparse

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--port", type=int)
    args, _ = parser.parse_known_args()
    for candidate in (
        args.port,
        os.environ.get("MUSIC_RELEASE_TRACKER_PORT"),
        _stored_port(),
    ):
        port = _valid_port(candidate)
        if port is not None:
            return port
    return DEFAULT_PORT


def _port_candidates(preferred: int) -> tuple[int, ...]:
    nearby = range(preferred + 1, preferred + 10)
    # Windows/Hyper-V often reserves 7024-7123, so include high ports that are
    # normally outside its dynamic exclusion ranges.
    extras = (*range(8721, 8731), 8000, 8080)
    return tuple(dict.fromkeys((preferred, *nearby, *extras)))


def _find_free_port(preferred: int) -> int:
    """Return the first port we can actually bind on HOST.

    Probe each candidate before handing it to uvicorn so a reserved or busy
    port produces a fallback instead of a startup crash.
    """
    candidates = _port_candidates(preferred)
    for port in candidates:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind((HOST, port))
        except OSError:
            continue
        return port
    tried = ", ".join(str(port) for port in candidates)
    raise SystemExit(
        f"Could not find a free port (tried {tried}).\n"
        "Windows may have reserved these ports. Choose one with "
        "MUSIC_RELEASE_TRACKER_PORT=<port> or inspect the reserved ranges:\n"
        "  netsh interface ipv4 show excludedportrange protocol=tcp"
    )
_release_day_webhook_running = False


async def _notify_release_day(label: str = "") -> None:
    """Catch-up: POST releases whose release_date is today, once each.

    Rows are only marked notified after a 2xx delivery, so a failed send is
    retried on the next scan, daily tick, or restart. The flag keeps
    overlapping triggers (startup + scan + daily) from double-posting.
    """
    global _release_day_webhook_running
    if _release_day_webhook_running:
        return
    if db.get_all_settings().get("webhook_release_day") != "1":
        return
    rows = db.get_releases_due_today()
    if not rows:
        return
    _release_day_webhook_running = True
    try:
        status, detail = await webhook.post_webhook("release_day", rows)
        if 200 <= status < 300:
            for row in rows:
                db.mark_release_day_notified(row["id"])
            _add_log("INFO",
                     f"Webhook 'release_day' delivered ({len(rows)} release(s))")
        else:
            _add_log("WARNING", "Webhook 'release_day' failed",
                     detail=detail or f"HTTP {status}")
    finally:
        _release_day_webhook_running = False


async def _periodic_release_day_webhook():
    """While the app is running: release-day catch-up once every 24 hours."""
    while True:
        await asyncio.sleep(24 * 3600)
        await _notify_release_day("daily")


@asynccontextmanager
async def lifespan(app: FastAPI):
    lifecycle = _bind_services()
    # Take a portable artist snapshot before init_db() runs any migrations.
    # If a future schema change goes wrong, the artist list is still exportable
    # from BACKUP/ without needing the database.
    artists_backup_path = db.backup_artists_json()
    db.init_db()
    backup_path = db.backup_database()
    if backup_path:
        _add_log("INFO", f"Database backup saved to {backup_path}")
    if not artists_backup_path:
        artists_backup_path = db.backup_artists_json()
    if artists_backup_path:
        _add_log("INFO", f"Artist list snapshot saved to {artists_backup_path}")
    try:
        counts = db.get_counts()
        _add_log("INFO", f"Using database {db.DB_PATH} "
                 f"({counts['artists']} artists, {counts['releases']} releases)")
    except Exception as e:
        _add_log("ERROR", "Could not read database stats", detail=str(e))
    # Run startup dedup if enabled, and once when the dedup policy changes so
    # an existing library is repaired without forcing a check on every boot.
    settings = db.get_all_settings()
    policy_stale = db.get_meta("dedup_policy_version") != str(DEDUP_POLICY_VERSION)
    priority_stale = _svc._dedup_priority_stale()
    if settings.get("startup_dedup") == "1" or policy_stale or priority_stale:
        if policy_stale:
            _add_log("INFO", "Applying updated duplicate rules...")
        elif priority_stale:
            _add_log("INFO", "Applying updated source priority...")
        else:
            _add_log("INFO", "Running startup duplicate check...")
        result = await _svc._dedupe_releases()
        if policy_stale:
            db.set_meta("dedup_policy_version", str(DEDUP_POLICY_VERSION))
        if result["hidden"] or result["restored"]:
            _add_log("INFO", f"Hid {result['hidden']} duplicate release(s), "
                             f"restored {result['restored']}; "
                             f"{result['total_hidden']} total hidden")
        else:
            _add_log("INFO", f"No new duplicates found; {result['total_hidden']} total hidden")
    # Check all artists for new releases if enabled (background, non-blocking)
    if settings.get("startup_refresh") == "1":
        asyncio.create_task(lifecycle._startup_refresh())
    # Retroactively fetch tracklists for MB albums/EPs missing track_titles
    asyncio.create_task(_svc._backfill_tracklists())
    # Retroactively fetch tracklists for SoundCloud albums/EPs too
    asyncio.create_task(_svc._backfill_sc_tracklists())
    # Retroactively fetch canonical URLs for SoundCloud releases missing one
    asyncio.create_task(_svc._backfill_sc_urls())
    # Backfill missing platform links (and MB confirmation) for existing artists
    _svc._start_source_backfill(include_checked=False)
    # Refresh the artist JSON snapshot while the app stays open.
    artist_backup_task = asyncio.create_task(_periodic_artist_backup())
    release_day_task = asyncio.create_task(_periodic_release_day_webhook())
    asyncio.create_task(_notify_release_day("startup"))
    webbrowser.open(f"http://{HOST}:{PORT}")
    yield
    artist_backup_task.cancel()
    release_day_task.cancel()
    try:
        await artist_backup_task
    except asyncio.CancelledError:
        pass
    try:
        await release_day_task
    except asyncio.CancelledError:
        pass
    await llm.close()


app = FastAPI(lifespan=lifespan)


@app.get("/api/assistant/status")
async def assistant_status():
    """Configured state/model for the AI panel (never returns the API key)."""
    return {"status": "ok", **llm.public_status()}


@app.post("/api/assistant/test")
async def assistant_test(request: Request):
    """Test a Base URL + Model (including unsaved UI values) with a tiny call."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    overrides = {key: body[key] for key in (
        "base_url", "model", "api_key", "timeout", "max_tokens", "max_tokens_enabled",
    ) if key in body}
    if overrides.get("base_url") is not None:
        checked = _bind_services()._valid_http_url(overrides["base_url"])
        if checked is None:
            return {"status": "error", "message": "Base URL must be an http(s) URL"}
        overrides["base_url"] = checked
    if overrides.get("api_key") is not None and not str(overrides.get("api_key") or "").strip():
        overrides.pop("api_key", None)
    try:
        result = await llm.test_connection(overrides)
    except llm.LLMError as e:
        _add_log("WARNING", "AI assistant connection test failed", detail=str(e))
        return {"status": "error", "message": str(e)}
    except Exception as e:
        _add_log("ERROR", "AI assistant connection test failed", detail=str(e))
        return {"status": "error", "message": f"Connection test failed: {e}"}
    _add_log("INFO", f"AI assistant connected ({result.get('model', '')})")
    return {"status": "ok", **result}


@app.post("/api/assistant/chat")
async def assistant_chat(request: Request):
    """Run one assistant turn with read tools, action jobs and proposals."""
    config = llm.get_config()
    if not llm.is_configured(config):
        return {"status": "error", "message": (
            "AI assistant is not configured. Open Settings → AI assistant "
            "and set the Base URL and Model."
        )}
    try:
        body = await request.json()
    except Exception:
        return {"status": "error", "message": "Invalid JSON request body"}
    if not isinstance(body, dict):
        return {"status": "error", "message": "Invalid request body"}
    service = _bind_services()
    history, error = service._clean_assistant_history(body.get("messages"))
    if error:
        return {"status": "error", "message": error}
    context = service._clean_assistant_context(body.get("context"))
    if body.get("stream"):
        return StreamingResponse(
            service._assistant_chat_events(history, config, context),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    try:
        result = await service._run_assistant_chat(history, config, context=context)
    except llm.LLMError as e:
        _add_log("WARNING", "AI assistant request failed", detail=str(e))
        return {"status": "error", "message": str(e)}
    except Exception as e:
        logger.exception("AI assistant request failed")
        _add_log("ERROR", "AI assistant request failed", detail=str(e))
        return {"status": "error", "message": f"AI assistant request failed: {e}"}
    if result.get("tools_used"):
        _add_log("INFO", "AI assistant used " + ", ".join(result["tools_used"]))
    return result


async def _startup_refresh():
    """Background scan for new releases at startup (no SSE client attached).

    Mirrors the /api/check logic: one pass over all artists plus a single
    retry pass for transient failures. Progress lands in the Scan Logs.
    """
    return await _bind_services()._startup_refresh()


async def _startup_refresh_impl():
    service = _bind_services()
    artists = db.get_all_artists(include_archived=False)
    if not artists:
        return
    _add_log("INFO", f"Startup refresh: checking {len(artists)} artist(s) for new releases...")
    total_new = 0
    failed: list[dict] = []
    sem = asyncio.Semaphore(SCAN_CONCURRENCY)

    async def run_one(artist: dict):
        async with sem:
            try:
                return artist, await service._fetch_artist_new_titles(artist), True
            except Exception as e:
                _add_log("ERROR", "Startup refresh failed, will retry at the end",
                         artist=artist["name"], detail=service._error_message(e))
                failed.append(artist)
                return artist, [], False

    async def run_retry(artist: dict):
        try:
            return artist, await service._fetch_artist_new_titles(artist), True
        except Exception as e:
            _add_log("ERROR", "Startup refresh failed again, skipping",
                     artist=artist["name"], detail=service._error_message(e))
            return artist, [], False

    for coro in asyncio.as_completed([run_one(a) for a in artists]):
        artist, rows, ok = await coro
        if not ok:
            continue
        _add_log("INFO", f"Checked OK - {len(rows)} new release(s)", artist=artist["name"])
        total_new += len(rows)
    for artist in list(failed):
        _, rows, ok = await run_retry(artist)
        if not ok:
            continue
        failed.remove(artist)
        _add_log("INFO", f"Checked OK on retry - {len(rows)} new release(s)", artist=artist["name"])
        total_new += len(rows)
    await service._dedupe_releases()
    _add_log("INFO", f"Startup refresh complete. Found {total_new} new release(s).")


# The database snapshot is only written at startup; keep a portable artist
# list snapshot fresh while the app runs for days at a time.
ARTIST_BACKUP_INTERVAL_SECONDS = 24 * 60 * 60


async def _periodic_artist_backup():
    """Write an artist JSON snapshot to BACKUP/ once a day."""
    while True:
        await asyncio.sleep(ARTIST_BACKUP_INTERVAL_SECONDS)
        try:
            path = db.backup_artists_json()
        except Exception as e:
            _add_log("WARNING", "Could not save artist list snapshot",
                     detail=str(e) or repr(e))
            continue
        if path:
            _add_log("INFO", f"Artist list snapshot saved to {path}")


# Compress static assets, HTML and JSON responses. SSE endpoints must stay
# unencoded: Starlette's GZip middleware compresses streaming chunks without
# flushing, which would buffer and delay live check/assistant updates.
class _SelectiveGZipMiddleware:
    _BYPASS_PATHS = {"/api/check", "/api/assistant/chat"}

    def __init__(self, app, minimum_size: int = 500):
        self.app = app
        self.gzip_app = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path") not in self._BYPASS_PATHS:
            await self.gzip_app(scope, receive, send)
        else:
            await self.app(scope, receive, send)


def _add_log(level: str, message: str, artist: str = "", detail: str = ""):
    """Add a log entry to the shared UI log store (also mirrors to console)."""
    logstore.add_log(level, message, artist=artist, detail=detail)


def _bind_services():
    """Bind shared services for lifespan startup tasks."""
    global _svc
    if _svc is None:
        from . import services as _svc_mod
        _svc = _svc_mod
    return _svc

# --- Setup application logging ---
logger = logging.getLogger("music-release-tracker")
logger.setLevel(logging.INFO)
logstore.attach_handler("music-release-tracker")

FEED_PAGE_SIZE = 60
FEED_PAGE_MAX = 200
HIDDEN_REASONS = ("manual", "dedup_title", "dedup_track", "dedup_ai", "unknown")
UNSEEN_BUCKETS = ("recent", "catalogue")
RELEASE_SOURCES = ("musicbrainz", "itunes", "bandcamp", "soundcloud", "deezer")
CALENDAR_REMINDER_VALUES = ("none", "day_before", "release_day", "both")
MB_LINKS_CACHE_PREFIX = "mb_links:v2"
_source_backfill_state = {"running": False, "total": 0, "processed": 0, "filled": 0,
                          "links_added": 0, "confirmed": 0, "failed": 0,
                          "started_at": "", "finished_at": ""}
_source_backfill_task = None
_source_backfill_scheduled: set = set()
_ai_dedup_state = {"running": False, "started_at": "", "finished_at": "", "summary": None}
_ASSISTANT_MAX_ROUNDS = 8
_ASSISTANT_MAX_HISTORY = 30
_ASSISTANT_MAX_HISTORY_CHARS = 48000
_ASSISTANT_MAX_MESSAGE_CHARS = 12000
_ASSISTANT_MAX_CONTEXT_CHARS = 2000
_ASSISTANT_REASONING_CHARS = 6000
_ASSISTANT_TRACE_RESULT_CHARS = 2000
_assistant_llm_sem = asyncio.Semaphore(1)
DEDUP_POLICY_VERSION = 6
SCAN_CONCURRENCY = 5
_svc = None  # bound to mrt_app.services on startup
app.add_middleware(_SelectiveGZipMiddleware, minimum_size=500)
app.mount("/static", StaticFiles(directory="static"), name="static")

# Workaround for Jinja2 3.1.x cache bug: use a simple dict cache instead of the broken LRU cache
templates = Jinja2Templates(directory="templates")
templates.env.cache = {}

# --- Request models ---

class ArtistSearchRequest(BaseModel):
    query: str
    source: str = ""  # empty = search both
    sources: list[str] | None = None  # platform filter; None = every enabled source

class ArtistAddRequest(BaseModel):
    source: str  # musicbrainz, itunes, soundcloud, bandcamp, or deezer
    id: str  # source ID, permalink, host, or Deezer artist ID/URL
    name: str
    disambiguation: str = ""
    artist_id: int | None = None  # explicit link target (link-source modal)
    bandcamp_band_id: str | None = None  # avoids re-resolving the artist page
    force: bool = False  # confirmed "replace + unlink from old owner" retry

class iTunesArtistSearchRequest(BaseModel):
    query: str
    country: str = "us"


class MbSubmissionOpenedRequest(BaseModel):
    ids: list[int] | None = None

_ASSISTANT_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")

_ASSISTANT_WS_RE = re.compile(r"\s+")

_ASSISTANT_NON_CACHEABLE_TOOLS = frozenset({
    "run_note_backfill",
    "get_note_backfill_status",
    "run_release_check",
    "get_release_check_status",
    "find_dedup_candidates",
    "list_dedup_suggestions",
    "run_ai_dedup",
    "get_ai_dedup_status",
    "run_regular_dedup",
})

_ASSISTANT_CARD_CLAIM_RE = re.compile(
    r"(?:"
    r"\b(?:i(?:'ve| have)?|i\s+just)\s+(?:now\s+)?(?:successfully\s+|correctly\s+)?"
    r"(?:created|proposed|shown|show(?:ed)?|displayed|added|triggered|"
    r"generated|presented|re-?proposed|put|placed)\b[^.\n]{0,100}\bcards?\b"
    r"|\b(?:cards?)\s+(?:are|is|should\s+be|will\s+be|were)\s+(?:now\s+)?"
    r"(?:visible|shown|displayed|ready|generated|rendered|presented|available|in\s+the\s+chat|above|below)\b"
    r"|\b(?:created|proposed|shown|displayed|triggered|generated|presented)\s+"
    r"(?:the\s+)?(?:next\s+)?(?:batch\s+of\s+)?(?:\d+\s+)?"
    r"(?:duplicate[- ]hide\s+|confirmation\s+|proposal\s+|dedup\s+)?cards?\b"
    r"|\bhere\s+(?:are|is)\b[^.\n]{0,50}\bcards?\b"
    r"|\bcards?\s+(?:for|in)\s+the\s+chat\b"
    r")",
    re.IGNORECASE,
)

_ASSISTANT_CARD_CLAIM_NEGATION_RE = re.compile(
    r"\b(?:no|not|never|nothing|without|failed|fail|couldn't|could not|"
    r"can't|cannot|didn't|did not|don't|do not|won't|would|if|should)\b",
    re.IGNORECASE,
)

_ASSISTANT_ASK_PROPOSE_RE = re.compile(
    r"(?:"
    r"\b(?:should|shall|may|can)\s+i\b"
    r"|\bwould\s+you\s+(?:like|want)\s+me\s+to\b"
    r"|\bdo\s+you\s+want\s+me\s+to\b"
    r"|\bwant\s+me\s+to\b"
    r"|\blet\s+me\s+know\s+if\s+you(?:'d|\s+would)\s+like\s+me\s+to\b"
    r")[^.\n?]{0,110}\b(?:"
    r"propose|create|show|make|generate|turn|display|add|go\s+ahead"
    r")\b",
    re.IGNORECASE,
)


def run():
    """Start the uvicorn server after resolving the listening port."""
    import uvicorn

    global PORT
    preferred = _preferred_port()
    PORT = _find_free_port(preferred)
    if PORT != preferred:
        print(f"\n  Port {preferred} is unavailable (reserved or in use); "
              f"using {PORT} instead.")
    print("\n  Music Release Tracker")
    print(f"  Running at http://{HOST}:{PORT}\n")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
