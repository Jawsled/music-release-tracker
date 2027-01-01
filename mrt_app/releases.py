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
        app, templates, logger, _add_log, HOST, DEFAULT_PORT, PORT, _valid_port, MbSubmissionOpenedRequest,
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


@app.get("/api/releases")
async def list_releases(
    response: Response,
    artist_id: Optional[int] = Query(None),
    type: Optional[str] = Query(None),
    unseen_only: bool = Query(False),
    include_hidden: bool = Query(False),
    hidden_only: bool = Query(False),
    hidden_reason: str = Query(""),
    q: str = Query(""),
    when: str = Query(""),
    source: str = Query(""),
    unseen_bucket: str = Query(""),
    sort: str = Query("date"),
    limit: int = Query(FEED_PAGE_SIZE, ge=1, le=FEED_PAGE_MAX),
    cursor: str = Query(""),
    favorites: bool = Query(False),
):
    when = when if when in ("upcoming", "month") else ""
    sort = sort if sort in ("date", "recent", "artist") else "date"
    filters = _release_filter_args(
        artist_id=artist_id,
        type=type,
        unseen_only=unseen_only,
        include_hidden=include_hidden,
        hidden_only=hidden_only,
        hidden_reason=hidden_reason,
        q=q,
        when=when,
        source=source,
        unseen_bucket=unseen_bucket,
        favorites_only=favorites,
    )
    raw_cursor = _decode_cursor(cursor)
    if filters["include_hidden"] or filters["hidden_only"]:
        # Hidden/raw views keep every row distinct so reasons and restore
        # actions remain per-release; collaboration folding is feed-only.
        releases = db.get_releases(
            **filters, sort=sort, limit=limit, cursor=raw_cursor
        )
        # Hidden duplicates of MB entries (chains included) are not
        # candidates either; flag them locally, no MusicBrainz call.
        db.annotate_musicbrainz_duplicates(releases)
        db.annotate_duplicate_covers(releases)
        total = db.count_releases(**filters)
        next_cursor = (
            _encode_cursor(releases[-1], sort)
            if len(releases) == limit and releases else ""
        )
    else:
        # Fold cross-artist copies of the same collaboration release into one
        # visual card. The grouped full set is cached per DB revision, so
        # paging and filter toggles reuse it instead of regrouping all rows;
        # copies split across page boundaries still combine.
        grouped, total = db.get_grouped_releases(**filters, sort=sort)
        today = date.today().isoformat()
        group_cursor = _normalize_group_cursor(raw_cursor, sort, today)
        if group_cursor:
            remaining = [
                row for row in grouped
                if _release_row_after_cursor(row, group_cursor, sort, today)
            ]
        else:
            remaining = grouped
        # Copy the page rows (and folded collaboration members) before
        # annotating/stripping fields: the cache shares row dicts across
        # requests.
        releases = []
        for row in remaining[:limit]:
            copied = dict(row)
            members = copied.get("collab_members")
            if isinstance(members, list):
                copied["collab_members"] = [
                    dict(member) if isinstance(member, dict) else member
                    for member in members
                ]
            releases.append(copied)
        # Local candidacy check: suppress the Submit button when the DB
        # already holds a MusicBrainz duplicate (hidden or role-reversed).
        # One batched local query — MusicBrainz is never contacted here.
        db.annotate_musicbrainz_duplicates(releases)
        db.annotate_duplicate_covers(releases)
        next_cursor = (
            _encode_cursor(releases[-1], sort)
            if len(remaining) > limit and releases else ""
        )
    # X-Total-Count lets the UI show "N of M"; X-Next-Cursor (empty on the
    # last page) tells it whether to keep paging.
    response.headers["X-Total-Count"] = str(total)
    response.headers["X-Next-Cursor"] = next_cursor
    for release in releases:
        release.pop("artist_sort_key", None)
    return releases


@app.get("/api/releases/unseen_counts")
async def release_unseen_counts(
    artist_id: Optional[int] = Query(None),
    type: Optional[str] = Query(None),
    hidden_only: bool = Query(False),
    hidden_reason: str = Query(""),
    q: str = Query(""),
    when: str = Query(""),
    source: str = Query(""),
    favorites: bool = Query(False),
):
    """Unseen counts split into recent releases vs older catalogue."""
    filters = _release_filter_args(
        artist_id=artist_id,
        type=type,
        unseen_only=True,
        include_hidden=hidden_only,
        hidden_only=hidden_only,
        hidden_reason=hidden_reason,
        q=q,
        when=when,
        source=source,
        favorites_only=favorites,
    )
    return db.unseen_bucket_counts(
        artist_id=filters["artist_id"],
        release_type=filters["release_type"],
        hidden_only=filters["hidden_only"],
        hidden_reason=filters["hidden_reason"],
        q=filters["q"],
        when=filters["when"],
        source=filters["source"],
        favorites_only=filters["favorites_only"],
    )


@app.get("/api/releases/hidden_counts")
async def release_hidden_counts(
    artist_id: Optional[int] = Query(None),
    type: Optional[str] = Query(None),
    unseen_only: bool = Query(False),
    q: str = Query(""),
    when: str = Query(""),
    source: str = Query(""),
    unseen_bucket: str = Query(""),
    favorites: bool = Query(False),
):
    """Hidden-release counts per reason, narrowed by the other active filters."""
    filters = _release_filter_args(
        artist_id=artist_id,
        type=type,
        unseen_only=unseen_only,
        include_hidden=True,
        hidden_only=True,
        hidden_reason="",
        q=q,
        when=when,
        source=source,
        unseen_bucket=unseen_bucket,
        favorites_only=favorites,
    )
    return db.hidden_reason_counts(
        artist_id=filters["artist_id"],
        release_type=filters["release_type"],
        unseen_only=filters["unseen_only"],
        q=filters["q"],
        when=filters["when"],
        source=filters["source"],
        unseen_bucket=filters["unseen_bucket"],
        favorites_only=filters["favorites_only"],
    )


class BulkUnhideRequest(BaseModel):
    ids: list[int] | None = None
    all_matching: bool = False
    artist_id: Optional[int] = None
    type: Optional[str] = None
    unseen_only: bool = False
    hidden_reason: str = ""
    q: str = ""
    when: str = ""
    source: str = ""
    unseen_bucket: str = ""


@app.post("/api/releases/bulk_unhide")
async def bulk_unhide_releases(body: BulkUnhideRequest):
    """Unhide selected releases or every hidden row matching active filters."""
    if body.all_matching:
        filters = _release_filter_args(
            artist_id=body.artist_id,
            type=body.type,
            unseen_only=body.unseen_only,
            include_hidden=True,
            hidden_only=True,
            hidden_reason=body.hidden_reason,
            q=body.q,
            when=body.when,
            source=body.source,
            unseen_bucket=body.unseen_bucket,
        )
        count = db.unhide_releases_matching(
            artist_id=filters["artist_id"],
            release_type=filters["release_type"],
            unseen_only=filters["unseen_only"],
            hidden_reason=filters["hidden_reason"],
            q=filters["q"],
            when=filters["when"],
            source=filters["source"],
            unseen_bucket=filters["unseen_bucket"],
        )
    else:
        count = db.unhide_releases_by_ids(body.ids or [])
    return {"status": "ok", "unhidden": count}


@app.get("/api/calendar.ics")
async def calendar_ics(
    artist_id: Optional[int] = Query(None),
    type: Optional[str] = Query(None),
    q: str = Query(""),
    source: str = Query(""),
    release_id: Optional[int] = Query(None),
):
    """Subscribe to / download upcoming visible releases (or one release) as .ics."""
    if release_id is not None:
        row = db.get_release_with_artist(release_id)
        if not row or row.get("is_visible") == 0:
            return JSONResponse(
                status_code=404,
                content={"status": "error", "message": "Release not found."},
            )
        releases = [row]
        filename = "music-release-tracker-release.ics"
    else:
        releases = _calendar_upcoming_releases(artist_id, type, q, source)
        filename = "music-release-tracker-upcoming.ics"
    events, _skipped = calendar_feed.partition_releases(releases)
    body = calendar_feed.build_ics(releases, reminders=_calendar_reminders())
    return Response(
        content=body,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, max-age=0, no-store",
            "X-Calendar-Events": str(len(events)),
        },
    )


@app.get("/api/calendar/info")
async def calendar_info(
    artist_id: Optional[int] = Query(None),
    type: Optional[str] = Query(None),
    q: str = Query(""),
    source: str = Query(""),
):
    """Event count and skipped partial dates for the current calendar filters."""
    releases = _calendar_upcoming_releases(artist_id, type, q, source)
    events, skipped = calendar_feed.partition_releases(releases)
    return {
        "events": len(events),
        "skipped_partial": len(skipped),
        "reminders": _calendar_reminders(),
        "refresh_minutes": calendar_feed.REFRESH_MINUTES,
    }


@app.get("/api/artwork/download")
async def download_artwork(
    source: str = Query(""),
    mbid: str = Query(""),
    artwork_url: str = Query(""),
    size: int = Query(1000, ge=0, le=3000),
    artist: str = Query(""),
    title: str = Query(""),
):
    """Download a release cover at (or as close as possible to) `size`.

    size=0 means "largest available". The response carries the real image
    dimensions so the UI can report what it actually got.
    """
    result = await artwork.resolve(
        source=source,
        mbid=mbid,
        artwork_url=artwork_url,
        size=size or None,
    )
    if result is None:
        return JSONResponse(
            status_code=404,
            content={
                "status": "error",
                "message": "No artwork available for this release.",
            },
        )

    filename = artwork.build_filename(
        artist, title, result.width, result.height, result.content_type
    )
    headers = {
        "Content-Disposition": artwork.content_disposition(filename),
        "Cache-Control": "private, max-age=0, no-store",
    }
    if result.width and result.height:
        headers["X-Image-Width"] = str(result.width)
        headers["X-Image-Height"] = str(result.height)
    return Response(
        content=result.data,
        media_type=result.content_type,
        headers=headers,
    )


@app.get("/api/covers/{mbid}")
async def get_release_cover(mbid: str):
    """Serve a Cover Art Archive image, cached on disk.

    Returns 404 when the release group has no cover (also cached, so the
    browser's onerror fallback doesn't trigger a fresh upstream request on
    every feed load).
    """
    result = await covers.get_cover(mbid)
    if result is None:
        # The server already caches "no cover" on disk; keep browsers from
        # pinning a 404 so newly uploaded artwork appears on the next load.
        return Response(
            status_code=404,
            headers={"Cache-Control": "no-store"},
        )
    data, content_type = result
    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": "public, max-age=604800"},
    )


@app.post("/api/releases/{release_id}/seen")
async def mark_seen(release_id: int):
    db.mark_release_seen(release_id)
    return {"status": "ok"}


@app.post("/api/releases/{release_id}/hide")
async def hide_release(release_id: int):
    db.set_release_visible(release_id, False)
    return {"status": "hidden"}


@app.post("/api/releases/{release_id}/unhide")
async def unhide_release(release_id: int):
    db.set_release_visible(release_id, True)
    return {"status": "visible"}


@app.post("/api/releases/all_seen")
async def mark_all_seen(
    artist_id: Optional[int] = Query(None),
    type: Optional[str] = Query(None),
    unseen_only: bool = Query(False),
    include_hidden: bool = Query(False),
    hidden_only: bool = Query(False),
    hidden_reason: str = Query(""),
    q: str = Query(""),
    when: str = Query(""),
    source: str = Query(""),
    unseen_bucket: str = Query(""),
    favorites: bool = Query(False),
    date_from: str = Query(""),
    date_to: str = Query(""),
):
    filters = _release_filter_args(
        artist_id=artist_id,
        type=type,
        # The action is deliberately a seen-action, not a feed visibility filter:
        # never rewrite rows that were already notified, even when the feed shows them.
        unseen_only=True,
        include_hidden=include_hidden,
        hidden_only=hidden_only,
        hidden_reason=hidden_reason,
        q=q,
        when=when,
        source=source,
        unseen_bucket=unseen_bucket,
        favorites_only=favorites,
    )
    # mark_releases_seen_in_scope already forces unseen_only=True internally;
    # _release_filter_args returns that key for feed queries, but the DB bulk
    # helper does not accept it as a keyword argument.
    filters.pop("unseen_only", None)
    filters["date_from"] = date_from.strip()
    filters["date_to"] = date_to.strip()
    changed_ids = db.mark_releases_seen_in_scope(**filters)
    return {"status": "ok", "changed": len(changed_ids), "ids": changed_ids}


class BulkSeenUndoRequest(BaseModel):
    ids: list[int]


@app.post("/api/releases/all_seen/undo")
async def undo_all_seen(request: BulkSeenUndoRequest):
    changed_ids = db.unmark_releases_seen(request.ids)
    return {"status": "ok", "changed": len(changed_ids), "ids": changed_ids}


@app.get("/api/unseen_count")
async def get_unseen_count():
    count = db.get_unseen_count()
    return {"count": count}


@app.get("/api/releases/{release_id}/tracks")
async def get_release_tracks(release_id: str, source: str = ""):
    """Fetch and return tracklist for a release.

    Routes to the matching source API (MusicBrainz, iTunes, Bandcamp,
    SoundCloud or Deezer) based on the release source. ``source`` optionally
    scopes the lookup when numeric IDs collide across sources.
    On upstream failure (e.g. MusicBrainz 503) returns an empty tracklist
    with an `error` message and a 502/503/504 status instead of raising.

    If a dedup-hidden duplicate of this release carries a strictly fuller
    tracklist (see ``_duplicate_superset_tracks``), that list is served
    instead and ``tracklist_source`` names its source; the frontend labels
    the section "via <source>". ``tracklist_source`` is null when the
    release's own source list is served.
    """
    # Look up release to determine source and artist
    release = db.get_release_by_id(release_id, source or None)
    if not release:
        return {"mbid": release_id, "tracks": []}

    artist_id = release["artist_id"]

    # Fetch tracks from the appropriate API. Cached per release row so repeat
    # expansions (this session or after a restart) are a local read; the failure
    # handling below still sees the original upstream exception.
    async def _fetch_tracks() -> list[dict]:
        return await _fetch_source_tracks(release, release_id)

    try:
        tracks = await cache.cached(
            f"tracks:{release['id']}",
            cache.tracks_ttl(release.get("release_date") or ""),
            _fetch_tracks,
            validate=_tracklist_is_complete,
        )
    except Exception as e:
        msg = _error_message(e)
        logger.warning(f"Tracklist fetch failed for {release_id}: {msg}")
        return JSONResponse(
            status_code=_upstream_error_status(e),
            content={"mbid": release_id, "tracks": [], "error": msg},
        )
    tracks = _fill_tracks_from_stored_titles(tracks, release)
    # Learn the row's real track count from the fetched list. Older rows
    # stored before track_count existed (notably iTunes Singles, which can
    # contain 2-4 songs) and Deezer rows (whose artist album listing has no
    # track count) otherwise keep an unknown count and never show the
    # Tracklist expander on a fresh load.
    if tracks:
        db.update_release_track_count(release["id"], len(tracks))

    # A hidden duplicate may carry the fuller list (e.g. MusicBrainz slowly
    # filling in a pre-release album while Apple Music already has all
    # tracks). Serve the strict superset with attribution; it reverts
    # automatically once the primary source catches up.
    served_source = None
    fallback = await _duplicate_superset_tracks(release, tracks)
    if fallback is not None:
        tracks, served_source = fallback

    # Find all single titles locally for this artist
    single_titles: set[str] = set()
    raw_titles = db.get_artist_single_titles(artist_id)
    single_titles = {t.strip().lower() for t in raw_titles}

    # Annotate each track with has_single flag
    result_tracks = []
    for track in tracks:
        title_lower = track["title"].strip().lower()
        has_single = False
        if single_titles:
            if title_lower in single_titles:
                has_single = True
            else:
                for st in single_titles:
                    if _titles_match(title_lower, st):
                        has_single = True
                        break
        result_tracks.append({**track, "has_single": has_single})

    return {
        "mbid": release_id,
        "tracks": result_tracks,
        "tracklist_source": served_source,
    }


def _mb_submission_group_rows(anchor: dict, ids_value) -> list[dict]:
    """Resolve the anchor row plus requested grouped row ids, existing only."""
    ids: list[int] = []
    if isinstance(ids_value, str):
        raw_parts = ids_value.split(",")
    elif isinstance(ids_value, (list, tuple)):
        raw_parts = list(ids_value)
    else:
        raw_parts = []
    for part in raw_parts:
        try:
            number = int(str(part).strip())
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in ids:
            ids.append(number)
    if anchor["id"] not in ids:
        ids.insert(0, anchor["id"])
    rows: list[dict] = []
    for rid in ids:
        row = anchor if rid == anchor["id"] else db.get_release_with_artist(rid)
        if row:
            rows.append(row)
    return rows


async def _mb_submission_tracks(row: dict) -> tuple[list[dict], list[str]]:
    """Load seed tracks for a release without failing the whole preview."""
    warnings: list[str] = []
    fetched: list[dict] = []
    fetch_error = False
    source_label = mb_submission.source_label(row.get("source"))
    try:
        fetched = await cache.cached(
            f"tracks:{row['id']}",
            cache.tracks_ttl(row.get("release_date") or ""),
            lambda: _fetch_source_tracks(row, str(row["id"])),
            validate=_tracklist_is_complete,
        )
    except Exception as e:
        fetch_error = True
        warnings.append(
            f"Could not fetch the live tracklist from {source_label}: "
            f"{_error_message(e)}"
        )
    tracks = _fill_tracks_from_stored_titles(fetched, row)
    if fetch_error and tracks:
        warnings.append(
            "Using the stored track titles from this app instead of the live "
            "tracklist; some track lengths may be missing."
        )
    return tracks, warnings


@app.get("/api/releases/{release_id}/musicbrainz/preview")
async def preview_musicbrainz_submission(
    request: Request,
    release_id: int,
    ids: str = Query(""),
):
    """Build a MusicBrainz Release Editor seed and duplicate review payload.

    The release_id is the app's internal row id (numeric provider ids collide
    across sources). ``ids`` optionally lists the other rows in a grouped
    collaboration card so their artist credits and submission state travel
    with the card.
    """
    anchor = db.get_release_with_artist(release_id)
    if not anchor:
        raise HTTPException(status_code=404, detail="Release not found")

    group_rows = _mb_submission_group_rows(anchor, ids)
    for row in group_rows:
        if (row.get("source") or "").strip().lower() == "musicbrainz":
            raise HTTPException(
                status_code=409,
                detail="This release already exists in MusicBrainz; open its "
                       "MusicBrainz link instead of submitting a duplicate.",
            )
    # Local check first (no MusicBrainz call): a hidden or role-reversed
    # MusicBrainz duplicate of any group row means an entry already exists.
    if db.has_local_musicbrainz_duplicate(group_rows):
        raise HTTPException(
            status_code=409,
            detail="This release already has a MusicBrainz entry (local "
                   "duplicate found); open its MusicBrainz link instead of "
                   "submitting a duplicate.",
        )

    state = mb_submission.submission_state(group_rows)

    token = ""
    redirect_uri = ""
    if not state["submitted"]:
        token = db.create_mb_submission_pending([row["id"] for row in group_rows])
        if token:
            base = str(request.base_url).rstrip("/")
            redirect_uri = f"{base}/?mb_submit={quote(token, safe='')}"

    # Tracklist fetch (source API) and duplicate check (MusicBrainz) are
    # independent; run them together so neither waits on the other's pacing.
    (tracks, track_warnings), duplicates = await asyncio.gather(
        _mb_submission_tracks(anchor),
        mb_submission.find_duplicates(anchor, group_rows),
    )
    # Reuse an existing release group when the duplicate check found one for
    # this artist/title instead of always creating a new release group.
    release_group_mbid = mb_submission.pick_release_group_mbid(
        duplicates.get("matches") or []
    )
    seed, summary, seed_warnings = mb_submission.build_release_seed(
        anchor,
        group_rows,
        tracks,
        redirect_uri=redirect_uri,
        release_group_mbid=release_group_mbid,
    )
    warnings = [*track_warnings, *seed_warnings]
    source = (anchor.get("source") or "").strip().lower()
    direct_url = mb_submission.direct_source_url(anchor)

    return {
        "release_id": anchor["id"],
        "ids": [row["id"] for row in group_rows],
        "group": [
            {
                "id": row["id"],
                "source": row.get("source") or "",
                "title": row.get("title") or "",
                "artist_name": row.get("artist_name") or "",
                "artist_id": row.get("artist_id"),
            }
            for row in group_rows
        ],
        "source": {
            "source": source,
            "label": mb_submission.source_label(source),
            "direct_url": direct_url,
            "view_url": mb_submission.release_view_url(anchor),
        },
        "state": state,
        "can_submit": not state["submitted"] and bool(token),
        "token": token,
        "action_url": mb_submission.MB_RELEASE_ADD_URL,
        "seed": seed,
        "summary": summary,
        "warnings": warnings,
        "duplicates": duplicates,
        "requires_ack": bool(duplicates.get("matches") or not duplicates.get("checked")),
    }


@app.post("/api/releases/{release_id}/musicbrainz/opened")
async def mark_musicbrainz_submission_opened(
    release_id: int,
    body: MbSubmissionOpenedRequest,
):
    """Record that the prefilled MusicBrainz editor was opened for these rows."""
    anchor = db.get_release_with_artist(release_id)
    if not anchor:
        raise HTTPException(status_code=404, detail="Release not found")

    group_rows = _mb_submission_group_rows(anchor, body.ids or [])
    for row in group_rows:
        if (row.get("source") or "").strip().lower() == "musicbrainz":
            raise HTTPException(
                status_code=409,
                detail="This release is already in MusicBrainz.",
            )
    if db.has_local_musicbrainz_duplicate(group_rows):
        raise HTTPException(
            status_code=409,
            detail="This release already has a MusicBrainz entry (local "
                   "duplicate found).",
        )
    row_ids = [row["id"] for row in group_rows]
    opened_at = db.mark_mb_submission_opened(row_ids)
    return {"status": "ok", "ids": row_ids, "opened_at": opened_at}


@app.get("/api/releases/{release_id}/musicbrainz/cover-art-added")
async def cover_art_added(release_id: int, release_mbid: str = ""):
    """Whether the submitted MusicBrainz release already has front cover art.

    The Cover art button only makes sense until art exists, so cards ask
    this on load and drop the button when the Cover Art Archive answers
    positively. A cancelled upload leaves no art, so the button stays.
    """
    anchor = db.get_release_with_artist(release_id)
    if not anchor:
        raise HTTPException(status_code=404, detail="Release not found")
    mbid = str(release_mbid or "").strip()
    if not mb_submission.valid_uuid(mbid):
        return {"has_cover_art": False}

    async def _fetch_cover_art() -> dict:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.head(
                    f"https://coverartarchive.org/release/{mbid}/front"
                )
            return {"has_cover_art": resp.status_code == 200}
        except Exception:
            return {"has_cover_art": False}

    return await cache.cached(
        f"cover-art:{mbid}", cache.TTL_COVER_ART, _fetch_cover_art
    )


@app.get("/api/releases/{release_id}/musicbrainz/add-cover-art")
async def add_musicbrainz_cover_art(release_id: int):
    """Open MusicBrainz's add-cover-art form for an existing MB release.

    Feed rows for MusicBrainz releases store the release-group MBID, while the
    Cover Art Archive upload form needs a release MBID. Resolve one (cached),
    then redirect with the duplicate's artwork pre-seeded so the user can add
    the cover the release group is missing.
    """
    row = db.get_release_with_artist(release_id)
    if not row or (row.get("source") or "musicbrainz").strip().lower() != "musicbrainz":
        raise HTTPException(status_code=404, detail="MusicBrainz release not found")
    rg_mbid = str(row.get("mbid") or "").strip()
    if not mb_submission.valid_uuid(rg_mbid):
        raise HTTPException(status_code=404, detail="MusicBrainz release group not found")

    async def _fetch_release_mbid():
        mbid = await musicbrainz.get_release_mbid_for_release_group(rg_mbid)
        return {"release_mbid": mbid} if mbid else None

    try:
        resolved = await cache.cached(
            f"mb-release-mbid:{rg_mbid}", cache.TTL_MB_LINKS, _fetch_release_mbid
        )
    except Exception as exc:
        logger.warning(f"MusicBrainz release lookup failed for {rg_mbid}: {exc}")
        resolved = None
    release_mbid = str((resolved or {}).get("release_mbid") or "").strip()

    # The user may upload art in the new tab; clear the cached "no cover"
    # marker so a later feed load re-checks the Cover Art Archive.
    covers.clear_miss(rg_mbid)

    if not mb_submission.valid_uuid(release_mbid):
        # Could not resolve a release: open the release-group page so the user
        # can pick an edition and add the cover there.
        return RedirectResponse(
            f"https://musicbrainz.org/release-group/{quote(rg_mbid, safe='')}",
            status_code=302,
        )

    duplicate = db.find_duplicate_cover(row)
    artwork_url = str((duplicate or {}).get("artwork_url") or "")
    origin_url = mb_submission.release_view_url(duplicate) if duplicate else ""
    return RedirectResponse(
        mb_submission.cover_art_add_url(release_mbid, artwork_url, origin_url),
        status_code=302,
    )


@app.get("/api/releases/{release_id}/streaming")
async def get_release_streaming(release_id: str, source: str = ""):
    """Fetch and return external streaming URLs for a release.

    Streaming links only exist in MusicBrainz's url-rels, so iTunes-sourced
    releases simply return an empty list (the UI hides the section then).
    On upstream failure (e.g. MusicBrainz 503) returns an empty list with
    an `error` message and a 502/503/504 status instead of raising.
    """
    release = db.get_release_by_id(release_id, source or None)
    if not release:
        return {"mbid": release_id, "streaming": []}

    source = release.get("source", "musicbrainz")
    if source == "itunes":
        return {"mbid": release_id, "streaming": []}
    if source == "soundcloud":
        return {"mbid": release_id, "streaming": []}
    if source == "bandcamp":
        return {"mbid": release_id, "streaming": []}
    if source == "deezer":
        return {"mbid": release_id, "streaming": []}

    try:
        streaming = await cache.cached(
            f"streaming:{release_id}",
            cache.TTL_STREAMING,
            lambda: musicbrainz.get_release_streaming_urls(release_id),
        )
    except Exception as e:
        msg = _error_message(e)
        logger.warning(f"Streaming fetch failed for {release_id}: {msg}")
        return JSONResponse(
            status_code=_upstream_error_status(e),
            content={"mbid": release_id, "streaming": [], "error": msg},
        )
    return {"mbid": release_id, "streaming": streaming}


@app.get("/api/mb-artists/{mbid}/links")
async def get_mb_artist_links(mbid: str):
    """Return an MB artist's streaming links plus confirmed platform IDs.

    Single MusicBrainz lookup (inc=url-rels), parsed once for two purposes:
      - streaming: full streaming-service link list for on-demand display.
      - itunes_artist_id / soundcloud_permalink / bandcamp_url / deezer_id:
        ground truth from the artist's official URL relationships. The
        frontend prefers these over fuzzy name-based merges when rendering
        search badges and tracked artist confirmation marks.

    Returns {"mbid": ..., "streaming": [...],
             "itunes_artist_id": int|None,
             "soundcloud_permalink": str|None,
             "bandcamp_url": str|None,
             "deezer_id": int|None,
             "deezer_url": str|None}.
    On upstream failure (e.g. MusicBrainz 503 after retries) returns empty
    links with an `error` message and a 502/503/504 status instead of
    raising (which previously surfaced as an ASGI exception / HTTP 500).
    """
    import re as _re
    if not _re.match(
        r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
        r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$', mbid or ""
    ):
        return {"mbid": mbid, "streaming": [],
                "itunes_artist_id": None, "soundcloud_permalink": None,
                "bandcamp_url": None, "deezer_id": None, "deezer_url": None}
    try:
        links = await cache.cached(
            f"{MB_LINKS_CACHE_PREFIX}:{mbid}",
            cache.TTL_MB_LINKS,
            lambda: musicbrainz.get_artist_links(mbid),
        )
    except Exception as e:
        msg = _error_message(e)
        logger.warning(f"Artist links fetch failed for {mbid}: {msg}")
        return JSONResponse(
            status_code=_upstream_error_status(e),
            content={"mbid": mbid, "streaming": [],
                     "itunes_artist_id": None, "soundcloud_permalink": None,
                     "bandcamp_url": None, "deezer_id": None, "deezer_url": None,
                     "error": msg},
        )
    return {"mbid": mbid, **links}


@app.get("/api/check")
async def check_releases(
    skip: int = Query(0),
    artist_id: Optional[int] = Query(None),
    favorites: bool = Query(False),
    failed_ids: Optional[list[int]] = Query(None),
):
    if failed_ids is not None:
        failed_ids = list(dict.fromkeys(failed_ids))
        if not failed_ids or artist_id is not None or favorites:
            raise HTTPException(
                status_code=400,
                detail="failed_ids requires a non-empty unique set and cannot be combined with artist_id or favorites",
            )
        if any(selected_id <= 0 for selected_id in failed_ids):
            raise HTTPException(
                status_code=400,
                detail="failed_ids must contain only positive artist IDs",
            )
    async def event_stream():
        if svc._release_check_state["running"] or (
            svc._release_check_task is not None and not svc._release_check_task.done()
        ):
            yield _sse({
                "type": "error",
                "message": (
                    "A release check is still running. "
                    "Wait for it to finish before starting another."
                ),
            })
            return
        run_id = _begin_release_check_state(
            skip=skip, artist_id=artist_id, favorites=favorites,
            failed_ids=failed_ids, source="ui"
        )
        finished = False
        try:
            async for event in _iter_check_events(
                skip=skip, artist_id=artist_id, favorites=favorites, failed_ids=failed_ids
            ):
                if failed_ids is not None and event.get("type") != "done":
                    # While a retry is running, selected_failed_ids identifies the
                    # exact target set; failed_ids remains the set that actually failed.
                    event["selected_failed_ids"] = failed_ids
                _record_release_check_event(event, run_id)
                if event.get("type") in ("done", "error"):
                    finished = True
                if event.get("type") == "done":
                    # Lets the UI record which server run a saved last-scan
                    # belongs to, so background results are not re-adopted.
                    event["run_id"] = run_id
                yield _sse(event)
        finally:
            state = svc._release_check_state
            if state.get("run_id") == run_id and state["running"]:
                state["running"] = False
                if not state.get("finished_at"):
                    state["finished_at"] = datetime.now(timezone.utc).isoformat()
                if not finished:
                    state["message"] = "Check was stopped before finishing."
    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.get("/api/check/status")
async def check_status():
    """State of the current/last release check, for UIs that never saw the
    SSE stream (e.g. a check started from the assistant chat). Results of a
    finished assistant run are adopted into the regular UI from this payload.
    """
    state = _release_check_snapshot()
    artist_name = ""
    if state.get("scope") == "failed":
        names = []
        for artist_id in state.get("selected_failed_ids") or []:
            artist = db.get_artist_by_id(artist_id)
            if artist:
                names.append(str(artist.get("name") or ""))
        artist_name = ", ".join(names)
    elif state.get("artist_id"):
        artist = db.get_artist_by_id(state["artist_id"])
        if artist:
            artist_name = str(artist.get("name") or "")
    return {
        "run_id": state.get("run_id") or 0,
        "running": bool(state.get("running")),
        "source": state.get("source") or "",
        "scope": state.get("scope") or "all",
        "artist_id": state.get("artist_id"),
        "artist_name": artist_name,
        "total": state.get("total") or 0,
        "completed": state.get("completed") or 0,
        "message": state.get("message") or "",
        "total_new": state.get("total_new") or 0,
        "summary": state.get("summary") or [],
        "failed_count": len(state.get("failed") or []),
        "failed": state.get("failed") or [],
        "failed_ids": state.get("failed_ids") or [],
        "selected_failed_ids": state.get("selected_failed_ids") or [],
        "error": state.get("error") or "",
        "started_at": state.get("started_at") or "",
        "finished_at": state.get("finished_at") or "",
    }


@app.get("/api/logs")
async def get_logs(limit: int = Query(100)):
    """Return recent scan log entries."""
    return logstore.get_logs(limit)


@app.post("/api/logs/clear")
async def clear_logs():
    """Clear the in-memory log store."""
    logstore.clear_logs()
    return {"status": "cleared"}
