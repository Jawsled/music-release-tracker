"""Public, keyless Deezer API provider.

The module only reads Deezer's public API. It normalizes artist, album and track
responses for the release tracker and follows Deezer's pagination without using
an unvalidated redirect URL.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import date
from urllib.parse import urlparse

import httpx

API_URL = "https://api.deezer.com"
USER_AGENT = "MusicReleaseTracker/0.1.0 (https://github.com/placeholder)"
PAGE_SIZE = 100
MAX_SEARCH_ARTISTS = 100
MAX_ALBUM_PAGES = 20
MIN_REQUEST_INTERVAL = 1.0
MAX_NET_RETRIES = 3

logger = logging.getLogger("music-release-tracker.deezer")

_client: httpx.AsyncClient | None = None
_last_request_time = 0.0
_request_lock = asyncio.Lock()
_NUMERIC_ID_RE = re.compile(r"^\d{1,20}$")
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
    return _client


async def _pace_request() -> None:
    """Space request starts while allowing unrelated requests to overlap."""
    global _last_request_time
    while True:
        async with _request_lock:
            now = time.monotonic()
            elapsed = now - _last_request_time
            if elapsed >= MIN_REQUEST_INTERVAL:
                _last_request_time = now
                return
            delay = MIN_REQUEST_INTERVAL - elapsed
        await asyncio.sleep(delay)


async def _get_json(url: str, params: dict | None = None) -> dict:
    """GET a JSON object with bounded retries for transient API failures."""
    last_error: Exception | None = None
    for attempt in range(MAX_NET_RETRIES + 1):
        await _pace_request()
        try:
            response = await _get_client().get(url, params=params)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("Deezer returned a non-object JSON response")
            return payload
        except httpx.HTTPStatusError as exc:
            last_error = exc
            status = exc.response.status_code
            if status in (429, 503) and attempt < MAX_NET_RETRIES:
                logger.warning(
                    "Deezer rate limit/response %s on %s; retrying %s/%s",
                    status,
                    url,
                    attempt + 1,
                    MAX_NET_RETRIES,
                )
                await asyncio.sleep(5.0 * (2 ** attempt))
                continue
            logger.error("Deezer HTTP %s on %s", status, url)
            raise
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            last_error = exc
            if attempt < MAX_NET_RETRIES:
                await asyncio.sleep(2.0 * (2 ** attempt))
                continue
            logger.error("Deezer network failure on %s after retries", url)
            raise
        except (ValueError, httpx.DecodingError) as exc:
            last_error = exc
            logger.error("Deezer returned invalid JSON on %s", url)
            raise
    if last_error is not None:
        raise last_error
    raise RuntimeError("Deezer request failed")


def _numeric_id(value) -> int | None:
    text = str(value or "").strip()
    if not _NUMERIC_ID_RE.fullmatch(text):
        return None
    try:
        return int(text)
    except ValueError:
        return None


def parse_artist_url(value) -> int | None:
    """Extract a numeric artist ID from a Deezer artist URL or numeric ID."""
    text = str(value or "").strip()
    direct = _numeric_id(text)
    if direct is not None:
        return direct
    try:
        parsed = urlparse(text)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in ("deezer.com", "www.deezer.com"):
        return None
    parts = [part for part in parsed.path.split("/") if part]
    for index, part in enumerate(parts[:-1]):
        if part.lower() == "artist":
            artist_id = _numeric_id(parts[index + 1])
            if artist_id is not None:
                return artist_id
    return None


def _artist_url(artist_id: int, raw_url: str = "") -> str:
    if raw_url:
        try:
            parsed = urlparse(raw_url)
            host = (parsed.hostname or "").lower()
            if parsed.scheme == "https" and host in ("deezer.com", "www.deezer.com"):
                return raw_url
        except ValueError:
            pass
    return f"https://www.deezer.com/artist/{artist_id}"


def _normalize_artist(raw: dict) -> dict | None:
    artist_id = _numeric_id(raw.get("id"))
    name = str(raw.get("name") or "").strip()
    if artist_id is None or not name:
        return None
    return {
        "deezer_id": artist_id,
        "name": name,
        "deezer_url": _artist_url(artist_id, str(raw.get("link") or "")),
        "picture": str(
            raw.get("picture_xl")
            or raw.get("picture_big")
            or raw.get("picture_medium")
            or raw.get("picture")
            or ""
        ),
        "nb_albums": int(raw.get("nb_album") or raw.get("nb_albums") or 0),
        "nb_fans": int(raw.get("nb_fan") or raw.get("nb_fans") or 0),
    }


def _normalize_date(value) -> str:
    text = str(value or "").strip()
    match = _DATE_RE.match(text)
    if not match:
        return ""
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
    except ValueError:
        return ""


def _release_type(record_type: str) -> str:
    return {
        "album": "Album",
        "ep": "EP",
        "single": "Single",
    }.get((record_type or "").strip().lower(), "Other")


def _normalize_track(raw: dict) -> dict | None:
    track_id = _numeric_id(raw.get("id"))
    title = str(raw.get("title") or "").strip()
    if track_id is None or not title:
        return None
    artist = raw.get("artist") or {}
    artist_id = _numeric_id(artist.get("id"))
    duration = int(raw.get("duration") or 0)
    position = int(
        raw.get("track_position") or raw.get("position") or raw.get("track_number") or 0
    )
    return {
        "deezer_track_id": track_id,
        "title": title,
        "isrc": str(raw.get("isrc") or ""),
        "duration": duration,
        "position": position,
        "disc_number": int(raw.get("disk_number") or raw.get("disc_number") or 1),
        "artist_name": str(artist.get("name") or ""),
        "artist_id": artist_id,
        "url": str(raw.get("link") or ""),
        # Feed/UI tracklist shape (same keys as iTunes/Bandcamp/SoundCloud):
        # track number label, length in milliseconds and credits list.
        "number": str(position),
        "length": duration * 1000,
        "credits": [],
    }


def _normalize_album(raw: dict, include_tracklist: bool = True) -> dict | None:
    album_id = _numeric_id(raw.get("id"))
    title = str(raw.get("title") or "").strip()
    if album_id is None or not title:
        return None
    record_type = str(raw.get("record_type") or "other")
    release_type = _release_type(record_type)
    tracklist = []
    if include_tracklist and isinstance(raw.get("tracklist"), list):
        for track in raw.get("tracklist"):
            if not isinstance(track, dict):
                continue
            normalized = _normalize_track(track)
            if normalized is not None:
                tracklist.append(normalized)
    return {
        "deezer_album_id": album_id,
        "title": title,
        "type": release_type,
        "date": _normalize_date(raw.get("release_date")),
        "url": str(raw.get("link") or f"https://www.deezer.com/album/{album_id}"),
        "artwork_url": str(
            raw.get("cover_xl")
            or raw.get("cover_big")
            or raw.get("cover_medium")
            or raw.get("cover")
            or ""
        ),
        "record_type": record_type,
        "nb_tracks": int(raw.get("nb_tracks") or len(tracklist)),
        "tracklist": tracklist,
    }


async def search_artists(query: str, limit: int = 15) -> list[dict]:
    """Search public Deezer artist metadata, following result pagination."""
    query = str(query or "").strip()
    limit = max(1, min(int(limit), MAX_SEARCH_ARTISTS))
    if not query:
        return []
    results: list[dict] = []
    seen_ids: set[int] = set()
    index = 0
    while len(results) < limit:
        page_size = min(PAGE_SIZE, limit - len(results))
        payload = await _get_json(
            f"{API_URL}/search/artist", {"q": query, "limit": page_size, "index": index}
        )
        rows = payload.get("data") or []
        if not rows:
            break
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            artist = _normalize_artist(raw)
            if artist is None or artist["deezer_id"] in seen_ids:
                continue
            seen_ids.add(artist["deezer_id"])
            results.append(artist)
            if len(results) == limit:
                break
        next_url = payload.get("next")
        if not next_url or len(rows) < page_size:
            break
        parsed = urlparse(str(next_url))
        if parsed.scheme != "https" or parsed.hostname != "api.deezer.com":
            break
        index += len(rows)
    return results


async def get_artist(artist_id: int) -> dict | None:
    artist_id = _numeric_id(artist_id)
    if artist_id is None:
        return None
    payload = await _get_json(f"{API_URL}/artist/{artist_id}")
    return _normalize_artist(payload)


async def resolve_artist(value) -> dict | None:
    """Resolve either a numeric Deezer artist ID or a Deezer artist URL."""
    artist_id = parse_artist_url(value)
    if artist_id is None:
        return None
    return await get_artist(artist_id)


async def get_artist_albums(
    artist_id: int,
    include_albums: bool = True,
    include_eps: bool = True,
    include_singles: bool = True,
    max_pages: int = MAX_ALBUM_PAGES,
) -> list[dict]:
    """Fetch and normalize an artist's catalogue across Deezer pagination."""
    artist_id = _numeric_id(artist_id)
    if artist_id is None:
        return []
    allowed_types = {
        "album" if include_albums else None,
        "ep" if include_eps else None,
        "single" if include_singles else None,
    }
    allowed_types.discard(None)
    releases: list[dict] = []
    seen_ids: set[int] = set()
    index = 0
    pages = 0
    while pages < max(1, int(max_pages)):
        payload = await _get_json(
            f"{API_URL}/artist/{artist_id}/albums",
            {"limit": PAGE_SIZE, "index": index},
        )
        rows = payload.get("data") or []
        if not rows:
            break
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            record_type = str(raw.get("record_type") or "other").lower()
            release_type = _release_type(record_type)
            if release_type == "Other" or record_type not in allowed_types:
                continue
            album = _normalize_album(raw)
            if album is None or album["deezer_album_id"] in seen_ids:
                continue
            seen_ids.add(album["deezer_album_id"])
            releases.append(album)
        next_url = payload.get("next")
        if not next_url or len(rows) < PAGE_SIZE:
            break
        parsed = urlparse(str(next_url))
        expected_path = f"/artist/{artist_id}/albums"
        if parsed.scheme != "https" or parsed.hostname != "api.deezer.com" or parsed.path != expected_path:
            break
        index += len(rows)
        pages += 1
    return releases


async def get_album(album_id: int) -> dict | None:
    album_id = _numeric_id(album_id)
    if album_id is None:
        return None
    payload = await _get_json(f"{API_URL}/album/{album_id}")
    return _normalize_album(payload)


async def get_album_tracks(album_id: int) -> list[dict]:
    """Fetch a complete album tracklist, following Deezer pagination."""
    album_id = _numeric_id(album_id)
    if album_id is None:
        return []
    tracks: list[dict] = []
    seen_ids: set[int] = set()
    index = 0
    while True:
        payload = await _get_json(
            f"{API_URL}/album/{album_id}/tracks", {"limit": PAGE_SIZE, "index": index}
        )
        rows = payload.get("data") or []
        if not rows:
            break
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            track = _normalize_track(raw)
            if track is None or track["deezer_track_id"] in seen_ids:
                continue
            seen_ids.add(track["deezer_track_id"])
            tracks.append(track)
        next_url = payload.get("next")
        if not next_url or len(rows) < PAGE_SIZE:
            break
        parsed = urlparse(str(next_url))
        expected_path = f"/album/{album_id}/tracks"
        if parsed.scheme != "https" or parsed.hostname != "api.deezer.com" or parsed.path != expected_path:
            break
        index += len(rows)
    tracks.sort(key=lambda track: (track["disc_number"], track["position"], track["deezer_track_id"]))
    return tracks
