"""TTL cache for upstream API responses, persisted in SQLite.

The feed's on-demand expansions — a release's tracklist, its streaming links,
an artist's MusicBrainz links — are pure reads of slowly-changing upstream
data. Fetching each once and remembering the result (across restarts, not just
for the browser session) removes repeat API round-trips, and with them the
1-second MusicBrainz pacing that makes those expansions feel slow.

Entries live in the ``api_cache`` table under ``kind:id`` keys with an ISO
timestamp. ``cached()`` serves a fresh-enough entry or calls the fetch and
stores the result. Empty/falsy results are never stored: several fetchers
swallow upstream errors and return ``[]``, and remembering that as "nothing"
would hide real data until the entry expired.
"""
from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timezone
from typing import Awaitable, Callable

import db

# Tracklists are effectively immutable once an entry is complete, but
# MusicBrainz seeds pre-release and freshly-released albums with only the
# tracks announced so far and fills the rest in over the following days, so
# those entries must not be trusted for a month. Fresh-enough releases
# re-check daily; everything else keeps the long TTL. Streaming links and an
# artist's external links change occasionally, so they get shorter TTLs.
TTL_TRACKS = 30 * 24 * 3600     # 30 days
TTL_TRACKS_FRESH = 24 * 3600    # 1 day (recently/future released albums)
TTL_FRESH_DAYS = 30             # releases dated within ±this many days
TTL_STREAMING = 24 * 3600       # 1 day
TTL_MB_LINKS = 7 * 24 * 3600    # 7 days
# Artist identity metadata (MB type/area/url-rels, Wikidata/Wikipedia
# descriptions) changes rarely; cache it so note backfills stay cheap.
TTL_ARTIST_FACTS = 30 * 24 * 3600  # 30 days
# An artist's catalogue is normally only re-walked when a cheap upstream
# count probe says it changed (see app._get_artist_catalog). The TTL is the
# backstop for edits that don't change the count (dates, titles, credits):
# a week for settled back catalogues, a day while releases are still fresh.
TTL_CATALOG = 7 * 24 * 3600     # 7 days
TTL_CATALOG_FRESH = 24 * 3600   # 1 day
# MusicBrainz duplicate checks happen right before a human submits a release;
# a short TTL keeps a repeated preview quick without hiding a very recent edit.
TTL_DUPLICATE_CHECK = 5 * 60     # 5 minutes
# Whether a submitted release already has cover art (Cover Art Archive HEAD);
# short enough that a just-added upload hides its button on the next load.
TTL_COVER_ART = 5 * 60          # 5 minutes


def _is_fresh_date(date_str: str) -> bool:
    """True when a release date is future/nearby, or missing/unparsable.

    That is the window where MusicBrainz entries are still being filled in,
    so cached data for them should be re-checked soon.
    """
    text = (date_str or "").strip()
    try:
        released = date.fromisoformat(text)
    except ValueError:
        # A missing/partial date is more likely a data gap than a decades-old
        # release, and one extra daily re-check costs little.
        return True
    today = datetime.now(timezone.utc).date()
    delta = (released - today).days
    return -TTL_FRESH_DAYS <= delta <= TTL_FRESH_DAYS


def tracks_ttl(release_date: str) -> float:
    """Tracklist TTL for one release, based on its release date."""
    return TTL_TRACKS_FRESH if _is_fresh_date(release_date) else TTL_TRACKS


def catalog_ttl(releases: list[dict]) -> float:
    """Catalogue TTL for one artist, based on its release dates."""
    for rel in releases or []:
        if _is_fresh_date(rel.get("date", "")):
            return TTL_CATALOG_FRESH
    return TTL_CATALOG


# Concurrent requests for the same key (e.g. a startup backfill racing a UI
# expand) share one fetch instead of both hitting the API.
_locks: dict[str, asyncio.Lock] = {}


def _age_seconds(fetched_at: str) -> float | None:
    """Seconds since an entry was stored, or None when unparsable."""
    try:
        dt = datetime.fromisoformat(fetched_at)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - dt).total_seconds()


def read(key: str) -> tuple[object, float] | None:
    """Return ``(value, age_seconds)`` for a stored entry, ignoring its TTL.

    Unlike :func:`cached` this never fetches. Callers that validate an entry
    another way (e.g. a cheap upstream count probe) decide for themselves
    whether it is still good.
    """
    entry = db.cache_get(key)
    if entry is None:
        return None
    value, fetched_at = entry
    age = _age_seconds(fetched_at)
    if age is None:
        return None
    try:
        return json.loads(value), age
    except (json.JSONDecodeError, TypeError):
        return None


def _read(key: str, ttl: float) -> object | None:
    got = read(key)
    if got is None:
        return None
    value, age = got
    if age >= ttl:
        return None
    return value


def store(key: str, payload) -> None:
    """Populate the cache directly (used by the scan/backfill warm-up path)."""
    if not payload:
        return
    try:
        db.cache_put(key, json.dumps(payload))
    except Exception:
        pass


async def cached(
    key: str,
    ttl: float,
    fetch: Callable[[], Awaitable],
    validate: Callable[[object], bool] | None = None,
):
    """Return a cached value, or await ``fetch()`` and cache its result.

    ``fetch`` exceptions propagate (and are not cached), so callers keep their
    existing upstream-error handling. ``validate`` can reject an incomplete
    cached value (e.g. a tracklist full of ID-only "Untitled" stubs) so it is
    refetched; an invalid fetched value is returned but not stored.
    """
    def _valid(value) -> bool:
        return value is not None and (validate is None or bool(validate(value)))

    hit = _read(key, ttl)
    if _valid(hit):
        return hit

    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:
        # Another waiter may have filled the cache while we blocked.
        hit = _read(key, ttl)
        if _valid(hit):
            return hit
        payload = await fetch()
        if _valid(payload):
            store(key, payload)
        return payload
