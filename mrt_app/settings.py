from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import date, datetime, timezone
from typing import Optional
from urllib.parse import quote, unquote, urlparse

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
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

from . import services as svc
MAX_DEDUP_DATE_WINDOW = svc.MAX_DEDUP_DATE_WINDOW
from .services import (
    _add_log as _log,
    _artist_link_confirmation_flags, _artist_missing_source_links, _artist_sources,
    _assistant_ai_dedup_status, _assistant_chat_events, _assistant_note_backfill_status,
    _assistant_release_check_status, _assistant_run_ai_dedup, _assistant_run_note_backfill,
    _assistant_run_regular_dedup, _assistant_run_release_check,
    _assistant_search_artist_sources,
    _backfill_artist_source_links, _backfill_sc_tracklists, _backfill_sc_urls,
    _backfill_tracklists, _begin_release_check_state, _calendar_reminders,
    _calendar_upcoming_releases, _check_one_artist, _clean_assistant_context,
    _clean_assistant_history, _confirm_dedup_hide, _decode_cursor,
    _dedup_date_window, _dedup_priority_stale, _dedupe_releases,
    _dismiss_dedup_pair, _duplicate_superset_tracks, _enabled_sources,
    _encode_cursor, _error_message, _fetch_artist_mb_links,
    _fetch_artist_new_titles, _fetch_source_tracks, _fetch_tracklists_parallel,
    _fill_tracks_from_stored_titles, _get_artist_catalog, _iter_check_events,
    _missing_note_payload, _note_backfill_reason_counts, _note_backfill_snapshot,
    _normalize_group_cursor, _normalize_name, _normalize_source_filter,
    _norm_bandcamp_host, _norm_soundcloud_slug, _record_release_check_event,
    _reapply_dedup_ai_direction, _release_check_snapshot,
    _release_filter_args, _release_row_after_cursor, _resolve_bandcamp_band_id,
    _resolve_external_artist, _resolve_link_artist, _resolve_spotify_artist,
    _restore_dedup_hidden, _run_assistant_chat, _run_note_backfill,
    _run_release_check_background, _run_source_backfill, _sse,
    _start_ai_dedup, _start_background_release_check, _start_note_backfill,
    _start_source_backfill, _store_deezer_releases, _stored_track_titles,
    _source_backfill_snapshot, _titles_match, _track_length,
    _tracklist_is_complete, _undo_dedup_hide, _upstream_error_status,
    _valid_http_url, _wait_ai_dedup, _wait_note_backfill,
    _wait_release_check, _wait_for_scan_idle, _ai_dedup_tool_payload,
    _assistant_run_regular_dedup, _artist_link_confirmation_flags,
)
from .core import (
        app, templates, logger, _add_log, HOST, DEFAULT_PORT, PORT, _valid_port,
        FEED_PAGE_SIZE, FEED_PAGE_MAX, HIDDEN_REASONS, UNSEEN_BUCKETS,
        RELEASE_SOURCES, CALENDAR_REMINDER_VALUES,
        MB_LINKS_CACHE_PREFIX,
        _source_backfill_state, _source_backfill_task,
        _source_backfill_scheduled,
        _ai_dedup_state,
        _ASSISTANT_MAX_ROUNDS,
        _assistant_llm_sem, _ASSISTANT_MAX_HISTORY, _ASSISTANT_MAX_HISTORY_CHARS,
        _ASSISTANT_MAX_MESSAGE_CHARS, _ASSISTANT_MAX_CONTEXT_CHARS,
        _ASSISTANT_REASONING_CHARS, _ASSISTANT_TRACE_RESULT_CHARS,
        _ASSISTANT_CONTROL_RE, _ASSISTANT_WS_RE, _ASSISTANT_NON_CACHEABLE_TOOLS,
        _ASSISTANT_CARD_CLAIM_RE, _ASSISTANT_CARD_CLAIM_NEGATION_RE,
        _ASSISTANT_ASK_PROPOSE_RE,
    )


@app.get("/api/settings")
async def get_settings():
    """Return all settings."""
    settings = db.get_all_settings()
    settings.setdefault("port", str(DEFAULT_PORT))
    settings.setdefault("calendar_reminder", "none")
    settings.setdefault("startup_artist_filter", "all")
    settings.setdefault("theme", "warm")
    settings.setdefault("custom_theme", "")
    settings.setdefault("llm_base_url", llm.DEFAULT_BASE_URL)
    settings.setdefault("llm_model", "")
    settings.setdefault("llm_api_key", "")
    settings.setdefault("llm_timeout", str(llm.DEFAULT_TIMEOUT))
    settings.setdefault("llm_max_tokens", str(llm.DEFAULT_MAX_TOKENS))
    settings.setdefault("llm_max_tokens_enabled", "1")
    settings.setdefault("llm_context_window", str(llm.DEFAULT_CONTEXT_WINDOW))
    settings.setdefault("llm_note_backfill", "0")
    settings.setdefault("web_search_backend", websearch.DEFAULT_BACKEND)
    settings.setdefault("searxng_url", websearch.DEFAULT_SEARXNG_URL)
    settings.setdefault("webhook_url", "")
    settings.setdefault("webhook_on_scan", "0")
    settings.setdefault("webhook_release_day", "0")
    settings.setdefault("webhook_secret", "")
    settings.setdefault("llm_dedup_suggestions", "0")
    # Never send stored secrets back to the browser; expose only presence flags.
    settings["llm_api_key_set"] = "1" if str(settings.get("llm_api_key") or "").strip() else "0"
    settings["llm_api_key"] = ""
    settings["webhook_secret_set"] = "1" if str(settings.get("webhook_secret") or "").strip() else "0"
    settings["webhook_secret"] = ""
    return settings


@app.post("/api/settings")
async def save_settings(request: Request):
    """Save settings."""
    try:
        body = await request.json()
    except Exception:
        return {"status": "error", "message": "Invalid JSON request body"}
    if not isinstance(body, dict):
        return {"status": "error", "message": "Invalid request body"}
    for key, value in body.items():
        # Dedup lists/priority have dedicated endpoints (JSON); skip here to
        # avoid storing a Python-repr string accidentally.
        if key in ("dedup_ignores", "explicit_map", "source_priority"):
            continue
        # Secrets are write-only: a blank/absent value keeps the saved secret.
        if key in ("llm_api_key", "webhook_secret"):
            if not isinstance(value, str):
                continue
            value = value.strip()
            if not value or len(value) > 1000:
                continue
            db.set_setting(key, value)
            continue
        if key == "dedup_date_window":
            try:
                value = max(0, min(int(value), MAX_DEDUP_DATE_WINDOW))
            except (TypeError, ValueError):
                continue
        if key == "port":
            port = _valid_port(value)
            if port is None:
                continue
            value = str(port)
        if key == "calendar_reminder":
            if str(value) not in CALENDAR_REMINDER_VALUES:
                continue
            value = str(value)
        if key == "startup_artist_filter":
            if str(value) not in ("all", "favorites"):
                continue
            value = str(value)
        if key == "theme":
            if not isinstance(value, str) or len(value) > 40:
                continue
            value = value.strip()
        if key == "custom_theme":
            if not isinstance(value, str) or len(value) > 20000:
                continue
            if value != "":
                try:
                    parsed_theme = json.loads(value)
                except (TypeError, ValueError):
                    continue
                if not isinstance(parsed_theme, dict):
                    continue
            value = str(value)
        if key == "llm_base_url":
            checked = _valid_http_url(value)
            if checked is None:
                continue
            value = checked
        if key == "llm_model":
            if not isinstance(value, str):
                continue
            value = value.strip()
            if len(value) > 200:
                continue
            value = str(value)
        if key == "llm_timeout":
            try:
                timeout = int(float(str(value).strip()))
            except (TypeError, ValueError):
                continue
            value = str(max(llm.MIN_TIMEOUT, min(timeout, llm.MAX_TIMEOUT)))
        if key == "llm_max_tokens":
            try:
                max_tokens = int(float(str(value).strip()))
            except (TypeError, ValueError):
                continue
            value = str(
                max(llm.MIN_MAX_TOKENS, min(max_tokens, llm.MAX_MAX_TOKENS))
            )
        if key == "llm_max_tokens_enabled":
            value = "1" if str(value).strip().lower() in (
                "1", "true", "yes", "on",
            ) else "0"
        if key == "llm_context_window":
            try:
                window = int(float(str(value).strip()))
            except (TypeError, ValueError):
                continue
            value = str(
                max(llm.MIN_CONTEXT_WINDOW, min(window, llm.MAX_CONTEXT_WINDOW))
            )
        if key == "llm_note_backfill":
            value = "1" if str(value).strip().lower() in (
                "1", "true", "yes", "on",
            ) else "0"
        if key == "llm_dedup_suggestions":
            value = "1" if str(value).strip().lower() in (
                "1", "true", "yes", "on",
            ) else "0"
        if key in ("webhook_on_scan", "webhook_release_day"):
            value = "1" if str(value).strip().lower() in (
                "1", "true", "yes", "on",
            ) else "0"
        if key == "webhook_url":
            if not isinstance(value, str):
                continue
            value = value.strip()
            if len(value) > 1000:
                continue
            if value:
                parsed = urlparse(value)
                if parsed.scheme not in ("http", "https") or not parsed.netloc:
                    continue
            value = str(value)
        if key == "web_search_backend":
            if str(value).strip().lower() not in websearch.BACKENDS:
                continue
            value = str(value).strip().lower()
        if key == "searxng_url":
            checked = _valid_http_url(value)
            if checked is None:
                continue
            value = checked
        db.set_setting(key, str(value))
    return {"status": "ok"}


@app.post("/api/webhook/test")
async def test_webhook():
    """Send a canned 'test' payload to the configured webhook URL."""
    cfg = webhook.get_webhook_config()
    if not cfg["url"]:
        return JSONResponse(
            status_code=400,
            content={"status": "error", "message": "Set a webhook URL first."},
        )
    status, detail = await webhook.post_webhook("test", [])
    if 200 <= status < 300:
        return {"status": "ok", "http_status": status}
    return JSONResponse(
        status_code=502,
        content={"status": "error", "message": detail or f"HTTP {status}"},
    )


@app.get("/api/settings/dedup-ignores")
async def get_dedup_ignores():
    """Return user-defined title suffixes ignored for duplicate detection."""
    return {"ignores": db.get_dedup_ignores(), "defaults": db.DEFAULT_DEDUP_IGNORES}


@app.put("/api/settings/dedup-ignores")
async def put_dedup_ignores(request: Request):
    """Replace the title ignore list (validated, deduped)."""
    body = await request.json()
    ignores = body.get("ignores", [])
    if not isinstance(ignores, list):
        return {"status": "error", "message": "ignores must be a list"}
    cleaned = db.set_dedup_ignores(ignores)
    return {"status": "ok", "ignores": cleaned}


@app.get("/api/settings/explicit-map")
async def get_explicit_map():
    """Return user-defined [censored, clean] pairs for duplicate detection."""
    return {"mappings": db.get_explicit_map(), "defaults": db.DEFAULT_EXPLICIT_MAP}


@app.put("/api/settings/explicit-map")
async def put_explicit_map(request: Request):
    """Replace the explicit-word mapping list (validated, deduped)."""
    body = await request.json()
    mappings = body.get("mappings", [])
    if not isinstance(mappings, list):
        return {"status": "error", "message": "mappings must be a list"}
    cleaned = db.set_explicit_map(mappings)
    return {"status": "ok", "mappings": cleaned}


@app.get("/api/settings/source-priority")
async def get_source_priority():
    """Return the configured dedup survivor order and the default."""
    return {
        "priority": db.get_source_priority(),
        "defaults": db.DEFAULT_SOURCE_PRIORITY,
    }


@app.put("/api/settings/source-priority")
async def put_source_priority(request: Request):
    """Replace source priority and re-apply dedup immediately."""
    try:
        body = await request.json()
    except Exception:
        return {"status": "error", "message": "Invalid JSON request body"}
    if not isinstance(body, dict):
        return {"status": "error", "message": "Invalid request body"}
    try:
        cleaned = db.clean_source_priority(body.get("priority"))
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    db.set_source_priority(cleaned)
    result = await _dedupe_releases()
    return {"status": "ok", "priority": db.get_source_priority(), "dedupe": result}


@app.post("/api/dedup")
async def run_dedup():
    """Run deduplication manually on all existing releases."""
    return await _dedupe_releases()


@app.post("/api/dedup-suggestions/run")
async def run_dedup_suggestions():
    """Generate AI duplicate suggestions (gated on the setting + assistant)."""
    if db.get_all_settings().get("llm_dedup_suggestions") != "1":
        return {"status": "error",
                "message": "Enable 'AI dedup suggestions' first."}
    if not llm.is_configured():
        return {"status": "error",
                "message": "Configure the AI assistant first."}
    return {"status": "ok", **_start_ai_dedup()}


@app.get("/api/dedup-suggestions")
async def list_dedup_suggestions():
    """All suggestions (any status) with embedded release rows + counts."""
    suggestions = []
    for row in db.get_dedup_suggestions():
        item = dict(row)
        item["status_label"] = db.dedup_suggestion_status_label(item.get("status"))
        item["not_duplicate"] = (
            item.get("status") == db.DEDUP_SUGGESTION_DISMISSED
        )
        suggestions.append(item)
    counts = {
        name: db.count_dedup_suggestions(name)
        for name in (
            db.DEDUP_SUGGESTION_PENDING,
            db.DEDUP_SUGGESTION_CONFIRMED,
            db.DEDUP_SUGGESTION_DISMISSED,
            db.DEDUP_SUGGESTION_STALE,
        )
    }
    counts["not_duplicate"] = counts[db.DEDUP_SUGGESTION_DISMISSED]
    counts["all"] = db.count_dedup_suggestions()
    return {
        "running": _ai_dedup_state["running"],
        "summary": _ai_dedup_state["summary"],
        "suggestions": suggestions,
        "counts": counts,
    }


class DedupProposalConfirmRequest(BaseModel):
    suggestion_id: int | None = None
    release_a_id: int | None = None
    release_b_id: int | None = None


@app.post("/api/dedup-suggestions/{suggestion_id}/confirm")
async def confirm_dedup_suggestion(suggestion_id: int):
    """Hide the suggested release after re-validating the pair. Never silent:
    a stale pair is marked stale instead of hidden."""
    return _confirm_dedup_hide(suggestion_id, None, None)


@app.post("/api/dedup-proposals/confirm")
async def confirm_dedup_proposal(body: DedupProposalConfirmRequest):
    """Confirm an assistant dedup-hide card (stored suggestion or pair)."""
    if body.suggestion_id:
        return _confirm_dedup_hide(body.suggestion_id, None, None)
    if body.release_a_id is None or body.release_b_id is None:
        return {
            "status": "error",
            "message": "Provide suggestion_id or both release_a_id and release_b_id.",
        }
    return _confirm_dedup_hide(None, body.release_a_id, body.release_b_id)


class DedupProposalDismissRequest(BaseModel):
    suggestion_id: int | None = None
    release_a_id: int | None = None
    release_b_id: int | None = None


@app.post("/api/dedup-suggestions/{suggestion_id}/dismiss")
async def dismiss_dedup_suggestion(suggestion_id: int):
    """Dismiss a suggestion as Not a duplicate; both releases stay visible."""
    suggestion = db.get_dedup_suggestion(suggestion_id)
    if suggestion is None:
        return {"status": "error", "message": "Suggestion not found."}
    if suggestion["status"] != db.DEDUP_SUGGESTION_PENDING:
        return {"status": "error", "message": "Suggestion is no longer pending."}
    return _dismiss_dedup_pair(suggestion_id, None, None)


@app.post("/api/dedup-proposals/dismiss")
async def dismiss_dedup_proposal(body: DedupProposalDismissRequest):
    """Dismiss an assistant dedup-hide card (stored suggestion or pair)."""
    if body.suggestion_id:
        return _dismiss_dedup_pair(body.suggestion_id, None, None)
    return _dismiss_dedup_pair(
        None, body.release_a_id, body.release_b_id
    )


class DedupProposalUndoRequest(BaseModel):
    suggestion_id: int | None = None
    release_id: int | None = None
    release_a_id: int | None = None
    release_b_id: int | None = None


@app.post("/api/dedup-suggestions/{suggestion_id}/undo")
async def undo_dedup_suggestion(suggestion_id: int):
    """Re-open a confirmed/dismissed suggestion; restores a dedup-hidden
    release. Only confirmed/dismissed suggestions can be undone."""
    return _undo_dedup_hide(suggestion_id, None)


@app.post("/api/dedup-proposals/undo")
async def undo_dedup_proposal(body: DedupProposalUndoRequest):
    """Undo an assistant dedup-hide card (stored suggestion or heuristic
    pair). Never touches link/add-artist proposals."""
    if body.suggestion_id:
        return _undo_dedup_hide(body.suggestion_id, None)
    if body.release_a_id is not None and body.release_b_id is not None:
        return _undo_dedup_hide(
            None, None, body.release_a_id, body.release_b_id
        )
    if body.release_id is None:
        return {"status": "error",
                "message": "Provide suggestion_id, release pair or release_id."}
    return _undo_dedup_hide(None, body.release_id)
