"""MusicBrainz Release Editor seeding helpers.

Submission is deliberately human-in-the-loop: the app builds a flat form
payload for MusicBrainz's own "add release" editor and opens that editor in a
browser tab. The user reviews/edits and submits while signed in to MusicBrainz;
the app never stores MusicBrainz credentials or scripts a login.

This module keeps the pure formatting rules (URLs, dates, artist credits,
track seeding, duplicate classification) away from FastAPI so they can be
tested directly. Remote duplicate lookups are also here, wrapped in the short
TTL cache shared with the rest of the app.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import date
from urllib.parse import quote, urlencode, urlparse

import cache
import db
import musicbrainz

MB_RELEASE_ADD_URL = "https://musicbrainz.org/release/add"
MB_RELEASE_GROUP_URL = "https://musicbrainz.org/release-group/"
MB_RELEASE_URL = "https://musicbrainz.org/release/"

UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

SOURCE_LABELS = {
    "musicbrainz": "MusicBrainz",
    "itunes": "Apple Music",
    "bandcamp": "Bandcamp",
    "soundcloud": "SoundCloud",
    "deezer": "Deezer",
}

# MusicBrainz URL relationship type IDs that match how each source hosts a
# release. Only attached when the app has a *direct* release page URL.
SOURCE_LINK_TYPES = {
    "bandcamp": 74,     # purchase for download
    "soundcloud": 85,   # stream for free
    "deezer": 85,       # stream for free
    "itunes": 980,      # streaming page (paid streaming)
}

LINK_TYPE_LABELS = {
    74: "purchase for download",
    85: "stream for free",
    980: "streaming page",
}

MB_TYPE_LABELS = {
    "album": "Album",
    "single": "Single",
    "ep": "EP",
    "other": "Other",
}


def valid_uuid(value) -> bool:
    return bool(UUID_RE.match(str(value or "").strip()))


def source_label(source: str) -> str:
    key = str(source or "").strip().lower()
    return SOURCE_LABELS.get(key, key.title() or "Unknown source")


def _strip_query(url: str) -> str:
    """Keep the URL identity stable across tracking-query differences."""
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return parsed._replace(query="", fragment="").geturl()


def _is_direct_soundcloud_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    if host not in ("soundcloud.com", "www.soundcloud.com", "m.soundcloud.com"):
        return False
    path = (parsed.path or "").strip("/")
    if not path or path.startswith("search"):
        return False
    parts = [part for part in path.split("/") if part]
    # soundcloud.com/<user>/<track-or-set> (sets can have 4 segments).
    return len(parts) >= 2 and parts[1] != "search"


def _is_direct_bandcamp_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    if not host.endswith("bandcamp.com"):
        return False
    path = (parsed.path or "").lower()
    if "/search" in path:
        return False
    return "/album/" in path or "/track/" in path


def _is_direct_apple_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    if host not in ("music.apple.com", "itunes.apple.com", "geo.music.apple.com"):
        return False
    path = (parsed.path or "").lower()
    return "/album/" in path and "/search" not in path


def _is_direct_deezer_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    if host not in ("deezer.com", "www.deezer.com"):
        return False
    path = (parsed.path or "").lower()
    return "/album/" in path and "/search" not in path


def _apple_album_url(row: dict) -> str:
    collection_id = str(row.get("itunes_collection_id") or "").strip()
    if not collection_id:
        return ""
    title = str(row.get("title") or "").lower()
    slug = re.sub(r"[^a-z0-9]", "", title)
    return f"https://music.apple.com/us/album/{slug}/{collection_id}"


def direct_source_url(row: dict) -> str:
    """Return a direct source release page URL, or "" when none is known.

    Search pages and artist/profile fallbacks are intentionally excluded: only
    a URL that identifies this exact release is safe to seed as a MusicBrainz
    URL relationship and to look up for duplicate matches.
    """
    source = str(row.get("source") or "musicbrainz").strip().lower()
    mb_url = str(row.get("mb_url") or "").strip()

    if source == "itunes":
        direct = _apple_album_url(row)
        if direct:
            return direct
        if mb_url and _is_direct_apple_url(mb_url):
            return _strip_query(mb_url)
        return ""

    if source == "deezer":
        if mb_url and _is_direct_deezer_url(mb_url):
            return _strip_query(mb_url)
        album_id = str(row.get("deezer_album_id") or "").strip()
        if album_id:
            return f"https://www.deezer.com/album/{quote(album_id, safe='')}"
        return ""

    if source == "soundcloud":
        if mb_url and _is_direct_soundcloud_url(mb_url):
            return _strip_query(mb_url)
        return ""

    if source == "bandcamp":
        if mb_url and _is_direct_bandcamp_url(mb_url):
            return _strip_query(mb_url)
        return ""

    return ""


def release_view_url(row: dict) -> str:
    """Mirror the feed's "View on <source>" URL, including search fallbacks."""
    source = str(row.get("source") or "musicbrainz").strip().lower()
    artist = str(row.get("artist_name") or "").strip()
    title = str(row.get("title") or "").strip()
    mb_url = str(row.get("mb_url") or "").strip()

    if source == "soundcloud":
        if mb_url:
            return mb_url
        query = quote(f"{artist} {title}", safe="")
        return f"https://soundcloud.com/search?q={query}"
    if source == "itunes":
        collection_id = str(row.get("itunes_collection_id") or "").strip()
        if collection_id:
            slug = re.sub(r"[^a-z0-9]", "", title.lower())
            return f"https://music.apple.com/us/album/{slug}/{collection_id}"
        if mb_url:
            return mb_url
        return ""
    if source == "bandcamp":
        if mb_url:
            return mb_url
        artist_bandcamp = str(row.get("artist_bandcamp_url") or "").strip()
        if artist_bandcamp:
            return f"https://{artist_bandcamp}"
        query = quote(f"{artist} {title}", safe="")
        return f"https://bandcamp.com/search?q={query}"
    if source == "deezer":
        if mb_url:
            return mb_url
        album_id = str(row.get("deezer_album_id") or "").strip()
        if album_id:
            return f"https://www.deezer.com/album/{quote(album_id, safe='')}"
        return f"https://www.deezer.com/search/album/{quote(title, safe='')}"
    if mb_url:
        return mb_url
    mbid = str(row.get("mbid") or "").strip()
    return f"{MB_RELEASE_GROUP_URL}{mbid}" if mbid else ""


def parse_date_parts(value) -> tuple[int | None, int | None, int | None]:
    """Split an ISO-ish release date into (year, month, day), validating it."""
    text = str(value or "").strip()
    match = re.match(r"^(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?", text)
    if not match:
        return None, None, None
    year = int(match.group(1))
    month = int(match.group(2)) if match.group(2) else None
    day = int(match.group(3)) if match.group(3) else None
    if not 1 <= year <= 9999:
        return None, None, None
    if month is not None and not 1 <= month <= 12:
        return year, None, None
    if day is not None:
        try:
            date(year, month, day)
        except ValueError:
            return year, month, None
    return year, month, day


def mb_primary_type(release_type: str) -> str:
    """Map the app's release types to MusicBrainz primary types."""
    text = str(release_type or "").strip().lower()
    if text in ("album", "lp"):
        return "album"
    if text in ("ep", "extended play"):
        return "ep"
    if text in ("single", "broadcast"):
        return "single" if text == "single" else "other"
    return "other"


def parse_credits(raw) -> list[dict]:
    """Parse stored release credits into ordered {name, mbid} dicts."""
    if not raw:
        return []
    data = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return []
    if not isinstance(data, list):
        return []
    credits: list[dict] = []
    for entry in data:
        if isinstance(entry, str):
            name, mbid = entry.strip(), ""
        elif isinstance(entry, dict):
            artist = entry.get("artist") or {}
            name = str(
                entry.get("name")
                or (artist.get("name") if isinstance(artist, dict) else "")
                or ""
            ).strip()
            mbid = str(entry.get("mbid") or "").strip()
        else:
            continue
        if not name:
            continue
        credits.append({"name": name, "mbid": mbid if valid_uuid(mbid) else ""})
    return credits


def _credit_entries(anchor: dict, group_rows: list[dict]) -> list[dict]:
    """Build ordered artist-credit entries for a release (and its group)."""
    entries: list[dict] = []

    def add(name, mbid=""):
        name = str(name or "").strip()
        if not name:
            return
        mbid = str(mbid or "").strip()
        if not valid_uuid(mbid):
            mbid = ""
        name_key = name.casefold()
        for existing in entries:
            same_mbid = bool(mbid and existing["mbid"] and existing["mbid"].lower() == mbid.lower())
            same_name = existing["name"].casefold() == name_key
            # Same UUID always dedupes; same display name dedupes unless both
            # entries are known to be different artists by MBID.
            if same_mbid or (same_name and not (mbid and existing["mbid"])):
                if mbid and not existing["mbid"]:
                    existing["mbid"] = mbid
                return
        entries.append({"name": name, "mbid": mbid})

    # Tracked artists first (anchor, then grouped rows), then release-level
    # credits, since collaboration rows each repeat those credits.
    add(anchor.get("artist_name"), anchor.get("artist_mbid"))
    seen_rows = {anchor.get("id")}
    for row in group_rows:
        if row.get("id") in seen_rows:
            continue
        seen_rows.add(row.get("id"))
        add(row.get("artist_name"), row.get("artist_mbid"))
    for credit in parse_credits(anchor.get("credits")):
        add(credit.get("name"), credit.get("mbid"))
    for row in group_rows:
        if row.get("id") == anchor.get("id"):
            continue
        for credit in parse_credits(row.get("credits")):
            add(credit.get("name"), credit.get("mbid"))

    return entries


def _normalize_length_ms(value) -> int:
    if value in (None, ""):
        return 0
    if isinstance(value, str) and ":" in value:
        parts = value.strip().split(":")
        try:
            if len(parts) == 2:
                minutes, seconds = int(parts[0]), float(parts[1])
                total = minutes * 60 + seconds
            elif len(parts) == 3:
                hours, minutes, seconds = int(parts[0]), int(parts[1]), float(parts[2])
                total = hours * 3600 + minutes * 60 + seconds
            else:
                return 0
        except (TypeError, ValueError):
            return 0
        return int(round(total * 1000)) if total > 0 else 0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    return int(round(number)) if number > 0 else 0


def _clean_tracks(tracks) -> list[dict]:
    result: list[dict] = []
    if not isinstance(tracks, list):
        return result
    for track in tracks:
        if not isinstance(track, dict):
            continue
        title = str(track.get("title") or "").strip()
        if not title:
            continue
        length = _normalize_length_ms(
            track.get("length") if track.get("length") not in (None, "") else track.get("duration")
        )
        result.append({
            "number": len(result) + 1,
            "title": title,
            "length": length,
        })
    return result


def build_edit_note(anchor: dict, direct_url: str) -> str:
    label = source_label(anchor.get("source"))
    page_url = direct_url or release_view_url(anchor)
    if page_url:
        return (
            f"Tracklist and Metadata was provided by Music Release Tracker "
            f"based on information from {label} ({page_url})."
        )
    return (
        f"Tracklist and Metadata was provided by Music Release Tracker "
        f"based on information from {label}."
    )


def pick_release_group_mbid(matches) -> str:
    """Pick an existing release-group MBID to reuse, if duplicates found one.

    Release-group matches come first; a release match's ``release_group_mbid``
    is used as a fallback. Returns "" when no valid candidate exists, in which
    case a new release group is created from the seeded ``type``.
    """
    for candidate in matches or []:
        if candidate.get("kind") == "release_group" and valid_uuid(candidate.get("mbid")):
            return str(candidate["mbid"]).strip()
    for candidate in matches or []:
        if valid_uuid(candidate.get("release_group_mbid")):
            return str(candidate["release_group_mbid"]).strip()
    return ""


def build_release_seed(
    anchor: dict,
    group_rows: list[dict],
    tracks,
    *,
    edit_note: str = "",
    redirect_uri: str = "",
    release_group_mbid: str = "",
) -> tuple[dict, dict, list[str]]:
    """Build flat MusicBrainz Release Editor seeding fields for one release.

    When ``release_group_mbid`` is a valid MBID the release is seeded into
    that existing release group and no ``type`` is sent (MusicBrainz creates
    a new release group from ``type`` only when ``release_group`` is absent).
    """
    seed: dict[str, str] = {}
    warnings: list[str] = []
    title = str(anchor.get("title") or "").strip()
    source = str(anchor.get("source") or "").strip().lower()
    direct_url = direct_source_url(anchor)
    link_type = SOURCE_LINK_TYPES.get(source)
    reuse_group = release_group_mbid if valid_uuid(release_group_mbid) else ""

    seed["name"] = title

    release_type = str(anchor.get("release_type") or "").strip()
    mb_type = mb_primary_type(release_type)
    if reuse_group:
        seed["release_group"] = reuse_group
    else:
        seed["type"] = mb_type
        if not release_type:
            warnings.append(
                "Release type was missing; the MusicBrainz type defaulted to Other."
            )

    seed["status"] = "official"
    seed["packaging"] = "None"

    year, month, day = parse_date_parts(anchor.get("release_date"))
    event = {}
    if year:
        seed["events.0.date.year"] = str(year)
        event["year"] = year
        if month:
            seed["events.0.date.month"] = str(month)
            event["month"] = month
        if day:
            seed["events.0.date.day"] = str(day)
            event["day"] = day
    else:
        warnings.append("Release date is missing or invalid; add it in the MusicBrainz editor.")

    if direct_url and link_type:
        seed["urls.0.url"] = direct_url
        seed["urls.0.link_type"] = str(link_type)
    elif not direct_url:
        warnings.append(
            "No direct source release URL was found, so no URL relationship was prefilled."
        )
    elif not link_type:
        warnings.append(
            f"No MusicBrainz URL relationship type is configured for {source_label(source)}; "
            "the source URL was not prefilled."
        )

    artists = _credit_entries(anchor, group_rows)
    if not artists:
        warnings.append("No artist credit could be prepared; set the artist credit in MusicBrainz.")
    for index, artist in enumerate(artists):
        prefix = f"artist_credit.names.{index}"
        seed[f"{prefix}.name"] = artist["name"]
        seed[f"{prefix}.artist.name"] = artist["name"]
        if artist["mbid"]:
            seed[f"{prefix}.mbid"] = artist["mbid"]
        if index < len(artists) - 1:
            seed[f"{prefix}.join_phrase"] = " & "

    clean_tracks = _clean_tracks(tracks)
    if clean_tracks:
        seed["mediums.0.format"] = "digital media"
        for index, track in enumerate(clean_tracks):
            prefix = f"mediums.0.track.{index}"
            seed[f"{prefix}.name"] = track["title"]
            seed[f"{prefix}.number"] = str(track["number"])
            if track["length"]:
                seed[f"{prefix}.length"] = str(track["length"])
    else:
        warnings.append("No tracklist could be loaded; add tracks in the MusicBrainz editor.")

    if not edit_note:
        edit_note = build_edit_note(anchor, direct_url)
    if edit_note:
        seed["edit_note"] = edit_note
    if redirect_uri:
        seed["redirect_uri"] = redirect_uri

    parsed_date = ""
    if year:
        parsed_date = f"{year:04d}"
        if month:
            parsed_date += f"-{month:02d}"
            if day:
                parsed_date += f"-{day:02d}"

    # Cover art can't be seeded into the release editor; keep the source
    # artwork in the summary so the dialog can show it and, after submission,
    # pre-seed the add-cover-art form with it.
    artwork_url = ""
    for row in [anchor, *(group_rows or [])]:
        if str(row.get("artwork_url") or "").strip():
            artwork_url = str(row["artwork_url"]).strip()
            break

    summary = {
        "title": title,
        "release_type": release_type,
        "type": mb_type,
        "type_label": MB_TYPE_LABELS.get(mb_type, mb_type.title()),
        "release_group": reuse_group,
        "artwork_url": artwork_url,
        "status": "official",
        "status_label": "Official",
        "packaging": "None",
        "date": parsed_date,
        "event": event,
        "artists": artists,
        "tracks": clean_tracks,
        "track_count": len(clean_tracks),
        "url": direct_url,
        "link_type": link_type if direct_url else None,
        "link_type_label": LINK_TYPE_LABELS.get(link_type, "") if direct_url else "",
        "link_type_options": [
            {"id": type_id, "label": label}
            for type_id, label in LINK_TYPE_LABELS.items()
        ],
        "edit_note": edit_note,
        "redirect_uri": redirect_uri,
    }
    return seed, summary, warnings


def cover_art_add_url(release_mbid: str, artwork_url: str = "", origin_url: str = "") -> str:
    """Build the MusicBrainz add-cover-art URL for a submitted release.

    When artwork is known it is pre-seeded with the Enhanced Cover Art
    Uploads userscript's ``x_seed`` format (image 0, type Front); without
    the userscript the extra query parameters are ignored and the plain
    form opens.
    """
    base = f"{MB_RELEASE_URL}{release_mbid.strip()}/add-cover-art"
    artwork = str(artwork_url or "").strip()
    if not artwork:
        return base
    params = {
        "x_seed.image.0.url": artwork,
        "x_seed.image.0.types": "[1]",
    }
    if str(origin_url or "").strip():
        params["x_seed.origin"] = str(origin_url).strip()
    return f"{base}?{urlencode(params)}"


def submission_state(rows: list[dict]) -> dict:
    """Derive the shared submission state from grouped release rows."""
    opened_values = [
        str(row.get("mb_submission_opened_at") or "").strip()
        for row in rows
    ]
    submitted_values = [
        str(row.get("mb_submission_submitted_at") or "").strip()
        for row in rows
    ]
    mbids = [
        str(row.get("mb_submission_release_mbid") or "").strip()
        for row in rows
    ]
    opened_values = [value for value in opened_values if value]
    submitted_values = [value for value in submitted_values if value]
    release_mbid = next((mbid for mbid in mbids if mbid), "")
    submitted = bool(release_mbid or submitted_values)
    return {
        "opened": bool(opened_values) or submitted,
        "opened_at": max(opened_values) if opened_values else "",
        "submitted": submitted,
        "submitted_at": max(submitted_values) if submitted_values else "",
        "release_mbid": release_mbid,
        "release_url": f"{MB_RELEASE_URL}{release_mbid}" if release_mbid else "",
    }


# ---------------------------------------------------------------------------
# Duplicate detection
# ---------------------------------------------------------------------------

def _lucene_quote(value: str) -> str:
    """Quote a value as a Lucene phrase, escaping query syntax characters."""
    text = str(value or "")
    text = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def artist_search_filter(artist_mbid: str, artist_name: str) -> str:
    if valid_uuid(artist_mbid):
        return f"arid:{artist_mbid.strip()}"
    if str(artist_name or "").strip():
        return f"artist:{_lucene_quote(artist_name)}"
    return ""


def build_release_group_query(title: str, artist_mbid: str = "", artist_name: str = "") -> str:
    parts = []
    if str(title or "").strip():
        parts.append(f"releasegroup:{_lucene_quote(title)}")
    artist_filter = artist_search_filter(artist_mbid, artist_name)
    if artist_filter:
        parts.append(artist_filter)
    return " AND ".join(parts)


def build_release_query(title: str, artist_mbid: str = "", artist_name: str = "") -> str:
    parts = []
    if str(title or "").strip():
        parts.append(f"release:{_lucene_quote(title)}")
    artist_filter = artist_search_filter(artist_mbid, artist_name)
    if artist_filter:
        parts.append(artist_filter)
    return " AND ".join(parts)


def _match_sort_key(match: dict):
    exact = 0 if match.get("exact_source_url") else 1
    in_app = 0 if match.get("in_app") else 1
    kind = 0 if match.get("kind") == "release" else 1
    return (exact, in_app, kind, str(match.get("title") or "").lower(), str(match.get("mbid") or ""))


def merge_duplicate_matches(local_matches, url_matches, release_group_matches, release_matches) -> list[dict]:
    """Merge duplicate candidates, distinguishing releases from release groups.

    A release MBID and a release-group MBID are different identifiers, so they
    stay separate entries even when both describe the same title. Entries for
    the same (kind, MBID) are folded together, preserving the strongest signal
    (exact source URL / present in the app).
    """
    merged: dict[tuple[str, str], dict] = {}

    def add(kind: str, candidate: dict, *, in_app=False, exact_source_url=False):
        mbid = str(candidate.get("mbid") or "").strip()
        if not mbid:
            return
        key = (kind, mbid.lower())
        release_group_mbid = str(candidate.get("release_group_mbid") or "").strip()
        entry = merged.get(key)
        if entry is None:
            entry = {
                "kind": kind,
                "mbid": mbid,
                "title": str(candidate.get("title") or "").strip(),
                "artist": str(candidate.get("artist") or "").strip(),
                "date": str(candidate.get("date") or "").strip(),
                "type": str(candidate.get("type") or "").strip(),
                "status": str(candidate.get("status") or "").strip(),
                "release_group_mbid": release_group_mbid,
                "url": (f"{MB_RELEASE_URL}{mbid}" if kind == "release"
                        else f"{MB_RELEASE_GROUP_URL}{mbid}"),
                "in_app": bool(in_app),
                "exact_source_url": bool(exact_source_url),
                "hidden": bool(candidate.get("hidden", False)),
            }
            merged[key] = entry
        else:
            entry["in_app"] = entry["in_app"] or bool(in_app)
            entry["exact_source_url"] = entry["exact_source_url"] or bool(exact_source_url)
            entry["hidden"] = entry["hidden"] or bool(candidate.get("hidden", False))
            if not entry["title"] and candidate.get("title"):
                entry["title"] = str(candidate["title"]).strip()
            if not entry["artist"] and candidate.get("artist"):
                entry["artist"] = str(candidate["artist"]).strip()
            if not entry["date"] and candidate.get("date"):
                entry["date"] = str(candidate["date"]).strip()
            if not entry["type"] and candidate.get("type"):
                entry["type"] = str(candidate["type"]).strip()
            if not entry["status"] and candidate.get("status"):
                entry["status"] = str(candidate["status"]).strip()
            if not entry["release_group_mbid"] and release_group_mbid:
                entry["release_group_mbid"] = release_group_mbid

    for candidate in local_matches or []:
        add("release_group", candidate, in_app=True)
    for candidate in url_matches or []:
        add("release", candidate, exact_source_url=True)
    for candidate in release_group_matches or []:
        add("release_group", candidate)
    for candidate in release_matches or []:
        add("release", candidate)

    return sorted(merged.values(), key=_match_sort_key)


def local_app_duplicate_matches(anchor: dict, group_rows: list[dict]) -> list[dict]:
    """MusicBrainz-sourced app rows matching the release title for these artists."""
    artist_ids = sorted({
        int(row["artist_id"])
        for row in ([anchor, *(group_rows or [])])
        if row.get("artist_id") not in (None, "")
    })
    target = db.normalize_release_title(anchor.get("title") or "")
    if not artist_ids or not target:
        return []
    matches: list[dict] = []
    for row in db.get_musicbrainz_releases_for_artists(artist_ids):
        if db.normalize_release_title(row.get("title") or "") != target:
            continue
        mbid = str(row.get("mbid") or "").strip()
        if not mbid:
            continue
        matches.append({
            "kind": "release_group",
            "mbid": mbid,
            "title": row.get("title") or "",
            "artist": row.get("artist_name") or "",
            "date": row.get("release_date") or "",
            "type": row.get("release_type") or "",
            "status": "",
            "release_group_mbid": mbid,
            "hidden": row.get("is_visible") == 0,
        })
    return matches


def _duplicate_cache_key(direct_url: str, artist_mbid: str, artist_name: str, title: str) -> str:
    norm_title = db.normalize_release_title(title or "")
    artist_key = (
        artist_mbid.strip().lower() if valid_uuid(artist_mbid)
        else f"name:{str(artist_name or '').strip().casefold()}"
    )
    raw = "\x1f".join([direct_url or "", artist_key, norm_title])
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()
    return f"mb_dups:{digest}"


def _norm_title(value: str) -> str:
    return db.normalize_release_title(value or "")


# Interactive duplicate checks must not inherit the background-scan retry
# patience: when MusicBrainz returns 503s, each lookup is capped here so the
# dialog returns (with a warning) instead of stacking minutes of backoffs.
DUPLICATE_LOOKUP_TIMEOUT = 10.0


async def _fetch_remote_duplicates(
    direct_url: str,
    artist_mbid: str,
    artist_name: str,
    title: str,
) -> dict:
    """Run MusicBrainz duplicate lookups, tolerating individual failures.

    The three lookups run concurrently (each capped by
    ``DUPLICATE_LOOKUP_TIMEOUT``) so 503 backoffs overlap instead of stacking.
    Returns a plain dict; ``checked`` is True only when every applicable
    lookup succeeded. Callers cache only complete results.
    """
    warnings: list[str] = []
    checked = True
    title_key = _norm_title(title)
    url_matches: list[dict] = []
    release_group_matches: list[dict] = []
    release_matches: list[dict] = []

    def _warn(message: str):
        warnings.append(message)

    async def _url_lookup():
        return await musicbrainz.get_releases_by_url(direct_url)

    async def _rg_lookup():
        raw = await musicbrainz.search_release_groups(
            build_release_group_query(title, artist_mbid, artist_name), limit=10)
        return [item for item in (raw or [])
                if _norm_title(item.get("title") or "") == title_key]

    async def _rel_lookup():
        raw = await musicbrainz.search_releases(
            build_release_query(title, artist_mbid, artist_name), limit=10)
        return [item for item in (raw or [])
                if _norm_title(item.get("title") or "") == title_key]

    lookups = []
    if direct_url:
        lookups.append(("url", _url_lookup()))
    if build_release_group_query(title, artist_mbid, artist_name):
        lookups.append(("release_group", _rg_lookup()))
    if build_release_query(title, artist_mbid, artist_name):
        lookups.append(("release", _rel_lookup()))

    results = await asyncio.gather(
        *(asyncio.wait_for(coro, DUPLICATE_LOOKUP_TIMEOUT) for _, coro in lookups),
        return_exceptions=True,
    )
    for (kind, _), result in zip(lookups, results):
        if isinstance(result, BaseException):
            checked = False
            if kind == "url":
                _warn("Could not check whether a MusicBrainz release already uses this source URL.")
            elif kind == "release_group":
                _warn("Could not search MusicBrainz release groups for duplicates.")
            else:
                _warn("Could not search MusicBrainz releases for duplicates.")
            continue
        if kind == "url":
            url_matches = result
        elif kind == "release_group":
            release_group_matches = result
        else:
            release_matches = result

    if not checked and not warnings:
        _warn("MusicBrainz duplicate check could not be completed.")

    return {
        "checked": checked,
        "url_matches": url_matches,
        "release_group_matches": release_group_matches,
        "release_matches": release_matches,
        "warnings": warnings,
    }


def _remote_duplicate_result_valid(value) -> bool:
    return isinstance(value, dict) and value.get("checked") is True


async def find_duplicates(anchor: dict, group_rows: list[dict]) -> dict:
    """Return categorized duplicate matches for a release about to be submitted."""
    local_matches = local_app_duplicate_matches(anchor, group_rows)
    direct_url = direct_source_url(anchor)
    artist_mbid = str(anchor.get("artist_mbid") or "").strip()
    artist_name = str(anchor.get("artist_name") or "").strip()
    title = str(anchor.get("title") or "").strip()

    key = _duplicate_cache_key(direct_url, artist_mbid, artist_name, title)
    fetch = lambda: _fetch_remote_duplicates(
        direct_url, artist_mbid, artist_name, title
    )
    try:
        remote = await cache.cached(
            key,
            cache.TTL_DUPLICATE_CHECK,
            fetch,
            validate=_remote_duplicate_result_valid,
        )
    except Exception:
        remote = {
            "checked": False,
            "url_matches": [],
            "release_group_matches": [],
            "release_matches": [],
            "warnings": ["MusicBrainz duplicate check could not be completed."],
        }

    if not isinstance(remote, dict):
        remote = {
            "checked": False,
            "url_matches": [],
            "release_group_matches": [],
            "release_matches": [],
            "warnings": ["MusicBrainz duplicate check could not be completed."],
        }

    matches = merge_duplicate_matches(
        local_matches,
        remote.get("url_matches") or [],
        remote.get("release_group_matches") or [],
        remote.get("release_matches") or [],
    )
    return {
        "checked": bool(remote.get("checked")),
        "matches": matches,
        "warnings": list(remote.get("warnings") or []),
    }
