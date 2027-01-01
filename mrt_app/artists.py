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
        app, templates, logger, _add_log, HOST, DEFAULT_PORT, PORT, _valid_port, ArtistAddRequest, ArtistSearchRequest, iTunesArtistSearchRequest,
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


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    # MusicBrainz redirects back to our redirect_uri with release_mbid added as
    # a query parameter. Consume the one-time token server-side (so a refresh
    # cannot re-mark anything) and hand the outcome to the frontend for a toast
    # and feed refresh. The query string is stripped in the browser afterwards.
    mb_return = None
    mb_token = str(request.query_params.get("mb_submit") or "").strip()
    mb_release_mbid = str(request.query_params.get("release_mbid") or "").strip()
    if mb_token or mb_release_mbid:
        if not mb_token:
            mb_return = {
                "status": "error",
                "message": "MusicBrainz returned without a submission token. "
                           "Nothing was marked as submitted.",
            }
        elif not mb_release_mbid:
            db.pop_mb_submission_pending(mb_token)
            mb_return = {
                "status": "cancelled",
                "message": "MusicBrainz did not return a release ID, so nothing "
                           "was marked as submitted.",
            }
        elif not mb_submission.valid_uuid(mb_release_mbid):
            db.pop_mb_submission_pending(mb_token)
            mb_return = {
                "status": "error",
                "message": "MusicBrainz returned an invalid release ID. "
                           "Nothing was marked as submitted.",
            }
        else:
            ids = db.pop_mb_submission_pending(mb_token)
            rows = [row for row in (db.get_release_with_artist(rid) for rid in ids) if row]
            if not rows:
                mb_return = {
                    "status": "error",
                    "message": "This MusicBrainz submission link expired or was "
                               "already used. If you submitted the release, open "
                               "it on MusicBrainz to verify.",
                }
            else:
                row_ids = [row["id"] for row in rows]
                db.mark_mb_submission_submitted(row_ids, mb_release_mbid)
                title = rows[0].get("title") or "release"
                artist = rows[0].get("artist_name") or ""
                label = f"{artist} — {title}" if artist else title
                _add_log(
                    "INFO",
                    f"MusicBrainz submission recorded: {label} "
                    f"(release {mb_release_mbid}, {len(row_ids)} row(s))",
                )
                art_row = next(
                    (row for row in rows if row.get("artwork_url")), rows[0]
                )
                mb_return = {
                    "status": "submitted",
                    "release_mbid": mb_release_mbid,
                    "release_url": f"{mb_submission.MB_RELEASE_URL}{mb_release_mbid}",
                    "cover_art_url": mb_submission.cover_art_add_url(
                        mb_release_mbid,
                        art_row.get("artwork_url") or "",
                        mb_submission.release_view_url(art_row),
                    ),
                    "count": len(row_ids),
                    "title": title,
                    "artist": artist,
                    "message": f"Recorded MusicBrainz submission for “{label}”.",
                }
    # Modern Starlette signature (>=0.29): request first, template name
    # second. The old (name, context) form is removed in Starlette 1.x.
    return templates.TemplateResponse(
        request, "index.html", {"mb_submit_return": mb_return}
    )


@app.get("/api/artists")
async def list_artists():
    artists = db.get_all_artists()
    for artist in artists:
        artist.update(_artist_link_confirmation_flags(artist))
    return artists


def _artist_link_confirmation_flags(artist: dict) -> dict:
    return svc._artist_link_confirmation_flags(artist)


def _note_source_for_add(source: str, disambiguation: str) -> str:
    """Provenance for a note supplied while adding/linking an artist."""
    if not (disambiguation or "").strip():
        return ""
    if source == "musicbrainz":
        return "mb"
    if source in ("itunes", "bandcamp", "deezer"):
        return source
    return "manual"


def _schedule_note_fill(artist_id: int) -> None:
    """Opportunistically backfill a blank note after add/link, off-request."""
    async def _run() -> None:
        try:
            result = await artist_notes.fill_artist_note(artist_id)
        except Exception as e:
            logger.warning(
                f"Opportunistic note fill failed for artist {artist_id}: {e}",
                extra={"detail": str(e)},
            )
            return
        if result.get("status") == "filled":
            artist = db.get_artist_by_id(artist_id)
            source = result.get("source", "")
            label = artist_notes.SOURCE_LABELS.get(source, source)
            _add_log(
                "INFO",
                f"Artist note added from {label}",
                artist=(artist or {}).get("name", ""),
            )

    try:
        asyncio.create_task(_run())
    except RuntimeError:
        pass


_source_backfill_state = {
    "running": False,
    "total": 0,
    "processed": 0,
    "filled": 0,
    "links_added": 0,
    "confirmed": 0,
    "failed": 0,
    "started_at": "",
    "finished_at": "",
}


def _source_backfill_snapshot() -> dict:
    return svc._source_backfill_snapshot()


def _note_backfill_snapshot() -> dict:
    return svc._note_backfill_snapshot()


def _artist_missing_source_links(artist: dict) -> bool:
    return svc._artist_missing_source_links(artist)


def _start_source_backfill(include_checked: bool = True) -> dict:
    return svc._start_source_backfill(include_checked)


async def _run_source_backfill(artists: list[dict]) -> None:
    return await svc._run_source_backfill(artists)


def _schedule_source_backfill(artist_id: int) -> None:
    svc._schedule_source_backfill(artist_id)


def _normalize_name(name: str) -> str:
    """Normalize artist name for fuzzy matching."""
    import re
    # Lowercase, strip punctuation/special chars, collapse whitespace
    name = name.lower().strip()
    name = re.sub(r'[^\w\s]', '', name)
    name = re.sub(r'\s+', ' ', name)
    return name


def _mark_sc_tracked(results: list[dict]) -> list[dict]:
    """Annotate every SoundCloud result with already_tracked info for the UI."""
    for r in results:
        existing = db.get_artist_by_soundcloud_permalink(r.get("soundcloud_permalink", ""))
        if existing:
            r["already_tracked"] = True
            r["existing_mbid"] = existing.get("mbid", "")
            r["existing_itunes_id"] = existing.get("itunes_artist_id")
        else:
            r["already_tracked"] = False
    return results


def _mark_dz_tracked(results: list[dict]) -> list[dict]:
    """Annotate Deezer results with the tracked artist that owns the profile."""
    for r in results:
        existing = db.get_artist_by_deezer_id(r.get("deezer_id"))
        if existing:
            r["already_tracked"] = True
            r["existing_mbid"] = existing.get("mbid", "")
            r["existing_itunes_id"] = existing.get("itunes_artist_id")
            r["existing_deezer_id"] = existing.get("deezer_id")
        else:
            r["already_tracked"] = False
    return results


def _mark_bc_tracked(results: list[dict]) -> list[dict]:
    """Annotate every Bandcamp result with already_tracked info for the UI."""
    for r in results:
        existing = db.get_artist_by_bandcamp_url(r.get("bandcamp_url", ""))
        if existing:
            r["already_tracked"] = True
            r["existing_mbid"] = existing.get("mbid", "")
            r["existing_itunes_id"] = existing.get("itunes_artist_id")
        else:
            r["already_tracked"] = False
    return results


def _mark_mb_tracked(results: list[dict]) -> list[dict]:
    """Annotate MusicBrainz-resolved results with already_tracked info."""
    for r in results:
        mbid = r.get("mbid", "")
        existing = db.get_artist_by_mbid(mbid) if mbid else None
        if not existing and r.get("itunes_artist_id"):
            existing = db.get_artist_by_itunes_id(r["itunes_artist_id"])
        if not existing and r.get("soundcloud_permalink"):
            existing = db.get_artist_by_soundcloud_permalink(r["soundcloud_permalink"])
        if not existing and r.get("bandcamp_url"):
            existing = db.get_artist_by_bandcamp_url(r["bandcamp_url"])
        r["already_tracked"] = existing is not None
        r["existing_mbid"] = existing.get("mbid") if existing else None
        r["existing_itunes_id"] = existing.get("itunes_artist_id") if existing else None
        r["existing_bandcamp_url"] = existing.get("bandcamp_url") if existing else None
    return results


def _mb_row_from_artist(artist: dict) -> dict:
    """Build the search-result shape for a MusicBrainz artist."""
    return {
        "name": artist.get("name", ""),
        "mbid": artist.get("mbid", ""),
        "itunes_artist_id": None,
        "soundcloud_permalink": None,
        "bandcamp_url": None,
        "bandcamp_band_id": None,
        "deezer_id": None,
        "deezer_url": None,
        "disambiguation": artist.get("disambiguation", ""),
        "type": artist.get("type", ""),
        "country": artist.get("country", ""),
        "score": artist.get("score", 100),
        "source": "musicbrainz",
        "artistImageUrl": "",
    }


async def _enrich_mb_row(row: dict) -> dict:
    """Attach MB-confirmed platform links so one Add links every source."""
    mbid = row.get("mbid", "")
    if not mbid:
        return row
    try:
        links = await cache.cached(
            f"{MB_LINKS_CACHE_PREFIX}:{mbid}",
            cache.TTL_MB_LINKS,
            lambda: musicbrainz.get_artist_links(mbid),
        )
    except Exception:
        return row
    if not links:
        return row
    if links.get("itunes_artist_id"):
        row["itunes_artist_id"] = links["itunes_artist_id"]
        row["_confirmed_apple"] = True
    if links.get("soundcloud_permalink"):
        row["soundcloud_permalink"] = links["soundcloud_permalink"]
        row["_confirmed_sc"] = True
    if links.get("bandcamp_url"):
        row["bandcamp_url"] = links["bandcamp_url"]
        row["_confirmed_bc"] = True
    if links.get("deezer_id"):
        row["deezer_id"] = links["deezer_id"]
        row["deezer_url"] = links.get("deezer_url") or (
            f"https://www.deezer.com/artist/{links['deezer_id']}"
        )
        row["_confirmed_deezer"] = True
    # Deezer is an explicit source integration, not an MB streaming fallback.
    row["_mb_streaming"] = [
        item for item in (links.get("streaming") or [])
        if item.get("key") != "deezer"
    ]
    row["_mb_enriched"] = True
    return row


async def _resolve_link_artist(
    urls: list[str],
    service: str,
    cache_key: str,
    name_fetcher=None,
) -> list[dict]:
    """Resolve canonical external-artist URL(s) to MusicBrainz search rows.

    ``urls`` are tried in order (e.g. a locale-specific Amazon URL, then the
    .com equivalent). Exact matches come from MusicBrainz URL relationships.
    If none exist and ``name_fetcher`` is supplied, the artist name from the
    service's page is used for a clearly-marked name match.
    """
    matches: list[dict] = []
    for url in urls:
        try:
            found = await cache.cached(
                f"link_artist:{url}",
                cache.TTL_MB_LINKS,
                lambda u=url: musicbrainz.get_artists_by_url(u),
            )
        except Exception as e:
            logger.warning(f"{service} link resolution failed for {url}: {_error_message(e)}")
            continue
        if found:
            matches = found
            break

    if matches:
        rows = []
        for match in matches[:5]:
            rows.append(await _enrich_mb_row(_mb_row_from_artist(match)))
        return _mark_mb_tracked(rows)

    if name_fetcher is None:
        return []
    try:
        name = await cache.cached(
            f"link_name:{cache_key}",
            cache.TTL_MB_LINKS,
            name_fetcher,
        )
    except Exception as e:
        logger.warning(f"{service} page lookup failed for {cache_key}: {_error_message(e)}")
        return []
    if not name:
        return []

    try:
        candidates = await musicbrainz.search_artist(name)
    except Exception as e:
        logger.warning(
            f"MusicBrainz fallback search failed for {service} artist "
            f"'{name}': {_error_message(e)}"
        )
        return []

    wanted = _normalize_name(name)
    exact = [c for c in candidates if _normalize_name(c.get("name", "")) == wanted]
    rows = []
    for candidate in (exact[:5] or candidates[:3]):
        row = _mb_row_from_artist(candidate)
        # No MB link ties this artist to the service page: make that visible
        # in the UI instead of presenting a name match as confirmed.
        row["_link_name_only"] = True
        row["_link_service"] = service
        rows.append(row)
    return _mark_mb_tracked(rows)


async def _resolve_spotify_artist(query: str) -> list[dict]:
    """Resolve a pasted Spotify artist link to MusicBrainz search rows."""
    spotify_id = await spotify.resolve_artist_id(query)
    if not spotify_id:
        return []
    return await _resolve_link_artist(
        [spotify.artist_url(spotify_id)],
        "Spotify",
        f"spotify:{spotify_id}",
        lambda: spotify.fetch_artist_name(spotify_id),
    )


async def _resolve_external_artist(link: external_links.ArtistLink) -> list[dict]:
    """Resolve a parsed Tidal/Qobuz/Amazon/YouTube artist link."""
    name_fetcher = (
        (lambda: external_links.fetch_artist_name(link))
        if link.name_url else None
    )
    return await _resolve_link_artist(
        list(link.urls),
        link.label,
        f"{link.service}:{link.urls[0]}",
        name_fetcher,
    )


async def _resolve_bandcamp_band_id(host: str, band_id: str | None = None) -> str | None:
    """Return a usable Bandcamp band id for ``host``.

    The mobile API (tracklists, discography) needs the numeric band id, so
    flows that only have a MusicBrainz-confirmed URL resolve and persist it
    here instead of leaving the row without an id.
    """
    band_id = (band_id or "").strip()
    if band_id:
        return band_id
    try:
        profile = await bandcamp.resolve_profile(host)
    except Exception as e:
        logger.warning(f"Bandcamp profile resolution failed for {host}: {e}")
        return None
    return (profile or {}).get("bandcamp_band_id")


def _deezer_release_fields(rel: dict) -> dict:
    """Map a normalized Deezer album onto db.add_release's shared fields."""
    album_id = rel.get("deezer_album_id")
    titles = rel.get("track_titles")
    if not isinstance(titles, list):
        titles = [
            str(track.get("title") or "").strip()
            for track in (rel.get("tracklist") or [])
            if isinstance(track, dict) and str(track.get("title") or "").strip()
        ]
    cleaned_titles = [
        str(title).strip() for title in titles if str(title or "").strip()
    ]
    return {
        "mbid": str(album_id or ""),
        "deezer_album_id": album_id,
        "track_titles": cleaned_titles,
        "track_count": rel.get("nb_tracks") or len(cleaned_titles) or None,
        "mb_url": rel.get("url") or (
            f"https://www.deezer.com/album/{album_id}" if album_id else ""
        ),
    }


async def _store_deezer_releases(artist_id: int, dz_artist: dict) -> int:
    """Fetch and persist a Deezer artist catalog without changing dedup rules.

    The catalog fetch happens before ``db.batch()`` so importing one artist
    does not hold the process-wide batch lock across network I/O.
    """
    releases = await deezer.get_artist_albums(dz_artist["deezer_id"])
    async with db.batch():
        count = 0
        for rel in releases:
            fields = _deezer_release_fields(rel)
            inserted = db.add_release(
                mbid=fields["mbid"],
                artist_id=artist_id,
                title=rel["title"],
                release_type=rel["type"],
                release_date=rel.get("date", ""),
                notified=1,
                source="deezer",
                deezer_album_id=fields["deezer_album_id"],
                artwork_url=rel.get("artwork_url", ""),
                mb_url=fields["mb_url"],
                track_titles=fields["track_titles"],
                track_count=fields["track_count"],
            )
            if inserted:
                count += 1
    return count


@app.post("/api/artists/search")
async def search_artists(body: ArtistSearchRequest):
    """Search the selected platforms and merge matching names into one row.

    Supports pasting MBIDs, MusicBrainz URLs, Apple Music URLs, SoundCloud
    permalinks and Bandcamp artist URLs directly into the search bar. Bandcamp
    names use the autocomplete endpoint behind its site search; a pasted
    Bandcamp URL resolves that exact profile.

    Artist links from services the app only displays (Spotify, Tidal, Qobuz,
    Amazon Music, YouTube / YouTube Music) are resolved through MusicBrainz URL
    relationships instead of being searched as raw URLs.
    """
    import re as _re

    # Check if query is a URL or MBID paste
    query = body.query.strip()
    
    # Try to parse MBID directly (UUID format)
    mbid_match = _re.match(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$', query)
    if mbid_match:
        # It's a raw MBID - look up the artist
        try:
            data = await musicbrainz._rate_limited_get(
                f"{musicbrainz.BASE_URL}/artist/{query}",
                params={"fmt": "json"},
            )
            return [{
                "mbid": data["id"],
                "name": data.get("name", ""),
                "disambiguation": data.get("disambiguation", ""),
                "type": data.get("type", ""),
                "country": data.get("country", ""),
                "score": 100,
                "source": "musicbrainz",
            }]
        except Exception:
            return []

    # Try to parse MusicBrainz URL
    mb_url_match = _re.search(r'musicbrainz\.org/artist/([0-9a-fA-F-]{36})', query)
    if mb_url_match:
        mbid = mb_url_match.group(1)
        try:
            data = await musicbrainz._rate_limited_get(
                f"{musicbrainz.BASE_URL}/artist/{mbid}",
                params={"fmt": "json"},
            )
            return [{
                "mbid": data["id"],
                "name": data.get("name", ""),
                "disambiguation": data.get("disambiguation", ""),
                "type": data.get("type", ""),
                "country": data.get("country", ""),
                "score": 100,
                "source": "musicbrainz",
            }]
        except Exception:
            return []

    # Try to parse iTunes/Apple Music URL
    itunes_url_match = _re.search(r'(?:music\.apple|itunes\.apple)\.com/[^/]+/artist/[^/]+/(\d+)', query)
    if itunes_url_match:
        itunes_id = int(itunes_url_match.group(1))
        try:
            lookup_data = await itunes._rate_limited_get(
                "https://itunes.apple.com/lookup",
                params={"id": itunes_id, "country": "us"},
            )
            results = lookup_data.get("results", [])
            if results:
                a = results[0]
                return [{
                    "artistId": a.get("artistId"),
                    "name": a.get("artistName", ""),
                    "disambiguation": a.get("primaryGenreName", ""),
                    "country": "us",
                    "score": 100,
                    "source": "itunes",
                }]
        except Exception:
            pass

    # Spotify is not a tracked source, but a pasted artist link is an exact
    # identifier. Resolve it through MusicBrainz URL relationships (the SAMBL
    # approach) so it never turns into a name search over the raw URL.
    if spotify.looks_like_spotify(query):
        if body.source not in ("", "musicbrainz"):
            return []
        if "musicbrainz" not in _enabled_sources():
            return []
        return await _resolve_spotify_artist(query)

    # Same idea for the other streaming services the app already lists on
    # releases (Tidal, Qobuz, Amazon Music, YouTube/YouTube Music). These are
    # trackable only through MusicBrainz, so a pasted link is used to locate
    # the MB artist and its confirmed platform links.
    if external_links.looks_like(query):
        if body.source not in ("", "musicbrainz"):
            return []
        if "musicbrainz" not in _enabled_sources():
            return []
        link = await external_links.parse(query)
        return await _resolve_external_artist(link) if link else []

    # Deezer URL pastes and explicitly requested numeric IDs resolve exactly.
    parsed_query = urlparse(query.strip())
    is_deezer_url = (
        parsed_query.scheme in ("http", "https")
        and (parsed_query.hostname or "").lower() in ("deezer.com", "www.deezer.com")
    )
    if is_deezer_url or (body.source == "deezer" and query.strip().isdigit()):
        if "deezer" not in _enabled_sources():
            return []
        try:
            artist = await deezer.resolve_artist(query)
            if artist:
                artist["id"] = artist["deezer_id"]
                artist["source"] = "deezer"
                artist["artistImageUrl"] = artist.get("picture", "")
                artist["score"] = 100
                return _mark_dz_tracked([artist])
        except Exception as e:
            logging.warning(f"Deezer artist resolution failed for '{query}': {e}")
        return []

    # SoundCloud URL pastes resolve to the exact profile (unambiguous link).
    # Plain words / spaced names fall through to the combined search below,
    # which probes all selected platforms in parallel.
    if body.source not in ("musicbrainz", "itunes", "bandcamp", "deezer"):
        sc_url_match = _re.search(
            r'(?:www\.|m\.)?soundcloud\.com/([A-Za-z0-9._-]+)', query
        )
        sc_short_match = _re.match(r'^https?://on\.soundcloud\.com/', query)

        if sc_url_match or sc_short_match:
            try:
                return _mark_sc_tracked(await soundcloud.search_artist(query))
            except Exception:
                pass

    # Bandcamp URL pastes resolve to the exact profile. The explicit link
    # modal also passes source="bandcamp", which allows a name/handle search
    # through the same endpoint the site's search box uses.
    bc_url_match = _re.match(
        r'^(?:https?://)?[A-Za-z0-9-]+\.bandcamp\.com(?:[/?#]|$)', query, _re.I
    )
    if bc_url_match or body.source == "bandcamp":
        if "bandcamp" not in _enabled_sources():
            return []
        try:
            return _mark_bc_tracked(await bandcamp.search_artist(query))
        except Exception as e:
            import logging
            logging.warning(f"Bandcamp search failed for '{query}': {e}")
        return []

    # Regular search
    # Load existing artists to check what's already tracked
    existing_artists = db.get_all_artists()
    # Build lookup: normalized_name -> {mbid, itunes_artist_id}
    existing_by_name: dict[str, dict] = {}
    for a in existing_artists:
        key = _normalize_name(a["name"])
        existing_by_name[key] = a

    async def _search_mb():
        results = await musicbrainz.search_artist(body.query)
        for r in results:
            r["source"] = "musicbrainz"
        return results

    async def _search_itunes():
        results = await itunes.search_artist(body.query)
        for r in results:
            r["itunes_artist_id"] = r.pop("artistId", None)
            r["source"] = "itunes"
        return results

    enabled = _enabled_sources()

    if body.source == "itunes":
        if "itunes" not in enabled:
            return []
        return await _search_itunes()
    elif body.source == "musicbrainz":
        if "musicbrainz" not in enabled:
            return []
        return await _search_mb()
    elif body.source == "soundcloud":
        if "soundcloud" not in enabled:
            return []
        try:
            return _mark_sc_tracked(await soundcloud.search_artist(query))
        except Exception as e:
            import logging
            logging.warning(f"SoundCloud search failed for '{query}': {e}")
        return []
    elif body.source == "deezer":
        if "deezer" not in enabled:
            return []
        try:
            results = await deezer.search_artists(query)
        except Exception as e:
            logging.warning(f"Deezer search failed for '{query}': {e}")
            return []
        for r in results:
            r["id"] = r["deezer_id"]
            r["source"] = "deezer"
            r["artistImageUrl"] = r.get("picture", "")
            r["score"] = 100
        return _mark_dz_tracked(results)
    else:
        # Combined search across selected platforms (platform filter UI)
        # intersected with globally enabled sources. A bare permalink-like
        # word or spaced name also probes SoundCloud here instead of
        # short-circuiting it, so MB/iTunes results are never shadowed.
        wanted = {s.lower() for s in (body.sources or ["musicbrainz", "itunes", "bandcamp", "soundcloud", "deezer"])}
        wanted &= {"musicbrainz", "itunes", "bandcamp", "soundcloud", "deezer"}
        if not wanted:
            wanted = {"musicbrainz", "itunes", "bandcamp", "soundcloud", "deezer"}
        use = {s for s in wanted if s in enabled}
        if not use:
            return []

        async def _search_sc():
            try:
                return await soundcloud.search_artist(query)
            except Exception:
                return []

        async def _search_bc():
            try:
                return await bandcamp.search_artist(query)
            except Exception:
                return []

        async def _search_dz():
            try:
                return await deezer.search_artists(query)
            except Exception:
                return []

        # MB-first: when the top MB hit exactly matches the query, its URL
        # relationships may already confirm the Apple Music ID / SoundCloud
        # profile — ground truth that makes the fuzzy iTunes text search and
        # SC slug probing redundant. Skipping those saves several API calls
        # (SC probing fans out to many oEmbed/v2 requests). Otherwise every
        # selected platform is queried in parallel as before.
        mb_results: list = []
        it_results: list = []
        sc_results: list = []
        bc_results: list = []
        dz_results: list = []
        mb_confirmed: dict | None = None
        if "musicbrainz" in use:
            mb_results = await _search_mb()
            if mb_results:
                top = mb_results[0]
                if top.get("mbid") and _normalize_name(top.get("name", "")) == _normalize_name(query):
                    try:
                        links = await cache.cached(
                            f"{MB_LINKS_CACHE_PREFIX}:{top['mbid']}",
                            cache.TTL_MB_LINKS,
                            lambda: musicbrainz.get_artist_links(top["mbid"]),
                        )
                    except Exception:
                        links = None
                    if links and (
                        links.get("itunes_artist_id")
                        or links.get("soundcloud_permalink")
                        or links.get("bandcamp_url")
                        or links.get("deezer_id")
                    ):
                        mb_confirmed = {
                            "mbid": top["mbid"],
                            "name": top.get("name", ""),
                            "itunes_artist_id": links.get("itunes_artist_id"),
                            "soundcloud_permalink": links.get("soundcloud_permalink"),
                            "bandcamp_url": links.get("bandcamp_url"),
                            "deezer_id": links.get("deezer_id"),
                            "deezer_url": links.get("deezer_url"),
                            "streaming": links.get("streaming") or [],
                        }

        coros = {}
        # Skip a platform search when MB already confirmed that platform's link
        if "itunes" in use and not (mb_confirmed and mb_confirmed.get("itunes_artist_id")):
            coros["itunes"] = _search_itunes()
        if "bandcamp" in use and not (mb_confirmed and mb_confirmed.get("bandcamp_url")):
            coros["bandcamp"] = _search_bc()
        if "soundcloud" in use and not (mb_confirmed and mb_confirmed.get("soundcloud_permalink")):
            coros["soundcloud"] = _search_sc()
        if "deezer" in use and not (mb_confirmed and mb_confirmed.get("deezer_id")):
            coros["deezer"] = _search_dz()
        if coros:
            gathered = await asyncio.gather(*coros.values())
            by_source = dict(zip(coros.keys(), gathered))
            it_results = by_source.get("itunes", [])
            bc_results = by_source.get("bandcamp", [])
            sc_results = by_source.get("soundcloud", [])
            dz_results = by_source.get("deezer", [])

        # Build lookup maps by normalized name
        mb_by_name: dict[str, dict] = {}
        for r in mb_results:
            key = _normalize_name(r["name"])
            mb_by_name[key] = r

        it_by_name: dict[str, dict] = {}
        for r in it_results:
            key = _normalize_name(r["name"])
            it_by_name[key] = r

        sc_by_name: dict[str, dict] = {}
        for r in sc_results:
            key = _normalize_name(r["name"])
            # First hit wins; exact slug matches come first from the prober
            sc_by_name.setdefault(key, r)

        bc_by_name: dict[str, dict] = {}
        for r in bc_results:
            key = _normalize_name(r["name"])
            # First hit wins; the search endpoint ranks exact matches first
            bc_by_name.setdefault(key, r)

        dz_by_name: dict[str, dict] = {}
        for r in dz_results:
            dz_by_name.setdefault(_normalize_name(r["name"]), r)

        def _add_source_tag(entry: dict, tag: str) -> None:
            parts = (entry.get("source") or "").split("+")
            if tag not in parts:
                entry["source"] = "+".join(parts + [tag])

        # Merge: combine matching names, keep all unique names
        merged: dict[str, dict] = {}
        for key, r in mb_by_name.items():
            merged[key] = {
                "name": r["name"],
                "mbid": r.get("mbid", ""),
                "itunes_artist_id": None,
                "soundcloud_permalink": None,
                "bandcamp_url": None,
                "bandcamp_band_id": None,
                "disambiguation": r.get("disambiguation", ""),
                "type": r.get("type", ""),
                "country": r.get("country", ""),
                "score": r.get("score", 0),
                "source": "musicbrainz",
                "artistImageUrl": "",
            }

        for key, r in it_by_name.items():
            if key in merged:
                # Name match: merge into existing entry
                merged[key]["itunes_artist_id"] = r.get("itunes_artist_id")
                if merged[key]["source"] == "musicbrainz":
                    merged[key]["source"] = "both"
                # Preserve iTunes country if not already set
                if not merged[key].get("country") and r.get("country"):
                    merged[key]["country"] = r["country"]
                # Use iTunes image if available
                if r.get("artistImageUrl"):
                    merged[key]["artistImageUrl"] = r["artistImageUrl"]
            else:
                merged[key] = {
                    "name": r["name"],
                    "mbid": "",
                    "itunes_artist_id": r.get("itunes_artist_id"),
                    "soundcloud_permalink": None,
                    "bandcamp_url": None,
                    "bandcamp_band_id": None,
                    "disambiguation": r.get("disambiguation", ""),
                    "type": "",
                    "country": r.get("country", ""),
                    "score": r.get("score", 0),
                    "source": "itunes",
                    "artistImageUrl": r.get("artistImageUrl", ""),
                }

        for key, r in dz_by_name.items():
            entry = merged.get(key)
            if entry is not None:
                entry["deezer_id"] = r.get("deezer_id")
                entry["deezer_url"] = r.get("deezer_url")
                _add_source_tag(entry, "dz")
                if r.get("picture") and not entry.get("artistImageUrl"):
                    entry["artistImageUrl"] = r["picture"]
                entry["score"] = max(entry.get("score", 0), 100)
                entry["nb_albums"] = r.get("nb_albums")
                entry["nb_fans"] = r.get("nb_fans")
            else:
                merged[key] = {
                    "name": r["name"],
                    "mbid": "",
                    "itunes_artist_id": None,
                    "soundcloud_permalink": None,
                    "bandcamp_url": None,
                    "bandcamp_band_id": None,
                    "deezer_id": r.get("deezer_id"),
                    "deezer_url": r.get("deezer_url"),
                    "disambiguation": "",
                    "type": "",
                    "country": "",
                    "score": 100,
                    "source": "deezer",
                    "artistImageUrl": r.get("picture", ""),
                    "nb_albums": r.get("nb_albums"),
                    "nb_fans": r.get("nb_fans"),
                }

        for key, r in sc_by_name.items():
            if key in merged:
                # Name match: link the SoundCloud profile into the entry
                merged[key]["soundcloud_permalink"] = r.get("soundcloud_permalink")
                if merged[key]["source"] in ("musicbrainz", "itunes", "both"):
                    merged[key]["source"] += "+sc"
                if r.get("artistImageUrl") and not merged[key].get("artistImageUrl"):
                    merged[key]["artistImageUrl"] = r["artistImageUrl"]
                if r.get("followers_count") is not None:
                    merged[key]["followers_count"] = r["followers_count"]
                # Prefer the higher score for ranking
                merged[key]["score"] = max(merged[key].get("score", 0), r.get("score", 0))
            else:
                merged[key] = {
                    "name": r["name"],
                    "mbid": "",
                    "itunes_artist_id": None,
                    "soundcloud_permalink": r.get("soundcloud_permalink"),
                    "bandcamp_url": None,
                    "bandcamp_band_id": None,
                    "disambiguation": r.get("disambiguation", ""),
                    "type": r.get("type", ""),
                    "country": r.get("country", ""),
                    "score": r.get("score", 0),
                    "source": "soundcloud",
                    "artistImageUrl": r.get("artistImageUrl", ""),
                    "followers_count": r.get("followers_count"),
                }

        for key, r in bc_by_name.items():
            if key in merged:
                # Name match: link the Bandcamp profile into the entry
                merged[key]["bandcamp_url"] = r.get("bandcamp_url")
                merged[key]["bandcamp_band_id"] = r.get("bandcamp_band_id")
                _add_source_tag(merged[key], "bc")
                if r.get("artistImageUrl") and not merged[key].get("artistImageUrl"):
                    merged[key]["artistImageUrl"] = r["artistImageUrl"]
                # Prefer the higher score for ranking
                merged[key]["score"] = max(merged[key].get("score", 0), r.get("score", 0))
            else:
                merged[key] = {
                    "name": r["name"],
                    "mbid": "",
                    "itunes_artist_id": None,
                    "soundcloud_permalink": None,
                    "bandcamp_url": r.get("bandcamp_url"),
                    "bandcamp_band_id": r.get("bandcamp_band_id"),
                    "disambiguation": r.get("disambiguation", ""),
                    "type": r.get("type", ""),
                    "country": r.get("country", ""),
                    "score": r.get("score", 0),
                    "source": "bandcamp",
                    "artistImageUrl": r.get("artistImageUrl", ""),
                }

        # MB-confirmed IDs (from the skipped platform searches above) take
        # precedence over anything name-merged and are flagged so the UI can
        # show them as verified without refetching.
        if mb_confirmed:
            entry = merged.get(_normalize_name(mb_confirmed["name"]))
            if entry is not None and entry.get("mbid") == mb_confirmed["mbid"]:
                if mb_confirmed.get("itunes_artist_id"):
                    entry["itunes_artist_id"] = mb_confirmed["itunes_artist_id"]
                    entry["_confirmed_apple"] = True
                    if entry.get("source") == "musicbrainz":
                        entry["source"] = "both"
                if mb_confirmed.get("soundcloud_permalink"):
                    entry["soundcloud_permalink"] = mb_confirmed["soundcloud_permalink"]
                    entry["_confirmed_sc"] = True
                    _add_source_tag(entry, "sc")
                if mb_confirmed.get("bandcamp_url"):
                    entry["bandcamp_url"] = mb_confirmed["bandcamp_url"]
                    entry["_confirmed_bc"] = True
                    _add_source_tag(entry, "bc")
                if mb_confirmed.get("deezer_id"):
                    entry["deezer_id"] = mb_confirmed["deezer_id"]
                    entry["deezer_url"] = mb_confirmed.get("deezer_url") or (
                        f"https://www.deezer.com/artist/{mb_confirmed['deezer_id']}"
                    )
                    entry["_confirmed_deezer"] = True
                    _add_source_tag(entry, "dz")
                entry["_mb_streaming"] = mb_confirmed.get("streaming") or []
                entry["_mb_enriched"] = True

        # Add already_tracked info for UI
        result = []
        for r in merged.values():
            key = _normalize_name(r["name"])
            existing = existing_by_name.get(key)
            r["already_tracked"] = existing is not None
            r["existing_mbid"] = existing["mbid"] if existing else None
            r["existing_itunes_id"] = existing.get("itunes_artist_id") if existing else None
            r["existing_bandcamp_url"] = existing.get("bandcamp_url") if existing else None
            r["existing_deezer_id"] = existing.get("deezer_id") if existing else None
            result.append(r)

        # Sort by score descending
        result.sort(key=lambda x: x.get("score", 0), reverse=True)
        return result


@app.post("/api/itunes/search")
async def search_itunes_artists(body: iTunesArtistSearchRequest):
    """Search for artists specifically on iTunes."""
    results = await itunes.search_artist(body.query, country=body.country)
    return results


@app.get("/api/itunes/album-count")
async def itunes_album_count(artist_id: int = Query(...), country: str = Query("us")):
    """Return an artist's album count (for telling same-name artists apart)."""
    try:
        albums, capped = await itunes.get_artist_album_count(artist_id, country=country or "us")
    except Exception as e:
        return {"artist_id": artist_id, "albums": None, "capped": False, "error": _error_message(e)}
    return {"artist_id": artist_id, "albums": albums, "capped": capped}


@app.post("/api/artists")
async def add_artist(body: ArtistAddRequest):
    """Add or link an artist.
    
    If artist already exists by name match, links the new source ID to existing entry.
    Otherwise creates a new artist entry.
    """
    import re

    def normalize(name: str) -> str:
        name = name.lower().strip()
        name = re.sub(r'[^\w\s]', '', name)
        name = re.sub(r'\s+', ' ', name)
        return name

    # Bandcamp IDs are stored as the bare host (artist.bandcamp.com) so
    # pasted URLs and the search-result host resolve to the same artist.
    if body.source == "bandcamp" and body.id:
        body.id = bandcamp.normalize_profile_url(body.id) or body.id.strip().lower()

    dz_identity = None
    if body.source == "deezer":
        if "deezer" not in _enabled_sources():
            return {"status": "error", "message": "Deezer source is disabled"}
        try:
            dz_identity = await deezer.resolve_artist(body.id)
        except Exception as e:
            return {"status": "error", "message": f"Deezer artist lookup failed: {_error_message(e)}"}
        if not dz_identity:
            return {"status": "error", "message": "Invalid Deezer artist ID or URL"}
        body.id = str(dz_identity["deezer_id"])
        body.name = dz_identity.get("name") or body.name

    # Explicit link from the link-source modal. The user picked which tracked
    # row to link onto, so a platform display name that differs from the
    # tracked name must never spawn a new artist entry.
    if body.source == "deezer" and body.artist_id is not None:
        target = db.get_artist_by_id(body.artist_id)
        if target is None:
            return {"status": "error", "message": "Artist not found"}
        owner = db.get_artist_by_deezer_id(dz_identity["deezer_id"])
        if owner and owner["id"] == target["id"]:
            return {"status": "already_exists", "artist": target}
        if owner and owner["id"] != target["id"] and not body.force:
            return {
                "status": "conflict",
                "message": f"already linked to {owner.get('name', '')}",
                "conflicting_artist": {"id": owner["id"], "name": owner.get("name", "")},
                "artist": target,
            }
        if owner and owner["id"] != target["id"]:
            db.unlink_artist_deezer(owner["id"])
            target = db.get_artist_by_id(body.artist_id)
            if target is None:
                return {"status": "error", "message": "Artist not found"}

        current = target.get("deezer_id")
        if current and current != dz_identity["deezer_id"]:
            conn = db.get_db()
            conn.execute(
                "DELETE FROM releases WHERE artist_id = ? AND source = 'deezer'",
                (target["id"],),
            )
            conn.commit()

        artist = db.link_artist(
            artist_id=target["id"],
            mbid=target.get("mbid", ""),
            itunes_artist_id=target.get("itunes_artist_id"),
            soundcloud_permalink=target.get("soundcloud_permalink"),
            bandcamp_url=target.get("bandcamp_url"),
            bandcamp_band_id=target.get("bandcamp_band_id"),
            deezer_id=dz_identity["deezer_id"],
            deezer_url=dz_identity["deezer_url"],
        )
        count = await _store_deezer_releases(artist["id"], dz_identity)
        await _dedupe_releases(artist_id=artist["id"])
        _schedule_note_fill(artist["id"])
        _schedule_source_backfill(artist["id"])
        return {"status": "linked", "artist": artist, "releases_imported": count}

    if body.source == "bandcamp" and body.artist_id is not None:
        target = db.get_artist_by_id(body.artist_id)
        if target is None:
            return {"status": "error", "message": "Artist not found"}
        host = (body.id or "").strip().lower()
        if not host:
            return {"status": "error", "message": "Missing Bandcamp URL"}
        band_id = await _resolve_bandcamp_band_id(host, body.bandcamp_band_id)

        owner = db.get_artist_by_bandcamp_url(host)
        if owner and owner["id"] == target["id"]:
            # Re-link with a freshly resolved band id (e.g. an imported row or
            # an MB-confirmed URL that was stored without one).
            if band_id and str(target.get("bandcamp_band_id") or "") != band_id:
                target = db.link_artist(
                    artist_id=target["id"],
                    mbid=target.get("mbid", ""),
                    itunes_artist_id=target.get("itunes_artist_id"),
                    soundcloud_permalink=target.get("soundcloud_permalink"),
                    bandcamp_url=host,
                    bandcamp_band_id=band_id,
                )
            return {"status": "already_exists", "artist": target}
        if owner and owner["id"] != target["id"] and not body.force:
            return {
                "status": "conflict",
                "message": f"already linked to {owner.get('name', '')}",
                "conflicting_artist": {"id": owner["id"], "name": owner.get("name", "")},
                "artist": target,
            }
        if owner and owner["id"] != target["id"] and body.force:
            # Confirmed replace: unlink from the old owner first.
            db.unlink_artist_bandcamp(owner["id"])
            target = db.get_artist_by_id(body.artist_id)
            if target is None:
                return {"status": "error", "message": "Artist not found"}

        # Target already points at a different profile: drop its old BC
        # releases so two profiles' releases don't mix under one row.
        current = (target.get("bandcamp_url") or "").strip().lower()
        if current and current != host:
            conn = db.get_db()
            conn.execute(
                "DELETE FROM releases WHERE artist_id = ? AND source = 'bandcamp'",
                (target["id"],),
            )
            conn.commit()

        artist = db.link_artist(
            artist_id=target["id"],
            mbid=target.get("mbid", ""),
            itunes_artist_id=target.get("itunes_artist_id"),
            soundcloud_permalink=target.get("soundcloud_permalink"),
            bandcamp_url=host,
            bandcamp_band_id=band_id,
        )

        count = 0
        releases = await bandcamp.get_artist_releases(
            host,
            known_item_ids=db.get_artist_bandcamp_item_ids(artist["id"]),
            band_id=band_id,
        )
        async with db.batch():
            for rel in releases:
                inserted = db.add_release(
                    mbid=rel["mbid"],
                    artist_id=artist["id"],
                    title=rel["title"],
                    release_type=rel["type"],
                    release_date=rel.get("date", ""),
                    notified=1,
                    source="bandcamp",
                    bandcamp_item_id=rel.get("bandcamp_item_id"),
                    bandcamp_item_type=rel.get("bandcamp_item_type"),
                    artwork_url=rel.get("artwork_url", ""),
                    mb_url=rel.get("url", ""),
                    track_titles=rel.get("track_titles") or [],
                    track_count=rel.get("track_count"),
                )
                if inserted:
                    count += 1

        await _dedupe_releases(artist_id=artist["id"])
        _schedule_note_fill(artist["id"])
        _schedule_source_backfill(artist["id"])
        return {"status": "linked", "artist": artist, "releases_imported": count}

    if body.source == "soundcloud" and body.artist_id is not None:
        target = db.get_artist_by_id(body.artist_id)
        if target is None:
            return {"status": "error", "message": "Artist not found"}
        permalink = (body.id or "").strip()
        if not permalink:
            return {"status": "error", "message": "Missing SoundCloud permalink"}

        owner = db.get_artist_by_soundcloud_permalink(permalink)
        if owner and owner["id"] == target["id"]:
            return {"status": "already_exists", "artist": target}
        if owner and owner["id"] != target["id"] and not body.force:
            return {
                "status": "conflict",
                "message": f"already linked to {owner.get('name', '')}",
                "conflicting_artist": {"id": owner["id"], "name": owner.get("name", "")},
                "artist": target,
            }
        if owner and owner["id"] != target["id"] and body.force:
            # Confirmed replace: unlink from the old owner first (also
            # deletes the old owner's SC releases, same as manual unlink).
            db.unlink_artist_soundcloud(owner["id"])
            target = db.get_artist_by_id(body.artist_id)
            if target is None:
                return {"status": "error", "message": "Artist not found"}

        # Target already points at a different profile: drop its old SC
        # releases so two profiles' tracks don't mix under one row.
        current = (target.get("soundcloud_permalink") or "").strip()
        if current and current != permalink:
            conn = db.get_db()
            conn.execute(
                "DELETE FROM releases WHERE artist_id = ? AND source = 'soundcloud'",
                (target["id"],),
            )
            conn.commit()

        artist = db.link_artist(
            artist_id=target["id"],
            mbid=target.get("mbid", ""),
            itunes_artist_id=target.get("itunes_artist_id"),
            soundcloud_permalink=permalink,
        )

        count = 0
        releases = await soundcloud.get_artist_releases(permalink)
        async with db.batch():
            for rel in releases:
                inserted = db.add_release(
                    mbid=rel["mbid"],
                    artist_id=artist["id"],
                    title=rel["title"],
                    release_type=rel["type"],
                    release_date=rel.get("date", ""),
                    notified=1,
                    source="soundcloud",
                    soundcloud_track_id=rel.get("soundcloud_track_id", ""),
                    soundcloud_playlist_id=rel.get("soundcloud_playlist_id") or None,
                    artwork_url=rel.get("artwork_url", ""),
                    mb_url=rel.get("url", ""),
                    track_titles=rel.get("track_titles") or [],
                    track_count=rel.get("track_count"),
                )
                if inserted:
                    count += 1

        await _dedupe_releases(artist_id=artist["id"])
        _schedule_note_fill(artist["id"])
        _schedule_source_backfill(artist["id"])
        return {"status": "linked", "artist": artist, "releases_imported": count}

    # Check if artist already exists by exact ID match
    existing_by_id = None
    if body.source == "musicbrainz":
        existing_by_id = db.get_artist_by_mbid(body.id)
    elif body.source == "itunes":
        existing_by_id = db.get_artist_by_itunes_id(int(body.id))
    elif body.source == "soundcloud":
        existing_by_id = db.get_artist_by_soundcloud_permalink(body.id)
    elif body.source == "bandcamp":
        existing_by_id = db.get_artist_by_bandcamp_url(body.id)
    elif body.source == "deezer":
        existing_by_id = db.get_artist_by_deezer_id(dz_identity["deezer_id"])

    if existing_by_id:
        return {"status": "already_exists", "artist": existing_by_id}

        # Check if artist exists by name match (for linking)
    all_artists = db.get_all_artists()
    name_key = normalize(body.name)
    existing_by_name = None
    for a in all_artists:
        if normalize(a["name"]) == name_key:
            existing_by_name = a
            break
    
    if existing_by_name:
        # Guard: the incoming source ID may already be owned by a DIFFERENT
        # tracked artist (e.g. an MB-confirmed SC permalink that belongs to
        # another name variant). Stealing it would corrupt both rows, so
        # return the same conflict shape the link-source modal uses and let
        # the UI show the existing "already taken" prompt.
        owner = None
        try:
            if body.source == "musicbrainz" and body.id:
                owner = db.get_artist_by_mbid(body.id)
            elif body.source == "itunes" and body.id:
                owner = db.get_artist_by_itunes_id(int(body.id))
            elif body.source == "soundcloud" and body.id:
                owner = db.get_artist_by_soundcloud_permalink(body.id)
            elif body.source == "bandcamp" and body.id:
                owner = db.get_artist_by_bandcamp_url(body.id)
            elif body.source == "deezer" and body.id:
                owner = db.get_artist_by_deezer_id(dz_identity["deezer_id"])
        except (ValueError, TypeError):
            owner = None
        if owner and owner["id"] != existing_by_name["id"]:
            return {
                "status": "conflict",
                "message": f"already linked to {owner.get('name', '')}",
                "conflicting_artist": {"id": owner["id"], "name": owner.get("name", "")},
                "artist": existing_by_name,
            }
        # Link the new source ID to existing artist
        bc_url = body.id if body.source == "bandcamp" else existing_by_name.get("bandcamp_url")
        bc_band_id = (
            await _resolve_bandcamp_band_id(body.id, body.bandcamp_band_id)
            if body.source == "bandcamp"
            else existing_by_name.get("bandcamp_band_id")
        )
        if body.source == "bandcamp":
            current_bc = (existing_by_name.get("bandcamp_url") or "").strip().lower()
            if current_bc and current_bc != body.id:
                # Switching profiles: drop the old profile's releases so two
                # Bandcamp catalogs don't mix under one artist row.
                conn = db.get_db()
                conn.execute(
                    "DELETE FROM releases WHERE artist_id = ? AND source = 'bandcamp'",
                    (existing_by_name["id"],),
                )
                conn.commit()
        if body.source == "deezer":
            current_dz = existing_by_name.get("deezer_id")
            if current_dz and current_dz != dz_identity["deezer_id"]:
                conn = db.get_db()
                conn.execute(
                    "DELETE FROM releases WHERE artist_id = ? AND source = 'deezer'",
                    (existing_by_name["id"],),
                )
                conn.commit()
        artist = db.link_artist(
            artist_id=existing_by_name["id"],
            mbid=body.id if body.source == "musicbrainz" else existing_by_name.get("mbid", ""),
            itunes_artist_id=int(body.id) if body.source == "itunes" else existing_by_name.get("itunes_artist_id"),
            soundcloud_permalink=body.id if body.source == "soundcloud" else existing_by_name.get("soundcloud_permalink"),
            bandcamp_url=bc_url,
            bandcamp_band_id=bc_band_id,
            deezer_id=(
                dz_identity["deezer_id"] if body.source == "deezer"
                else existing_by_name.get("deezer_id")
            ),
            deezer_url=(
                dz_identity["deezer_url"] if body.source == "deezer"
                else existing_by_name.get("deezer_url")
            ),
        )

        # Import releases for the linked source. Fetch outside db.batch() so
        # the process-wide batch lock is never held across network I/O.
        count = 0
        releases = None
        if body.source == "musicbrainz":
            releases = await _get_artist_catalog(body.id)
        elif body.source == "itunes":
            releases = await itunes.get_artist_releases(int(body.id), artist_name=body.name)
        elif body.source == "soundcloud":
            releases = await soundcloud.get_artist_releases(body.id)
        elif body.source == "bandcamp":
            releases = await bandcamp.get_artist_releases(
                body.id,
                known_item_ids=db.get_artist_bandcamp_item_ids(artist["id"]),
                band_id=bc_band_id,
            )
        elif body.source == "deezer":
            count = await _store_deezer_releases(artist["id"], dz_identity)

        pending_tracklists: list[tuple[int, str]] = []
        pending_tracklist_dates: dict[int, str] = {}
        if releases is not None:
            async with db.batch():
                if body.source == "musicbrainz":
                    for rel in releases:
                        inserted = db.add_release(
                            mbid=rel["mbid"],
                            artist_id=artist["id"],
                            title=rel["title"],
                            release_type=rel["type"],
                            release_date=rel["date"],
                            notified=1,
                            source="musicbrainz",
                            mb_url=rel.get("url", ""),
                            credits=json.dumps(rel.get("credits") or []),
                            track_count=rel.get("track_count"),
                        )
                        if inserted:
                            count += 1
                            if rel["type"] in ("Album", "EP"):
                                release_row = db.get_release_by_mbid(rel["mbid"], artist["id"])
                                if release_row:
                                    pending_tracklists.append((release_row["id"], rel["mbid"]))
                                    pending_tracklist_dates[release_row["id"]] = rel.get("date", "")
                    # Hide lower-priority copies named by the new MB rows.
                    db.hide_lower_priority_title_duplicates(artist["id"], "musicbrainz")
                elif body.source == "itunes":
                    for rel in releases:
                        inserted = db.add_release(
                            mbid=str(rel["id"]),
                            artist_id=artist["id"],
                            title=rel["title"],
                            release_type=rel["type"],
                            release_date=rel.get("date", ""),
                            notified=1,
                            source="itunes",
                            itunes_collection_id=str(rel["id"]),
                            track_count=rel.get("track_count"),
                            artwork_url=rel.get("artwork_url", ""),
                        )
                        if inserted:
                            count += 1
                    # Hide copies ranked below iTunes for these titles.
                    db.hide_lower_priority_title_duplicates(artist["id"], "itunes")
                elif body.source == "soundcloud":
                    # Store every fetched track/playlist; dedup runs after import.
                    for rel in releases:
                        inserted = db.add_release(
                            mbid=rel["mbid"],
                            artist_id=artist["id"],
                            title=rel["title"],
                            release_type=rel["type"],
                            release_date=rel.get("date", ""),
                            notified=1,
                            source="soundcloud",
                            soundcloud_track_id=rel.get("soundcloud_track_id", ""),
                            soundcloud_playlist_id=rel.get("soundcloud_playlist_id") or None,
                            artwork_url=rel.get("artwork_url", ""),
                            mb_url=rel.get("url", ""),
                            track_titles=rel.get("track_titles") or [],
                            track_count=rel.get("track_count"),
                        )
                        if inserted:
                            count += 1
                elif body.source == "bandcamp":
                    for rel in releases:
                        inserted = db.add_release(
                            mbid=rel["mbid"],
                            artist_id=artist["id"],
                            title=rel["title"],
                            release_type=rel["type"],
                            release_date=rel.get("date", ""),
                            notified=1,
                            source="bandcamp",
                            bandcamp_item_id=rel.get("bandcamp_item_id"),
                            bandcamp_item_type=rel.get("bandcamp_item_type"),
                            artwork_url=rel.get("artwork_url", ""),
                            mb_url=rel.get("url", ""),
                            track_titles=rel.get("track_titles") or [],
                            track_count=rel.get("track_count"),
                        )
                        if inserted:
                            count += 1
            if body.source == "musicbrainz":
                await _fetch_tracklists_parallel(
                    pending_tracklists, body.id, pending_tracklist_dates
                )

        await _dedupe_releases(artist_id=artist["id"])
        _schedule_note_fill(artist["id"])
        _schedule_source_backfill(artist["id"])
        return {"status": "linked", "artist": artist, "releases_imported": count}

    # Create new artist entry
    bc_url = body.id if body.source == "bandcamp" else None
    bc_band_id = (
        await _resolve_bandcamp_band_id(bc_url, body.bandcamp_band_id)
        if bc_url else None
    )
    artist = db.add_artist(
        mbid=body.id if body.source == "musicbrainz" else "",
        name=body.name,
        disambiguation=body.disambiguation,
        note_source=_note_source_for_add(body.source, body.disambiguation),
        itunes_artist_id=int(body.id) if body.source == "itunes" else None,
        soundcloud_permalink=body.id if body.source == "soundcloud" else None,
        bandcamp_url=bc_url,
        bandcamp_band_id=bc_band_id,
        deezer_id=dz_identity["deezer_id"] if dz_identity else None,
        deezer_url=dz_identity["deezer_url"] if dz_identity else None,
    )

    # Import releases based on source. Fetch outside db.batch() so the
    # process-wide batch lock is never held across network I/O.
    count = 0
    releases = None
    if body.source == "musicbrainz":
        releases = await _get_artist_catalog(body.id)
    elif body.source == "itunes":
        releases = await itunes.get_artist_releases(int(body.id), artist_name=body.name)
    elif body.source == "soundcloud":
        releases = await soundcloud.get_artist_releases(body.id)
    elif body.source == "bandcamp":
        releases = await bandcamp.get_artist_releases(
            body.id,
            known_item_ids=db.get_artist_bandcamp_item_ids(artist["id"]),
            band_id=bc_band_id,
        )
    elif body.source == "deezer":
        count = await _store_deezer_releases(artist["id"], dz_identity)

    pending_tracklists: list[tuple[int, str]] = []
    pending_tracklist_dates: dict[int, str] = {}
    if releases is not None:
        async with db.batch():
            if body.source == "musicbrainz":
                # (release row id, release-group mbid) for new albums/EPs —
                # tracklists fetched in parallel after the loop instead of
                # one awaited request per album.
                for rel in releases:
                    inserted = db.add_release(
                        mbid=rel["mbid"],
                        artist_id=artist["id"],
                        title=rel["title"],
                        release_type=rel["type"],
                        release_date=rel["date"],
                        notified=1,
                        source="musicbrainz",
                        mb_url=rel.get("url", ""),
                        credits=json.dumps(rel.get("credits") or []),
                        track_count=rel.get("track_count"),
                    )
                    if inserted:
                        count += 1
                        # Fetch and store tracklist for albums/EPs (used for SC dedup)
                        if rel["type"] in ("Album", "EP"):
                            release_row = db.get_release_by_mbid(rel["mbid"], artist["id"])
                            if release_row:
                                pending_tracklists.append((release_row["id"], rel["mbid"]))
                                pending_tracklist_dates[release_row["id"]] = rel.get("date", "")
                db.hide_lower_priority_title_duplicates(artist["id"], "musicbrainz")
            elif body.source == "itunes":
                for rel in releases:
                    inserted = db.add_release(
                        mbid=str(rel["id"]),
                        artist_id=artist["id"],
                        title=rel["title"],
                        release_type=rel["type"],
                        release_date=rel.get("date", ""),
                        notified=1,
                        source="itunes",
                        itunes_collection_id=str(rel["id"]),
                        track_count=rel.get("track_count"),
                        artwork_url=rel.get("artwork_url", ""),
                    )
                    if inserted:
                        count += 1
                db.hide_lower_priority_title_duplicates(artist["id"], "itunes")
            elif body.source == "soundcloud":
                # Store every fetched track/playlist; dedup runs after import.
                for rel in releases:
                    inserted = db.add_release(
                        mbid=rel["mbid"],
                        artist_id=artist["id"],
                        title=rel["title"],
                        release_type=rel["type"],
                        release_date=rel.get("date", ""),
                        notified=1,
                        source="soundcloud",
                        soundcloud_track_id=rel.get("soundcloud_track_id", ""),
                        soundcloud_playlist_id=rel.get("soundcloud_playlist_id") or None,
                        artwork_url=rel.get("artwork_url", ""),
                        mb_url=rel.get("url", ""),
                        track_titles=rel.get("track_titles") or [],
                        track_count=rel.get("track_count"),
                    )
                    if inserted:
                        count += 1
            elif body.source == "bandcamp":
                for rel in releases:
                    inserted = db.add_release(
                        mbid=rel["mbid"],
                        artist_id=artist["id"],
                        title=rel["title"],
                        release_type=rel["type"],
                        release_date=rel.get("date", ""),
                        notified=1,
                        source="bandcamp",
                        bandcamp_item_id=rel.get("bandcamp_item_id"),
                        bandcamp_item_type=rel.get("bandcamp_item_type"),
                        artwork_url=rel.get("artwork_url", ""),
                        mb_url=rel.get("url", ""),
                        track_titles=rel.get("track_titles") or [],
                        track_count=rel.get("track_count"),
                    )
                    if inserted:
                        count += 1
        if body.source == "musicbrainz":
            await _fetch_tracklists_parallel(
                pending_tracklists, body.id, pending_tracklist_dates
            )

    await _dedupe_releases(artist_id=artist["id"])
    _schedule_note_fill(artist["id"])
    _schedule_source_backfill(artist["id"])
    return {"status": "added", "artist": artist, "releases_imported": count}


@app.delete("/api/artists/{artist_id}")
async def remove_artist(artist_id: int):
    db.remove_artist(artist_id)
    return {"status": "removed"}


@app.post("/api/artists/{artist_id}/unlink-itunes")
async def unlink_artist_itunes(artist_id: int):
    artist = db.unlink_artist_itunes(artist_id)
    # A hidden complementary copy may now be the only version left.
    await _dedupe_releases(artist_id=artist_id)
    return {"status": "unlinked", "artist": artist}


@app.post("/api/artists/{artist_id}/unlink-musicbrainz")
@app.post("/api/artists/{artist_id}/unlink-mb")
async def unlink_artist_mb(artist_id: int):
    artist = db.unlink_artist_mb(artist_id)
    # iTunes/Bandcamp/SoundCloud copies hidden in favour of MB must fill back in.
    await _dedupe_releases(artist_id=artist_id)
    return {"status": "unlinked", "artist": artist}


@app.post("/api/artists/{artist_id}/unlink-soundcloud")
async def unlink_artist_soundcloud(artist_id: int):
    artist = db.unlink_artist_soundcloud(artist_id)
    await _dedupe_releases(artist_id=artist_id)
    return {"status": "unlinked", "artist": artist}


@app.post("/api/artists/{artist_id}/unlink-bandcamp")
async def unlink_artist_bandcamp(artist_id: int):
    artist = db.unlink_artist_bandcamp(artist_id)
    await _dedupe_releases(artist_id=artist_id)
    return {"status": "unlinked", "artist": artist}


@app.post("/api/artists/{artist_id}/unlink-deezer")
async def unlink_artist_deezer(artist_id: int):
    artist = db.unlink_artist_deezer(artist_id)
    await _dedupe_releases(artist_id=artist_id)
    return {"status": "unlinked", "artist": artist}


class ArchiveUpdate(BaseModel):
    archived: bool = True


@app.post("/api/artists/{artist_id}/archive")
async def set_artist_archived(artist_id: int, body: ArchiveUpdate):
    """Archive an artist so full scans skip it, or unarchive to include it again."""
    artist = db.set_artist_archived(artist_id, body.archived)
    if artist is None:
        return {"status": "error", "message": "Artist not found"}
    return {"status": "ok", "artist": artist}


class FavoriteUpdate(BaseModel):
    favorite: bool = True


@app.post("/api/artists/{artist_id}/favorite")
async def set_artist_favorite(artist_id: int, body: FavoriteUpdate):
    """Star/unstar an artist (priority group checked first)."""
    artist = db.set_artist_favorite(artist_id, body.favorite)
    if artist is None:
        return {"status": "error", "message": "Artist not found"}
    return {"status": "ok", "artist": artist}


class DisambiguationUpdate(BaseModel):
    disambiguation: str = ""


@app.post("/api/artists/{artist_id}/disambiguation")
async def set_artist_disambiguation(artist_id: int, body: DisambiguationUpdate):
    """Set a tracked artist's disambiguation note (free text, may be empty)."""
    artist = db.update_artist_disambiguation(artist_id, body.disambiguation or "")
    if artist is None:
        return {"status": "error", "message": "Artist not found"}
    return {"status": "ok", "artist": artist}


@app.post("/api/artists/backfill-notes")
async def start_backfill_artist_notes():
    """Start a background backfill of blank artist notes from linked profiles."""
    return {"status": "ok", **_start_note_backfill()}


@app.get("/api/artists/backfill-notes")
async def get_backfill_artist_notes_status():
    """Progress of the background artist-note backfill."""
    return {"status": "ok", **_note_backfill_snapshot()}


@app.post("/api/artists/backfill-sources")
async def start_backfill_artist_sources():
    """Fill missing platform links from MusicBrainz artist URL relations."""
    return {"status": "ok", **_start_source_backfill(include_checked=True)}


@app.get("/api/artists/backfill-sources")
async def get_backfill_artist_sources_status():
    """Progress of the background source-link backfill."""
    return {"status": "ok", **_source_backfill_snapshot()}


@app.get("/api/artists/export")
async def export_artists():
    """Export tracked artists as a JSON file."""
    from fastapi.responses import Response

    payload = db.artists_export_payload()
    return Response(
        content=json.dumps(payload, indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="music-release-tracker-artists.json"'
        },
    )


@app.post("/api/artists/import")
async def import_artists(request: Request):
    """Import artists from a JSON file."""
    form = await request.form()
    file = form.get("file")
    if not file:
        return {"status": "error", "message": "No file provided"}

    content = await file.read()
    try:
        text = content.decode("utf-8-sig")
        data = json.loads(text)
    except (AttributeError, TypeError, ValueError, UnicodeDecodeError):
        return {"status": "error", "message": "Invalid JSON"}

    if not isinstance(data, dict):
        return {"status": "error", "message": "Invalid JSON"}
    artists_data = data.get("artists", [])
    if not isinstance(artists_data, list):
        return {"status": "error", "message": "Invalid artists list"}
    if any(not isinstance(entry, dict) for entry in artists_data):
        return {"status": "error", "message": "Invalid artist entry"}
    added = 0
    skipped = 0
    errors = []
    for entry in artists_data:
        mbid = entry.get("mbid")
        name = entry.get("name")
        disambiguation = entry.get("disambiguation", "")
        note_source = str(entry.get("note_source") or "").strip().lower()
        if note_source not in artist_notes.SOURCE_LABELS:
            note_source = ""
        itunes_artist_id = entry.get("itunes_artist_id")
        soundcloud_permalink = entry.get("soundcloud_permalink")
        bandcamp_url = entry.get("bandcamp_url")
        bandcamp_band_id = entry.get("bandcamp_band_id")
        deezer_id = entry.get("deezer_id")
        deezer_url = entry.get("deezer_url")
        raw_confirmed = entry.get("mb_confirmed_links")
        if isinstance(raw_confirmed, str) and raw_confirmed.strip():
            try:
                raw_confirmed = json.loads(raw_confirmed)
            except (TypeError, ValueError):
                raw_confirmed = {}
        mb_confirmed_links = {}
        if isinstance(raw_confirmed, dict):
            mb_confirmed_links = {
                str(key): str(value)
                for key, value in raw_confirmed.items()
                if str(key) in ("itunes", "soundcloud", "bandcamp", "deezer")
                and value not in (None, "")
            }
        links_checked_at = str(entry.get("links_checked_at") or "").strip()
        archived = bool(entry.get("archived", False))
        favorite = bool(entry.get("favorite", False))
        if bandcamp_url:
            # Accept full URLs from hand-edited exports; store the bare host.
            bandcamp_url = (
                bandcamp.normalize_profile_url(bandcamp_url)
                or str(bandcamp_url).strip().lower()
            )
        if bandcamp_band_id:
            bandcamp_band_id = str(bandcamp_band_id).strip() or None
        if itunes_artist_id:
            try:
                itunes_artist_id = int(itunes_artist_id)
            except (ValueError, TypeError):
                itunes_artist_id = None
        if deezer_id not in (None, ""):
            try:
                deezer_id = int(deezer_id)
            except (ValueError, TypeError):
                deezer_id = None
        else:
            deezer_id = None
        deezer_url = str(deezer_url).strip() if deezer_url else None
        if deezer_url and not deezer_url.lower().startswith(("http://", "https://")):
            deezer_url = None
        if not deezer_id and deezer_url:
            deezer_id = deezer.parse_artist_url(deezer_url)
        if not name:
            errors.append(f"Invalid entry (no name): {entry}")
            continue
        existing = None
        if mbid:
            existing = db.get_artist_by_mbid(mbid)
        if not existing and itunes_artist_id:
            existing = db.get_artist_by_itunes_id(itunes_artist_id)
        if not existing and soundcloud_permalink:
            existing = db.get_artist_by_soundcloud_permalink(soundcloud_permalink)
        if not existing and bandcamp_url:
            existing = db.get_artist_by_bandcamp_url(bandcamp_url)
        if not existing and deezer_id:
            existing = db.get_artist_by_deezer_id(deezer_id)
        if not existing and deezer_url:
            existing = db.get_artist_by_deezer_url(deezer_url)
        if existing:
            skipped += 1
            continue
        try:
            db.add_artist(
                mbid or "", name, disambiguation,
                itunes_artist_id=itunes_artist_id,
                soundcloud_permalink=soundcloud_permalink,
                bandcamp_url=bandcamp_url,
                bandcamp_band_id=bandcamp_band_id,
                deezer_id=deezer_id,
                deezer_url=deezer_url,
                archived=archived,
                favorite=favorite,
                note_source=note_source,
                mb_confirmed_links=mb_confirmed_links,
                links_checked_at=links_checked_at,
            )
            added += 1
        except Exception as e:
            errors.append(f"Failed to add {name}: {e}")

    if added:
        _start_source_backfill(include_checked=False)
    return {"status": "ok", "added": added, "skipped": skipped, "errors": errors}
