from __future__ import annotations

import asyncio
import logging
import random
import re
import time

import httpx

BASE_URL = "https://musicbrainz.org/ws/2"
USER_AGENT = "MusicReleaseTracker/0.1.0 (https://github.com/placeholder)"

logger = logging.getLogger("music-release-tracker.musicbrainz")

_last_request_time: float = 0.0
_lock = asyncio.Lock()
_client: httpx.AsyncClient = None

COOLDOWN_503 = 5.0       # base wait for first 503/429 retry; doubles each retry
COOLDOWN_503_MAX = 60.0  # cap for a single 503/429 backoff (before Retry-After)
MAX_503_RETRIES = 4       # max retries on 503/429 before giving up

MAX_NET_RETRIES = 3       # max retries for timeouts / connection errors
NET_BACKOFF_BASE = 2.0    # base backoff for network errors; doubles each retry (2s, 4s, 8s)

# MB's gateway answers 503 in two very different situations, and its headers
# say which one:
#   X-RateLimit-Zone/Who: global
#       The *whole service* is over its shared capacity. Transient, not our
#       fault, and MB sends Retry-After: 1. A short retry is all that helps;
#       backing off for minutes or widening our own pacing just makes the scan
#       slow for no reason.
#   anything else (ip, user, ua, ...)
#       We are sending too fast. Apply the shared cooldown (below).
GLOBAL_BUSY_MAX_RETRIES = 12  # ~12-15s of patience for a busy spell (bursts run 2-4s)
GLOBAL_BUSY_DELAY = 1.0       # fallback when Retry-After is absent
GLOBAL_BUSY_DELAY_MAX = 10.0

# Upstream throttling statuses worth retrying (MB uses 503; 429 is the
# standard rate-limit code and is handled identically as a safety net).
#
# MusicBrainz measures an *average* of 1 request/second per source IP and,
# once that average is exceeded, declines *every* request (503) until the
# rate drops again. Pacing at exactly 1.000s therefore leaves no headroom:
# ordinary timing jitter is enough to trip the limit. And once it trips, a
# per-request retry only pauses the one request that saw the 503 while the
# rest of the process keeps the average high, so the throttle re-arms
# forever. Instead we start slightly slower with jitter, widen the interval
# when MB pushes back (AIMD), and publish one process-wide cooldown gate
# that every caller honors, so a single 503 quiets the whole app.
PACE_BASE = 1.15          # seconds between request starts (MB allows 1.0 avg)
PACE_JITTER = 0.12        # extra 0..PACE_JITTER, so starts never form a fixed grid
PACE_MAX = 8.0            # upper bound for the adaptive interval
PACE_RECOVER = 0.95       # per-success decay back toward PACE_BASE
PACE_IDLE_RESET = 60.0    # an idle spell this long means the IP average is low again

# Pacing state, shared by every request this process makes.
_pace_interval: float = PACE_BASE
_blocked_until: float = 0.0   # monotonic cooldown deadline


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
    return _client


def _retry_after_seconds(headers) -> float | None:
    """Parse the Retry-After header if present.

    Supports both forms from RFC 7231: delay-seconds ("5") and HTTP-date
    ("Wed, 21 Oct 2015 07:28:00 GMT"). Returns None when missing/unparsable.
    """
    raw = headers.get("Retry-After") if headers else None
    if not raw:
        return None
    raw = raw.strip()
    try:
        return max(0.0, float(raw))
    except (ValueError, TypeError):
        pass
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(raw)
        if dt is None:
            return None
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (dt - now).total_seconds())
    except Exception:
        return None


def _note_success() -> None:
    """Ease the pacing interval back toward PACE_BASE after a good response."""
    global _pace_interval
    if _pace_interval > PACE_BASE:
        _pace_interval = max(PACE_BASE, _pace_interval * PACE_RECOVER)


def _is_global_busy(response) -> bool:
    """True when a 503 means MB is globally busy, not that we are too fast."""
    headers = response.headers
    zone = (headers.get("X-RateLimit-Zone")
            or headers.get("X-RateLimit-Who") or "").strip().lower()
    return zone == "global"


def _note_busy(cooldown: float) -> None:
    """Hold every caller for a short spell while MB's global pool recovers.

    Unlike ``_note_throttled`` this does not widen the pacing interval: the
    global limiter is shared by every MusicBrainz client on the internet, so
    our request rate has nothing to do with it.
    """
    global _blocked_until
    deadline = time.monotonic() + cooldown
    if deadline > _blocked_until:
        _blocked_until = deadline


def _note_throttled(cooldown: float) -> None:
    """Widen the pacing interval and pause every caller for ``cooldown``.

    The cooldown is a shared deadline rather than a per-request sleep: MB's
    limit is per IP, so if one request is being throttled, every request this
    process makes is over budget too. Waiting here (in ``_pace_request``)
    means the whole app backs off and the average can actually fall.
    """
    global _pace_interval, _blocked_until
    _pace_interval = min(PACE_MAX, _pace_interval * 1.5)
    deadline = time.monotonic() + cooldown
    if deadline > _blocked_until:
        _blocked_until = deadline


async def _pace_request() -> None:
    """Wait until this request may start.

    Enforces the spacing between request starts (PACE_BASE plus jitter) and
    any shared cooldown published by a 503/429 response. Only the timestamps
    are serialized; network I/O happens outside the lock so concurrent
    requests overlap in flight instead of queueing behind each other.
    """
    global _last_request_time, _pace_interval
    while True:
        async with _lock:
            now = time.monotonic()
            # After a long quiet spell the IP's measured average is certainly
            # low, so drop any throttling backoff earned during the last burst.
            if now - _last_request_time > PACE_IDLE_RESET:
                _pace_interval = PACE_BASE
            interval = _pace_interval + random.uniform(0.0, PACE_JITTER)
            earliest = max(_last_request_time + interval, _blocked_until)
            if now >= earliest:
                _last_request_time = now
                return
            delay = earliest - now
        await asyncio.sleep(delay)


async def _rate_limited_get(url: str, params: dict) -> dict:
    """Make a GET request with rate limiting (starts spaced >=PACE_BASE apart).

    Retries automatically on:
      - 503 where MB reports the *global* pool is busy: a short retry after
        Retry-After, with no change to our own pacing (not our rate)
      - 503/429 rate limiting aimed at us (exponential cooldown, honors
        Retry-After; pauses every in-flight/queued request, not just this one)
      - timeouts (e.g. ReadTimeout) and connection errors (exponential backoff)

    Raises httpx.HTTPStatusError / httpx.RequestError once all retries are
    exhausted. Every retry/skip decision is logged so it shows up in the UI log.
    Callers serving on-demand HTTP endpoints should catch these and return a
    graceful 502/503/504 JSON payload instead of letting the exception bubble
    up as an unhandled ASGI error.
    """
    last_err: Exception | None = None
    throttle_retries = 0
    busy_retries = 0
    net_retries = 0

    # Total attempts bounded so a mix of 503s + timeouts still terminates.
    max_attempts = (GLOBAL_BUSY_MAX_RETRIES + MAX_503_RETRIES
                    + MAX_NET_RETRIES + 1)
    for _ in range(max_attempts):
        await _pace_request()

        client = _get_client()
        try:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            _note_success()
            return resp.json()

        except httpx.HTTPStatusError as e:
            last_err = e
            status = e.response.status_code
            if status == 503 and _is_global_busy(e.response):
                # Shared MB capacity is exhausted: not our rate. Retry after
                # the short delay MB asks for, without touching our pacing.
                if busy_retries >= GLOBAL_BUSY_MAX_RETRIES:
                    logger.error(
                        f"MusicBrainz busy (global 503) on {url} after "
                        f"{busy_retries + 1} attempts, giving up",
                        extra={"detail": str(e)},
                    )
                    raise
                retry_after = _retry_after_seconds(e.response.headers)
                delay = min(max(retry_after, 0.5), GLOBAL_BUSY_DELAY_MAX) \
                    if retry_after else GLOBAL_BUSY_DELAY
                delay += random.uniform(0.0, 0.25)
                _note_busy(delay)
                logger.warning(
                    f"MusicBrainz is busy (global), retrying "
                    f"{busy_retries + 1}/{GLOBAL_BUSY_MAX_RETRIES} in {delay:.1f}s",
                    extra={"detail": url},
                )
                busy_retries += 1
                continue
            if status in (503, 429):
                if throttle_retries >= MAX_503_RETRIES:
                    logger.error(
                        f"MusicBrainz rate limit ({status}) on {url} after "
                        f"{throttle_retries + 1} attempts, giving up",
                        extra={"detail": str(e)},
                    )
                    raise
                cooldown = min(COOLDOWN_503 * (2 ** throttle_retries), COOLDOWN_503_MAX)
                retry_after = _retry_after_seconds(e.response.headers)
                if retry_after:
                    cooldown = max(cooldown, min(retry_after, 120.0))
                # Pause the whole process (not just this request) so the IP's
                # average actually drops; _pace_request honors the deadline.
                _note_throttled(cooldown)
                logger.warning(
                    f"MusicBrainz rate limit ({status}), pausing requests "
                    f"{cooldown:.0f}s, then retrying "
                    f"{throttle_retries + 1}/{MAX_503_RETRIES}",
                    extra={"detail": url},
                )
                throttle_retries += 1
                continue
            logger.error(
                f"HTTP error {status} on {url}, giving up",
                extra={"detail": str(e)},
            )
            raise

        except httpx.TimeoutException as e:
            last_err = e
            if net_retries >= MAX_NET_RETRIES:
                logger.error(
                    f"Read timeout on {url} after {net_retries + 1} attempts, giving up",
                    extra={"detail": str(e)},
                )
                raise
            delay = NET_BACKOFF_BASE * (2 ** net_retries)
            logger.warning(
                f"Read timeout, retrying {net_retries + 1}/{MAX_NET_RETRIES} in {delay:.0f}s",
                extra={"detail": url},
            )
            net_retries += 1
            await asyncio.sleep(delay)
            continue

        except httpx.RequestError as e:
            last_err = e
            if net_retries >= MAX_NET_RETRIES:
                logger.error(
                    f"Network error on {url} after {net_retries + 1} attempts, giving up",
                    extra={"detail": str(e)},
                )
                raise
            delay = NET_BACKOFF_BASE * (2 ** net_retries)
            logger.warning(
                f"Network error ({type(e).__name__}), retrying "
                f"{net_retries + 1}/{MAX_NET_RETRIES} in {delay:.0f}s",
                extra={"detail": str(e)},
            )
            net_retries += 1
            await asyncio.sleep(delay)
            continue

        except Exception as e:
            last_err = e
            logger.error(
                f"Unexpected error on {url}",
                extra={"detail": f"{type(e).__name__}: {e}"},
            )
            raise

    assert last_err is not None
    raise last_err


def _extract_credits(artist_credit, main_mbid: str = "") -> list[dict]:
    """Extract credited artists other than the tracked artist from a
    MusicBrainz artist-credit list.

    Each entry looks like {"name": "Stack$", "joinphrase": ", ",
    "artist": {"id": ..., "name": "Stacks"}}. The credited display name
    ("name") may differ from the canonical artist name.

    Returns an ordered, deduplicated [{"name": str, "mbid": str}, ...]
    excluding the tracked artist (matched by MBID).
    """
    if not artist_credit or not isinstance(artist_credit, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for entry in artist_credit:
        if not isinstance(entry, dict):
            continue
        artist = entry.get("artist") or {}
        name = entry.get("name") or artist.get("name", "")
        mbid = artist.get("id", "")
        if not name:
            continue
        # The tracked artist themselves is not a "credit" on their own release
        if main_mbid and mbid == main_mbid:
            continue
        key = mbid or f"name:{name.lower()}"
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": name, "mbid": mbid})
    return out


async def search_artist(query: str) -> list[dict]:
    """Search MusicBrainz for artists matching the query."""
    data = await _rate_limited_get(
        f"{BASE_URL}/artist/",
        params={"query": query, "fmt": "json"},
    )

    results = []
    for artist in data.get("artists", []):
        results.append({
            "mbid": artist["id"],
            "name": artist.get("name", ""),
            "disambiguation": artist.get("disambiguation", ""),
            "type": artist.get("type", ""),
            "country": artist.get("country", ""),
            "score": artist.get("score", 0),
        })
    return results


async def get_artists_by_url(resource_url: str) -> list[dict]:
    """Return the MusicBrainz artist(s) linked to an external URL.

    Uses the /url endpoint with artist relationships, so the match is based on
    MB's curated URL data rather than a fuzzy name search. A pasted streaming
    link (Spotify, Apple Music, ...) therefore identifies the right artist even
    when several artists share a name. Returns [] when the URL is not linked to
    any artist (the endpoint answers 404 in that case).
    """
    try:
        data = await _rate_limited_get(
            f"{BASE_URL}/url",
            params={
                "resource": resource_url,
                "inc": "artist-rels",
                "fmt": "json",
            },
        )
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            return []
        raise

    seen: set[str] = set()
    results: list[dict] = []
    for rel in data.get("relations") or []:
        if rel.get("target-type") != "artist":
            continue
        artist = rel.get("artist") or {}
        mbid = artist.get("id")
        if not mbid or mbid in seen:
            continue
        seen.add(mbid)
        results.append({
            "mbid": mbid,
            "name": artist.get("name", ""),
            "disambiguation": artist.get("disambiguation", ""),
            "type": artist.get("type", ""),
            "country": artist.get("country", ""),
            "score": 100,
        })
    return results


def _format_artist_credit(artist_credit) -> str:
    """Render a MusicBrainz artist-credit list as its display string."""
    if not isinstance(artist_credit, list):
        return ""
    parts: list[str] = []
    for entry in artist_credit:
        if not isinstance(entry, dict):
            continue
        artist = entry.get("artist") or {}
        name = entry.get("name") or artist.get("name") or ""
        if not name:
            continue
        join_phrase = entry.get("joinphrase") or ""
        parts.append(f"{name}{join_phrase}")
    return "".join(parts).strip()


def _release_candidate(rel: dict) -> dict:
    """Normalize a MusicBrainz release object for duplicate checks."""
    rg = rel.get("release-group") or {}
    return {
        "mbid": rel.get("id", ""),
        "title": rel.get("title", ""),
        "date": rel.get("date", "") or rg.get("first-release-date", ""),
        "status": rel.get("status", ""),
        "type": rg.get("primary-type", "") or rg.get("type", ""),
        "release_group_mbid": rg.get("id", ""),
        "release_group_title": rg.get("title", ""),
        "artist": _format_artist_credit(
            rel.get("artist-credit") or rg.get("artist-credit")
        ),
    }


async def get_releases_by_url(resource_url: str) -> list[dict]:
    """Return MusicBrainz releases linked to an external resource URL.

    Used to detect an exact source-link match before offering to create a
    release. MusicBrainz answers 404 when the URL is not linked to anything;
    that is treated as no match so callers can continue their own searches.
    """
    try:
        data = await _rate_limited_get(
            f"{BASE_URL}/url",
            params={
                "resource": resource_url,
                "inc": "release-rels",
                "fmt": "json",
            },
        )
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            return []
        raise

    seen: set[str] = set()
    results: list[dict] = []
    for relation in data.get("relations") or []:
        if relation.get("target-type") != "release":
            continue
        release = relation.get("release") or {}
        candidate = _release_candidate(release)
        mbid = candidate.get("mbid")
        if not mbid or mbid in seen:
            continue
        seen.add(mbid)
        results.append(candidate)
    return results


async def search_release_groups(query: str, limit: int = 10) -> list[dict]:
    """Search MusicBrainz release groups for a Lucene query."""
    data = await _rate_limited_get(
        f"{BASE_URL}/release-group",
        params={"query": query, "fmt": "json", "limit": int(limit)},
    )
    results: list[dict] = []
    for rg in data.get("release-groups") or []:
        if not isinstance(rg, dict):
            continue
        mbid = rg.get("id", "")
        if not mbid:
            continue
        results.append({
            "mbid": mbid,
            "title": rg.get("title", ""),
            "date": rg.get("first-release-date", ""),
            "type": rg.get("primary-type", ""),
            "artist": _format_artist_credit(rg.get("artist-credit")),
        })
    return results


async def search_releases(query: str, limit: int = 10) -> list[dict]:
    """Search MusicBrainz releases for a Lucene query."""
    data = await _rate_limited_get(
        f"{BASE_URL}/release",
        params={"query": query, "fmt": "json", "limit": int(limit)},
    )
    results: list[dict] = []
    seen: set[str] = set()
    for rel in data.get("releases") or []:
        if not isinstance(rel, dict):
            continue
        candidate = _release_candidate(rel)
        mbid = candidate.get("mbid")
        if not mbid or mbid in seen:
            continue
        seen.add(mbid)
        results.append(candidate)
    return results


async def get_release_tracks(rg_id: str, main_mbid: str = "") -> list[dict]:
    """Fetch tracks for a release group from MusicBrainz.

    A single browse call with inc=recordings+artist-credits returns a release
    from the group *with its tracklist and per-track artist-credit*, so this
    costs one MusicBrainz request instead of the previous two (find a release,
    then fetch it). Half the traffic on every expand and tracklist backfill.

    main_mbid: MBID of the tracked artist; their own credit is filtered out
    of each track's credits so only featured/guest artists are listed.
    """
    # limit=1: only the first release in the group is used. The pacer spaces
    # request starts, so no extra sleep is needed here.
    data = await _rate_limited_get(
        f"{BASE_URL}/release",
        params={
            "release-group": rg_id,
            "inc": "recordings+artist-credits",
            "fmt": "json",
            "limit": 1,
        },
    )

    releases = data.get("releases") or []
    if not releases:
        return []

    rel = releases[0]

    seen_track_numbers = set()
    all_tracks = []

    media = rel.get("media") or []
    for medium in media:
        tracks = medium.get("tracks") or []
        for track in tracks:
            num = str(track.get("position", ""))
            title = track.get("title", "")
            if not title:
                continue

            key = (num, title)
            if key in seen_track_numbers:
                continue
            seen_track_numbers.add(key)

            all_tracks.append({
                "number": num,
                "title": title,
                "length": track.get("length", 0),
                "credits": _extract_credits(
                    (track.get("recording") or {}).get("artist-credit")
                    or track.get("artist-credit"),
                    main_mbid,
                ),
            })

    return all_tracks


async def get_release_mbid_for_release_group(rg_id: str) -> str:
    """Resolve one release MBID inside a release group.

    Cover Art Archive uploads attach to a release rather than a release group,
    while feed rows for MusicBrainz releases store the release-group MBID.
    Prefer the first official release returned by browse, falling back to any
    release. Returns "" when the group has no releases or the lookup fails.
    """
    rg_id = str(rg_id or "").strip()
    if not rg_id:
        return ""
    data = await _rate_limited_get(
        f"{BASE_URL}/release",
        params={
            "release-group": rg_id,
            "fmt": "json",
            "limit": 25,
        },
    )
    releases = data.get("releases") or []
    if not releases:
        return ""
    for release in releases:
        if (release.get("status") or "").strip().lower() == "official":
            mbid = str(release.get("id") or "").strip()
            if mbid:
                return mbid
    for release in releases:
        mbid = str(release.get("id") or "").strip()
        if mbid:
            return mbid
    return ""


# ---------------------------------------------------------------------------
# Streaming / external URL relationships
# ---------------------------------------------------------------------------

# Keyword-based mapping of MusicBrainz URL-relationship types to friendly
# streaming-service names. Matching on substrings keeps this robust across
# MB's varied naming ("Spotify Track", "Spotify Artist", etc.).
# Order matters: more specific keywords first so a compound name resolves
# to the intended service.
STREAMING_SERVICE_KEYWORDS = [
    ("apple music", "Apple Music",  "apple_music"),
    ("spotify",     "Spotify",      "spotify"),
    ("amazon",      "Amazon Music", "amazon_music"),
    ("deezer",      "Deezer",       "deezer"),
    ("tidal",       "Tidal",        "tidal"),
    ("soundcloud",  "SoundCloud",   "soundcloud"),
    ("qobuz",       "Qobuz",        "qobuz"),
    ("bandcamp",    "Bandcamp",     "bandcamp"),
    ("youtube",     "YouTube",      "youtube"),
]

# Generic relationship types that indicate streaming but don't name the
# specific service. When we see one of these we must look at the URL domain
# to determine which service it belongs to.
GENERIC_STREAMING_TYPES = {"streaming", "free streaming", "streaming (free)"}

# URL domain -> service mapping, used when the relationship type is generic.
# Each entry: (domain_substring, display_name, css_key)
STREAMING_URL_PATTERNS = [
    ("open.spotify.com",   "Spotify",      "spotify"),
    ("spotify.com",        "Spotify",      "spotify"),
    ("spotify.link",       "Spotify",      "spotify"),
    ("music.apple.com",    "Apple Music",  "apple_music"),
    ("itunes.apple.com",   "Apple Music",  "apple_music"),
    ("music.amazon.com",   "Amazon Music", "amazon_music"),
    ("amazon.com",         "Amazon Music", "amazon_music"),
    ("deezer.com",         "Deezer",       "deezer"),
    ("tidal.com",          "Tidal",        "tidal"),
    ("soundcloud.com",     "SoundCloud",   "soundcloud"),
    ("qobuz.com",          "Qobuz",        "qobuz"),
    ("bandcamp.com",       "Bandcamp",     "bandcamp"),
    ("youtube.com",        "YouTube",      "youtube"),
    ("youtu.be",           "YouTube",      "youtube"),
]


def _classify_streaming_service(type_str: str, url: str = "") -> dict | None:
    """Return {"service": label, "key": css_key} if the URL-relation is a
    known streaming service, else None.

    First tries to match on the relationship type string (e.g. "Spotify Track").
    If the type is generic (e.g. "streaming", "free streaming"), falls back to
    matching on the URL domain (e.g. "open.spotify.com" -> Spotify).
    """
    t = (type_str or "").lower()

    # Direct keyword match on the relationship type
    for kw, label, key in STREAMING_SERVICE_KEYWORDS:
        if kw in t:
            return {"service": label, "key": key}

    # Generic streaming type -> classify by URL domain
    if t in GENERIC_STREAMING_TYPES and url:
        u = url.lower()
        for domain, label, key in STREAMING_URL_PATTERNS:
            if domain in u:
                return {"service": label, "key": key}

    return None


async def get_release_streaming_urls(rg_id: str) -> list[dict]:
    """Fetch external streaming URLs for a release group.

    A release group can contain MANY concrete releases (e.g. Midnights has 86),
    and MusicBrainz's /release endpoint only returns the first 25 by default.
    Streaming links are often attached to releases beyond that window, so we
    paginate with limit=100 and walk every release, collecting each one's URL
    relationships (inc=url-rels). Only known streaming-service relationships
    are kept, deduplicated by service key (one link per service).

    To prefer the "standard" edition (e.g. "Midnights" over "Midnights (Til Dawn edition)"),
    we first identify the most common release title across all releases in the group,
    then collect streaming URLs in two passes:
    1. Standard edition releases first (preferred links)
    2. Remaining releases as fallback for any missing services

    Returns [{"service": "Spotify", "key": "spotify", "url": "..."}, ...].
    """
    limit = 100
    offset = 0
    # A release group almost never needs more than one page (100 releases), and
    # each page costs a >=1s paced request. Cap the walk at three pages so a
    # pathological group can't turn an expand into a many-second stall; the
    # standard-edition-first pass below finds the usual links in page one.
    max_pages = 3

    # Collect ALL releases with their streaming URLs
    all_releases: list[dict] = []
    for _ in range(max_pages):
        data = await _rate_limited_get(
            f"{BASE_URL}/release",
            params={
                "release-group": rg_id,
                "inc": "url-rels",
                "fmt": "json",
                "limit": limit,
                "offset": offset,
            },
        )

        releases = data.get("releases") or []
        if not releases:
            break

        all_releases.extend(releases)

        total = data.get("release-count", 0)
        offset += limit
        if offset >= total:
            break

    if not all_releases:
        return []

    # Identify the standard edition: most common release title
    title_counts: dict[str, int] = {}
    for release in all_releases:
        title = release.get("title", "")
        title_counts[title] = title_counts.get(title, 0) + 1

    # The standard edition title is the one that appears most frequently
    standard_title = max(title_counts, key=title_counts.get)

    # Separate releases into standard edition and others
    standard_releases = [r for r in all_releases if r.get("title") == standard_title]
    other_releases = [r for r in all_releases if r.get("title") != standard_title]

    # Collect streaming URLs, deduplicating by service key
    seen_keys: set[str] = set()
    out: list[dict] = []

    def process_releases(releases: list[dict]):
        for release in releases:
            for url_rel in release.get("relations") or []:
                if url_rel.get("target-type") != "url":
                    continue

                url_obj = url_rel.get("url") or {}
                value = url_obj.get("resource", "")
                if not value:
                    continue

                mapping = _classify_streaming_service(url_rel.get("type", ""), value)
                if not mapping:
                    continue

                key = mapping["key"]
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                out.append({**mapping, "url": value})

    # Pass 1: standard edition (preferred)
    process_releases(standard_releases)

    # Pass 2: other releases (fallback for missing services)
    process_releases(other_releases)

    return out


# Match the numeric artist ID at the tail of Apple Music / iTunes artist URLs.
# Handles localized forms (/us/, /gb/), geo links, and query strings:
#   music.apple.com/us/artist/name/12345, music.apple.com/artist/12345,
#   itunes.apple.com/us/artist/.../12345?uo=4
_APPLE_ARTIST_ID_RE = re.compile(r"/artist/(?:.*/)?(\d+)(?:[/?#]|$)")

# First path segment of a SoundCloud profile URL.
_SC_PERMALINK_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_SC_RESERVED_FIRST_SEGMENTS = {
    "you", "discover", "stream", "search", "people", "stations",
    "charts", "genres", "albums", "tracks", "playlists",
}


def _extract_apple_artist_id(url: str) -> int | None:
    """Extract the numeric artist ID from an Apple Music / iTunes artist URL."""
    if not url:
        return None
    m = _APPLE_ARTIST_ID_RE.search(url)
    if not m:
        return None
    try:
        return int(m.group(1))
    except (ValueError, TypeError):
        return None


def _extract_soundcloud_permalink(url: str) -> str | None:
    """Extract the profile permalink from a SoundCloud profile URL."""
    if not url or "soundcloud.com" not in url.lower():
        return None
    try:
        from urllib.parse import urlparse
        path_segs = [s for s in urlparse(url).path.split("/") if s]
    except Exception:
        return None
    if not path_segs:
        return None
    first = path_segs[0]
    if first.lower() in _SC_RESERVED_FIRST_SEGMENTS:
        return None
    if not _SC_PERMALINK_RE.match(first):
        return None
    return first.lower()


# Bandcamp artist profiles live at <artist>.bandcamp.com. These subdomains
# belong to Bandcamp itself and are never artist profiles.
_BC_RESERVED_SUBDOMAINS = {
    "www", "bandcamp", "daily", "api", "m", "store", "help", "get", "about",
    "community", "discover", "search", "login", "signup", "artists", "labels",
    "music", "merch", "fan", "fans", "collection", "wishlist", "settings",
    "terms", "privacy", "jobs", "press", "developers", "status", "blog",
    "video", "live", "radio", "shows", "tools", "embed", "embedded",
}


def _extract_bandcamp_url(url: str) -> str | None:
    """Extract the artist subdomain from a Bandcamp URL.

    Returns the host (``artist.bandcamp.com``) or None. Custom domains are not
    resolvable without Bandcamp's bot-challenged search, so only the hosted
    subdomain form is accepted.
    """
    if not url or "bandcamp.com" not in url.lower():
        return None
    try:
        from urllib.parse import urlparse
        host = (urlparse(url).netloc or "").lower()
    except Exception:
        return None
    if host.startswith("www."):
        host = host[4:]
    suffix = ".bandcamp.com"
    if not host.endswith(suffix):
        return None
    sub = host[: -len(suffix)]
    if not sub or sub in _BC_RESERVED_SUBDOMAINS:
        return None
    return host


def _extract_deezer_artist_id(url: str) -> int | None:
    """Extract the numeric artist ID from a Deezer artist URL."""
    if not url or "deezer.com" not in url.lower():
        return None
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url if "://" in url else f"https://{url}")
        host = (parsed.hostname or "").lower()
        if host not in ("deezer.com", "www.deezer.com"):
            return None
        parts = [p for p in parsed.path.split("/") if p]
    except Exception:
        return None
    for index, part in enumerate(parts[:-1]):
        if part.lower() == "artist":
            candidate = parts[index + 1]
            if candidate.isdigit():
                return int(candidate)
    return None


async def get_artist_links(mbid: str) -> dict:
    """Fetch an artist's external links from MusicBrainz in a single call.

    Queries /artist/{mbid} with inc=url-rels and parses the relations once
    for two purposes:
      1. streaming: full streaming-service link list (same shape as
         get_release_streaming_urls, for on-demand display).
      2. confirmed IDs: the Apple Music artist ID, SoundCloud permalink,
         Bandcamp artist host and Deezer artist ID/URL from the artist's
         official URL relationships. These are ground truth for search-result
         badges, tracked-row confirmation and source backfill, and take
         precedence over fuzzy name-based merging from iTunes text search / SC
         slug probing.

    Returns {"streaming": [...], "itunes_artist_id": int|None,
             "soundcloud_permalink": str|None, "bandcamp_url": str|None,
             "deezer_id": int|None, "deezer_url": str|None}.
    """
    data = await _rate_limited_get(
        f"{BASE_URL}/artist/{mbid}",
        params={"inc": "url-rels", "fmt": "json"},
    )

    relations = data.get("relations") or []

    seen_keys: set[str] = set()
    streaming: list[dict] = []
    itunes_artist_id: int | None = None
    soundcloud_permalink: str | None = None
    bandcamp_url: str | None = None
    deezer_id: int | None = None

    for rel in relations:
        if rel.get("target-type") != "url":
            continue
        url_obj = rel.get("url") or {}
        value = url_obj.get("resource", "")
        if not value:
            continue
        type_str = rel.get("type", "") or ""
        t = type_str.lower()

        # Streaming display list (reuses release-level classifier, so
        # "Apple Music Artist" / "SoundCloud" / generic "streaming" all work)
        mapping = _classify_streaming_service(type_str, value)
        if mapping and mapping["key"] not in seen_keys:
            seen_keys.add(mapping["key"])
            streaming.append({**mapping, "url": value})

        # Confirmed IDs: first valid hit wins (localized Apple duplicates
        # share the same numeric ID, so order doesn't matter)
        if itunes_artist_id is None and (
            "apple music" in t or "itunes" in t
        ):
            parsed = _extract_apple_artist_id(value)
            if parsed:
                itunes_artist_id = parsed
        if soundcloud_permalink is None and "soundcloud" in t:
            parsed_sc = _extract_soundcloud_permalink(value)
            if parsed_sc:
                soundcloud_permalink = parsed_sc
        if bandcamp_url is None:
            parsed_bc = _extract_bandcamp_url(value)
            if parsed_bc:
                bandcamp_url = parsed_bc
        if deezer_id is None:
            parsed_dz = _extract_deezer_artist_id(value)
            if parsed_dz:
                deezer_id = parsed_dz

    # Apple links are frequently typed generically ("streaming" or "purchase
    # for download"), which the relationship-type check above misses. The
    # URL-derived streaming list still identifies the service, so recover the
    # artist ID from there.
    if itunes_artist_id is None:
        for item in streaming:
            if item.get("key") == "apple_music":
                parsed = _extract_apple_artist_id(item.get("url", ""))
                if parsed:
                    itunes_artist_id = parsed
                    break

    return {
        "streaming": streaming,
        "itunes_artist_id": itunes_artist_id,
        "soundcloud_permalink": soundcloud_permalink,
        "bandcamp_url": bandcamp_url,
        "deezer_id": deezer_id,
        "deezer_url": (
            f"https://www.deezer.com/artist/{deezer_id}" if deezer_id else None
        ),
    }


async def get_artist_facts(mbid: str) -> dict:
    """Fetch structured identity facts for an artist in one request.

    Used by the note backfill: type/area/begin date plus URL relationships
    (which carry the exact Wikidata and Wikipedia links) and curated genres.
    """
    data = await _rate_limited_get(
        f"{BASE_URL}/artist/{mbid}",
        params={"inc": "url-rels+genres", "fmt": "json"},
    )
    urls: list[str] = []
    for rel in data.get("relations") or []:
        if rel.get("target-type") != "url":
            continue
        resource = (rel.get("url") or {}).get("resource", "")
        if resource:
            urls.append(resource)

    area = data.get("area") or {}
    begin_area = data.get("begin_area") or {}
    life = data.get("life-span") or {}
    genres = [
        g.get("name", "")
        for g in sorted(
            data.get("genres") or [],
            key=lambda g: g.get("count", 0),
            reverse=True,
        )
        if g.get("name")
    ]
    return {
        "disambiguation": data.get("disambiguation", "") or "",
        "type": data.get("type", "") or "",
        "country": data.get("country", "") or "",
        "area": area.get("name", "") or "",
        "begin_area": begin_area.get("name", "") or "",
        "begin": life.get("begin", "") or "",
        "end": life.get("end", "") or "",
        "ended": bool(life.get("ended")),
        "genres": genres,
        "urls": urls,
    }


async def get_artist_release_count(mbid: str) -> int:
    """Number of official releases matching :func:`get_artist_releases`' filter.

    One cheap request (``limit=1``): MusicBrainz's browse response carries a
    ``release-count`` for the whole query, so callers can tell whether a
    cached catalogue is still complete without walking every page.
    """
    data = await _rate_limited_get(
        f"{BASE_URL}/release",
        params={
            "artist": mbid,
            "type": "album|ep|single|broadcast|other",
            "status": "official",
            "fmt": "json",
            "limit": 1,
        },
    )
    try:
        return max(0, int(data.get("release-count") or 0))
    except (TypeError, ValueError):
        return 0


def _is_excluded_release_format(release: dict) -> bool:
    """True for vinyl/cassette-style editions whose dates often lag digital.

    MusicBrainz media ``format`` values look like ``12" Vinyl``, ``Cassette``
    or ``Digital Media``. These formats are ignored when choosing a release
    group's date unless every official edition uses one (then they are the
    only date available and still fall back to the earliest one).
    """
    media = release.get("media") or []
    if not isinstance(media, list):
        return False
    hints = (
        "vinyl", "cassette", "8-track", "flexi", "minidisc",
        "reel-to-reel", "shellac", "acetate", "cylinder",
    )
    for medium in media:
        fmt = str((medium or {}).get("format") or "").strip().lower()
        if fmt and any(hint in fmt for hint in hints):
            return True
    return False


def _earlier_release_date(current: str, candidate: str) -> str:
    """Return the earlier MusicBrainz date, preferring precision on ties.

    Partial dates are compared by their known components only: a year-only
    date and a full date in that year are compatible, so the full date wins
    rather than losing the exact release day.
    """
    current = (current or "").strip()
    candidate = (candidate or "").strip()
    if not candidate:
        return current
    if not current:
        return candidate

    def _parts(value: str) -> tuple[list[int], list[bool]]:
        nums: list[int] = []
        known: list[bool] = []
        for chunk in value.split("-")[:3]:
            try:
                nums.append(int(chunk))
                known.append(True)
            except ValueError:
                nums.append(0)
                known.append(False)
        while len(nums) < 3:
            nums.append(0)
            known.append(False)
        return nums, known

    cur_nums, cur_known = _parts(current)
    cand_nums, cand_known = _parts(candidate)
    for i in range(3):
        if not (cur_known[i] and cand_known[i]):
            continue
        if cand_nums[i] != cur_nums[i]:
            return candidate if cand_nums[i] < cur_nums[i] else current
    # Compatible dates (or identical): keep the more specific one.
    return candidate if sum(cand_known) > sum(cur_known) else current


def _release_track_count(release: dict) -> int | None:
    """Total tracks across a release's media (needs inc=media only)."""
    media = release.get("media")
    if not isinstance(media, list):
        return None
    total = 0
    found = False
    for medium in media:
        if not isinstance(medium, dict):
            continue
        raw = medium.get("track-count")
        if raw is None:
            tracks = medium.get("tracks")
            if isinstance(tracks, list):
                raw = len(tracks)
        try:
            count = int(raw)
        except (TypeError, ValueError):
            continue
        if count > 0:
            found = True
            total += count
    return total if found else None


async def get_artist_releases_with_count(mbid: str) -> tuple[list[dict], int]:
    """Fetch all official release groups for an artist, plus the hit count.

    Uses the /release endpoint with status=official and inc=release-groups,
    then collapses releases by release group ID. This filters out bootlegs and
    unofficial releases that the /release-group endpoint cannot distinguish.
    Also fetches the URL to the release-group page from MusicBrainz.

    A release group can have several official releases with different dates
    (e.g. an earlier digital release and a later physical edition). Keep the
    earliest official date per group, while ignoring vinyl/cassette-style
    editions whenever another official format exists; falling back to them if
    they are the only formats. Taking whichever release the browse response
    returns first could turn an already-released album into an "upcoming"
    physical pre-order.

    The request includes ``media`` only to read each release's format and
    track count (no extra API calls; browse payload grows by roughly 10%).
    Track count lets Singles with 2+ songs offer a tracklist.

    Browsing /release-group instead would need fewer pages (one release group
    usually has several official releases), but that browse endpoint rejects
    inc=releases, so it only offers ``first-release-date`` and no status
    filter. That would let bootlegs pollute the feed, so the extra pages are
    the cheaper mistake.

    artist-credits is included on the same request (no extra API calls) so
    credited/featured artists on each release can be shown in the UI.

    Fetches all primary release types (Album, EP, Single, Broadcast, Other) to match
    everything on the artist's releases page. Recordings are excluded as they are
    individual tracks rather than commercial releases.

    The returned count is MusicBrainz's ``release-count`` for the same
    filters, for later comparison against :func:`get_artist_release_count`.
    """
    groups: dict[str, dict] = {}
    offset = 0
    limit = 100
    total = 0

    while True:
        data = await _rate_limited_get(
            f"{BASE_URL}/release",
            params={
                "artist": mbid,
                "type": "album|ep|single|broadcast|other",
                "status": "official",
                "inc": "release-groups+artist-credits+media",
                "fmt": "json",
                "limit": limit,
                "offset": offset,
            },
        )
        total = data.get("release-count", total)

        for release in data.get("releases", []):
            rg = release.get("release-group", {})
            rg_id = rg.get("id", "")
            if not rg_id:
                continue

            primary_type = rg.get("primary-type", "")
            if primary_type not in ("Album", "EP", "Single", "Broadcast", "Other"):
                continue
            # Normalize Broadcast/Other into "Other" category for UI
            if primary_type not in ("Album", "EP", "Single"):
                primary_type = "Other"

            # Use the earliest official release's date instead of the
            # release-group first-release-date so bootleg/unofficial dates
            # cannot pollute the data while multi-edition groups still get
            # their true first release date.
            release_date = release.get("date", "")
            if not release_date:
                release_date = rg.get("first-release-date", "")

            excluded_format = _is_excluded_release_format(release)
            track_count = _release_track_count(release)
            existing = groups.get(rg_id)
            if existing is None:
                groups[rg_id] = {
                    "mbid": rg_id,
                    "title": rg.get("title", ""),
                    "type": primary_type,
                    "date": "",
                    "all_date": "",
                    "preferred_date": "",
                    "url": f"https://musicbrainz.org/release-group/{rg_id}",
                    "artist_mbid": mbid,  # Store artist MBID for linking
                    "credits": _extract_credits(release.get("artist-credit"), mbid),
                    "_all_track_count": None,
                    "_preferred_track_count": None,
                    "_fallback_track_count": None,
                }
                existing = groups[rg_id]
            if track_count is not None and existing["_fallback_track_count"] is None:
                existing["_fallback_track_count"] = track_count
            prev_all = existing["all_date"]
            merged_all = _earlier_release_date(prev_all, release_date)
            if merged_all != prev_all:
                existing["_all_track_count"] = track_count
            elif (track_count is not None
                  and existing["_all_track_count"] is None
                  and release_date == merged_all):
                existing["_all_track_count"] = track_count
            existing["all_date"] = merged_all
            if not excluded_format:
                prev_preferred = existing["preferred_date"]
                merged_preferred = _earlier_release_date(
                    prev_preferred, release_date
                )
                if merged_preferred != prev_preferred:
                    existing["_preferred_track_count"] = track_count
                elif (track_count is not None
                      and existing["_preferred_track_count"] is None
                      and release_date == merged_preferred):
                    existing["_preferred_track_count"] = track_count
                existing["preferred_date"] = merged_preferred

        offset += limit
        if offset >= total:
            break

    releases_out: list[dict] = []
    for entry in groups.values():
        entry["date"] = entry["preferred_date"] or entry["all_date"]
        entry["track_count"] = (
            entry["_preferred_track_count"]
            if entry["preferred_date"]
            else entry["_all_track_count"]
        ) or entry["_fallback_track_count"]
        for key in (
            "all_date", "preferred_date",
            "_all_track_count", "_preferred_track_count", "_fallback_track_count",
        ):
            entry.pop(key, None)
        releases_out.append(entry)
    return releases_out, total


async def get_artist_releases(mbid: str) -> list[dict]:
    """Fetch all official release groups for an artist."""
    releases, _ = await get_artist_releases_with_count(mbid)
    return releases


def normalize_date_for_sort(date_str: str) -> str:
    """Pad incomplete dates for consistent sorting.
    '2024' -> '2024-00-00', '2024-06' -> '2024-06-00', '' -> '0000-00-00'
    """
    if not date_str:
        return "0000-00-00"
    parts = date_str.split("-")
    while len(parts) < 3:
        parts.append("00")
    return "-".join(parts)
