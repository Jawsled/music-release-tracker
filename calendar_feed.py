"""Build RFC 5545 iCalendar (.ics) feeds for upcoming releases.

Only releases with a full calendar day (YYYY-MM-DD) become events: partial
dates (YYYY-MM / YYYY) can't be turned into a calendar day without inventing
one, so they are left out of the file.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

_FULL_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")

_SOURCE_LABELS = {
    "musicbrainz": "MusicBrainz",
    "itunes": "Apple Music",
    "bandcamp": "Bandcamp",
    "soundcloud": "SoundCloud",
}


def _escape_text(value: str) -> str:
    """Escape a TEXT value per RFC 5545 (backslash, comma, semicolon, newline)."""
    return (
        str(value or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\n")
    )


def _fold(line: str) -> str:
    """Fold a content line to <=75 octets without splitting UTF-8 code points."""
    if len(line.encode("utf-8")) <= 75:
        return line
    parts: list[str] = []
    chunk = ""
    chunk_bytes = 0
    limit = 75
    for ch in line:
        size = len(ch.encode("utf-8"))
        if chunk and chunk_bytes + size > limit:
            parts.append(chunk)
            chunk = ch
            chunk_bytes = size
            limit = 74  # continuation lines start with a single space
        else:
            chunk += ch
            chunk_bytes += size
    if chunk:
        parts.append(chunk)
    return "\r\n ".join(parts)


def _event_url(row: dict) -> str:
    url = "".join(ch for ch in str(row.get("mb_url") or "") if ch not in "\r\n").strip()
    if url:
        return url
    source = row.get("source") or "musicbrainz"
    mbid = (row.get("mbid") or "").strip()
    if source == "musicbrainz" and mbid:
        return f"https://musicbrainz.org/release-group/{mbid}"
    if source == "itunes":
        collection_id = row.get("itunes_collection_id")
        if collection_id:
            return f"https://music.apple.com/us/album/{collection_id}"
    return ""


def _event_uid(row: dict) -> str:
    source = re.sub(r"[^A-Za-z0-9._-]", "-", str(row.get("source") or "musicbrainz"))
    ident = row.get("id")
    if ident is None:
        ident = row.get("mbid") or ""
    safe = re.sub(r"[^A-Za-z0-9._-]", "-", str(ident))
    return f"release-{source}-{safe}@music-release-tracker.local"


def _valid_day(value: str) -> date | None:
    match = _FULL_DATE_RE.match(value or "")
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def build_ics(
    releases: list[dict],
    calendar_name: str = "Music Release Tracker — Upcoming",
) -> str:
    """Return an .ics document with one all-day event per full-date release."""
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    events: list[tuple[date, dict]] = []
    for row in releases:
        day = _valid_day(row.get("release_date") or "")
        if day is not None:
            events.append((day, row))
    events.sort(key=lambda item: (item[0], (item[1].get("artist_name") or "").lower()))

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Music Release Tracker//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape_text(calendar_name)}",
    ]

    for day, row in events:
        artist = (row.get("artist_name") or "Unknown Artist").strip()
        title = (row.get("title") or "Untitled Release").strip()
        release_type = (row.get("release_type") or "").strip()
        summary = f"{artist} – {title}"
        if release_type:
            summary += f" ({release_type})"
        source = row.get("source") or "musicbrainz"
        description_parts = []
        if release_type:
            description_parts.append(f"Release type: {release_type}")
        description_parts.append(f"Source: {_SOURCE_LABELS.get(source, source)}")
        url = _event_url(row)
        if url:
            description_parts.append(url)
        next_day = day + timedelta(days=1)

        lines.extend([
            "BEGIN:VEVENT",
            f"DTSTAMP:{now}",
            f"UID:{_event_uid(row)}",
            f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{next_day.strftime('%Y%m%d')}",
            f"SUMMARY:{_escape_text(summary)}",
            f"DESCRIPTION:{_escape_text(chr(10).join(description_parts))}",
        ])
        if url:
            lines.append(f"URL:{url}")
        lines.extend([
            "CATEGORIES:Music Release",
            "TRANSP:TRANSPARENT",
            "END:VEVENT",
        ])

    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
