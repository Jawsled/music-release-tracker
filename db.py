from __future__ import annotations

import asyncio
import json
import re
import secrets
import sqlite3
import threading
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

DB_PATH = str(Path(__file__).resolve().parent / "music-release-tracker.db")

# Bump when the artist export gains a field so importers can adapt.
ARTISTS_EXPORT_VERSION = 8
# Number of automatic artist JSON snapshots kept in BACKUP/.
ARTIST_BACKUP_KEEP = 30
# Bump to discard notes produced by an older automatic backfill policy.
ARTIST_NOTE_POLICY_VERSION = 2

_conn: sqlite3.Connection | None = None
_conn_thread: int | None = None

# While > 0, write helpers defer commits so a whole unit of work (one
# artist's scan/import) lands in a single transaction. See batch().
_batch_depth = 0

# MRT_LOWER is called for every row by search/sort queries, but artist names
# repeat heavily; memoize the mapping so the Python callback is nearly free.
_lower_cache: dict[str, str] = {}


def _mrt_lower(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    lowered = _lower_cache.get(value)
    if lowered is None:
        lowered = value.lower()
        if len(_lower_cache) >= 4096:
            _lower_cache.clear()
        _lower_cache[value] = lowered
    return lowered


def _db_state_stamp() -> tuple[int, int]:
    """Cheap token that changes whenever DB state changes.

    ``conn.total_changes`` catches writes made through this process's shared
    connection immediately (including uncommitted rows inside batch() and
    settings written to ``meta``). ``PRAGMA data_version`` changes when another
    connection commits, covering external changes and any other process.
    """
    conn = get_db()
    try:
        total_changes = int(conn.total_changes)
    except (sqlite3.Error, TypeError, ValueError):
        total_changes = 0
    try:
        data_version = int(conn.execute("PRAGMA data_version").fetchone()[0])
    except (sqlite3.Error, TypeError, ValueError):
        data_version = 0
    return (total_changes, data_version)


class _TaskReentrantLock:
    """Async lock a task may re-acquire (batch() may nest in one call path).

    Different tasks still serialize — two concurrent scans never interleave
    their uncommitted rows into one transaction — while a task that opens
    a second batch() inside an existing one simply joins it.
    """

    def __init__(self):
        self._lock = asyncio.Lock()
        self._owner: asyncio.Task | None = None
        self._depth = 0

    async def __aenter__(self):
        task = asyncio.current_task()
        if self._owner is not None and self._owner is task:
            self._depth += 1
            return self
        await self._lock.acquire()
        self._owner = task
        self._depth = 1
        return self

    async def __aexit__(self, *exc):
        self._depth -= 1
        if self._depth == 0:
            self._owner = None
            self._lock.release()
        return False


_batch_lock = _TaskReentrantLock()


@asynccontextmanager
async def batch():
    """Group writes into one commit (typically per artist / per import).

    Nests safely: only the outermost exit commits, and any exception rolls
    the whole group back. Reads on the same connection still see the
    group's uncommitted rows, so in-batch dedup checks stay correct.
    """
    global _batch_depth
    conn = get_db()
    async with _batch_lock:
        _batch_depth += 1
        try:
            yield
        except BaseException:
            _batch_depth -= 1
            if _batch_depth == 0:
                conn.rollback()
            raise
        else:
            _batch_depth -= 1
            if _batch_depth == 0:
                conn.commit()


def _maybe_commit():
    """Commit unless a batch() group is open (it commits on exit)."""
    if _batch_depth == 0:
        get_db().commit()


def get_db() -> sqlite3.Connection:
    global _conn, _conn_thread
    if _conn is None or _conn_thread != threading.get_ident():
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        # SQLite's LOWER()/LIKE only fold ASCII. Search and artist sorting
        # should also match accented letters ("edith" / "Édith"), so use a
        # Python-side lowercasing helper for those columns.
        _conn.create_function("MRT_LOWER", 1, _mrt_lower)
        _conn.execute("PRAGMA foreign_keys = ON")
        _conn.execute("PRAGMA journal_mode = WAL")
        # Local single-user app: NORMAL is durability-safe under WAL (a power
        # cut can lose the last transaction, never corrupt the database) and
        # drops the fsync-per-commit cost. The rest keep hot reads in memory.
        _conn.execute("PRAGMA synchronous = NORMAL")
        _conn.execute("PRAGMA temp_store = MEMORY")
        _conn.execute("PRAGMA cache_size = -20000")  # ~20 MB page cache
        _conn.execute("PRAGMA mmap_size = 268435456")  # 256 MB
        _conn_thread = threading.get_ident()
    return _conn


def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS artists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mbid TEXT,
            name TEXT NOT NULL,
            disambiguation TEXT DEFAULT '',
            note_source TEXT DEFAULT '',
            note_checked_at TEXT DEFAULT '',
            itunes_artist_id INTEGER,
            deezer_id INTEGER,
            deezer_url TEXT,
            mb_confirmed_links TEXT DEFAULT '',
            links_checked_at TEXT DEFAULT '',
            added_at TEXT NOT NULL
        );

                CREATE TABLE IF NOT EXISTS releases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mbid TEXT NOT NULL,
            artist_id INTEGER NOT NULL,
            source TEXT DEFAULT 'musicbrainz',
            title TEXT NOT NULL,
            release_type TEXT NOT NULL,
            release_date TEXT DEFAULT '',
            first_seen_at TEXT NOT NULL,
            notified INTEGER DEFAULT 0,
            release_day_notified INTEGER DEFAULT 0,
            mb_url TEXT DEFAULT '',
            itunes_collection_id TEXT,
            artwork_url TEXT DEFAULT '',
            credits TEXT DEFAULT '',
            deezer_album_id INTEGER,
            track_count INTEGER,
            FOREIGN KEY (artist_id) REFERENCES artists(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS api_cache (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            fetched_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS dedup_suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER NOT NULL,
            hide_release INTEGER NOT NULL,
            keeper_release INTEGER NOT NULL,
            confidence REAL DEFAULT 0,
            reason TEXT DEFAULT '',
            status TEXT DEFAULT 'pending',
            created_at TEXT NOT NULL,
            decided_at TEXT,
            UNIQUE(artist_id, hide_release, keeper_release),
            FOREIGN KEY (artist_id) REFERENCES artists(id) ON DELETE CASCADE,
            FOREIGN KEY (hide_release) REFERENCES releases(id) ON DELETE CASCADE,
            FOREIGN KEY (keeper_release) REFERENCES releases(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS dedup_pair_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist_id INTEGER NOT NULL,
            release_low INTEGER NOT NULL,
            release_high INTEGER NOT NULL,
            decision TEXT NOT NULL,
            origin TEXT DEFAULT 'candidate_card',
            reason TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            decided_at TEXT,
            UNIQUE(artist_id, release_low, release_high),
            FOREIGN KEY (artist_id) REFERENCES artists(id) ON DELETE CASCADE,
            FOREIGN KEY (release_low) REFERENCES releases(id) ON DELETE CASCADE,
            FOREIGN KEY (release_high) REFERENCES releases(id) ON DELETE CASCADE
        );
    """)

    migrations = [
        "ALTER TABLE releases ADD COLUMN source TEXT DEFAULT 'musicbrainz'",
        "ALTER TABLE releases ADD COLUMN itunes_collection_id TEXT",
        "ALTER TABLE artists ADD COLUMN itunes_artist_id INTEGER",
        "ALTER TABLE releases ADD COLUMN credits TEXT DEFAULT ''",
        "ALTER TABLE artists ADD COLUMN soundcloud_permalink TEXT",
        "ALTER TABLE releases ADD COLUMN soundcloud_track_id TEXT",
        "ALTER TABLE releases ADD COLUMN soundcloud_playlist_id TEXT",
        "ALTER TABLE releases ADD COLUMN track_titles TEXT DEFAULT ''",
        "ALTER TABLE releases ADD COLUMN is_visible INTEGER DEFAULT 1",
        "ALTER TABLE releases ADD COLUMN hidden_reason TEXT DEFAULT ''",
        "ALTER TABLE releases ADD COLUMN duplicate_of INTEGER",
        "ALTER TABLE releases ADD COLUMN dedup_ignored INTEGER DEFAULT 0",
        "ALTER TABLE artists ADD COLUMN bandcamp_url TEXT",
        "ALTER TABLE artists ADD COLUMN bandcamp_band_id TEXT",
        "ALTER TABLE artists ADD COLUMN archived INTEGER DEFAULT 0",
        "ALTER TABLE artists ADD COLUMN favorite INTEGER DEFAULT 0",
        "ALTER TABLE releases ADD COLUMN bandcamp_item_id TEXT",
        "ALTER TABLE releases ADD COLUMN bandcamp_item_type TEXT",
        "ALTER TABLE artists ADD COLUMN note_source TEXT DEFAULT ''",
        "ALTER TABLE artists ADD COLUMN note_checked_at TEXT DEFAULT ''",
        "ALTER TABLE artists ADD COLUMN deezer_id INTEGER",
        "ALTER TABLE artists ADD COLUMN deezer_url TEXT",
        "ALTER TABLE releases ADD COLUMN deezer_album_id INTEGER",
        "ALTER TABLE releases ADD COLUMN track_count INTEGER",
        "ALTER TABLE artists ADD COLUMN mb_confirmed_links TEXT DEFAULT ''",
        "ALTER TABLE artists ADD COLUMN links_checked_at TEXT DEFAULT ''",
        "ALTER TABLE releases ADD COLUMN mb_submission_opened_at TEXT DEFAULT ''",
        "ALTER TABLE releases ADD COLUMN mb_submission_submitted_at TEXT DEFAULT ''",
        "ALTER TABLE releases ADD COLUMN mb_submission_release_mbid TEXT DEFAULT ''",
    ]
    for sql in migrations:
        try:
            conn.execute(sql)
            conn.commit()
        except sqlite3.OperationalError:
            pass  # Column already exists

    # Existing rows with a stored tracklist can derive their count without a
    # fetch. Singles use this to decide whether their Tracklist button shows.
    try:
        rows = conn.execute(
            "SELECT id, track_titles FROM releases "
            "WHERE COALESCE(track_count, 0) = 0 "
            "AND COALESCE(track_titles, '') != ''"
        ).fetchall()
        filled = 0
        for row in rows:
            try:
                titles = json.loads(row["track_titles"])
            except (TypeError, ValueError):
                continue
            if not isinstance(titles, list):
                continue
            count = sum(1 for title in titles if str(title or "").strip())
            if count > 0:
                conn.execute(
                    "UPDATE releases SET track_count = ? WHERE id = ?",
                    (count, row["id"]),
                )
                filled += 1
        if filled:
            conn.commit()
    except sqlite3.OperationalError:
        pass

    # Existing notes pre-date note provenance. Treat every non-empty note as
    # user-owned so automatic backfill can never overwrite or clear it.
    try:
        conn.execute(
            "UPDATE artists SET note_source = 'manual' "
            "WHERE COALESCE(note_source, '') = '' "
            "AND TRIM(COALESCE(disambiguation, '')) != ''"
        )
        conn.commit()
    except sqlite3.OperationalError:
        pass

    # One-time cleanup of notes from the first automatic backfill pass, whose
    # SoundCloud/iTunes text was mostly promo or a bare genre. Manual edits are
    # untouched; those rows become eligible again under the new policy.
    try:
        row = conn.execute(
            "SELECT value FROM meta WHERE key = 'artist_note_policy_version'"
        ).fetchone()
        current_policy = row["value"] if row else None
        if current_policy != str(ARTIST_NOTE_POLICY_VERSION):
            conn.execute(
                "UPDATE artists SET disambiguation = '', note_source = '', "
                "note_checked_at = '' "
                "WHERE note_source IN ('bandcamp', 'soundcloud', 'itunes', 'llm') "
                "AND COALESCE(note_checked_at, '') != ''"
            )
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('artist_note_policy_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(ARTIST_NOTE_POLICY_VERSION),),
            )
            conn.commit()
    except sqlite3.OperationalError:
        pass

    # Migration: add release_day_notified column for existing databases
    try:
        conn.execute("ALTER TABLE releases ADD COLUMN release_day_notified INTEGER DEFAULT 0")
        conn.commit()
    except sqlite3.OperationalError:
        pass

        # Migration: add mb_url column for existing databases
    try:
        conn.execute("ALTER TABLE releases ADD COLUMN mb_url TEXT DEFAULT ''")
        conn.commit()
    except sqlite3.OperationalError:
        pass

    # Migration: add artwork_url column for existing databases
    try:
        conn.execute("ALTER TABLE releases ADD COLUMN artwork_url TEXT DEFAULT ''")
        conn.commit()
    except sqlite3.OperationalError:
        pass

    conn.commit()

    # Indexes for the hot lookup paths (scan dedup, unseen queries, feed
    # ordering). IF NOT EXISTS keeps this a no-op on databases that already
    # carry them, while fresh installs get them from the start.
    indexes = [
        "CREATE INDEX IF NOT EXISTS idx_releases_artist ON releases(artist_id)",
        "CREATE INDEX IF NOT EXISTS idx_releases_artist_mbid ON releases(artist_id, mbid)",
        "CREATE INDEX IF NOT EXISTS idx_releases_artist_itunes ON releases(artist_id, itunes_collection_id)",
        "CREATE INDEX IF NOT EXISTS idx_releases_artist_sc_track ON releases(artist_id, soundcloud_track_id)",
        "CREATE INDEX IF NOT EXISTS idx_releases_artist_sc_playlist ON releases(artist_id, soundcloud_playlist_id)",
        "CREATE INDEX IF NOT EXISTS idx_releases_artist_bc ON releases(artist_id, bandcamp_item_id)",
        "CREATE INDEX IF NOT EXISTS idx_releases_artist_deezer ON releases(artist_id, deezer_album_id)",
        "CREATE INDEX IF NOT EXISTS idx_releases_unseen ON releases(notified, is_visible)",
        "CREATE INDEX IF NOT EXISTS idx_releases_visible_date ON releases(is_visible, release_date, first_seen_at)",
        "CREATE INDEX IF NOT EXISTS idx_releases_hidden_reason ON releases(is_visible, hidden_reason)",
        "CREATE INDEX IF NOT EXISTS idx_releases_duplicate_of ON releases(duplicate_of)",
        "CREATE INDEX IF NOT EXISTS idx_artists_mbid ON artists(mbid)",
        "CREATE INDEX IF NOT EXISTS idx_artists_itunes ON artists(itunes_artist_id)",
        "CREATE INDEX IF NOT EXISTS idx_artists_sc ON artists(soundcloud_permalink)",
        "CREATE INDEX IF NOT EXISTS idx_artists_bc ON artists(bandcamp_url)",
        "CREATE INDEX IF NOT EXISTS idx_artists_deezer_id ON artists(deezer_id)",
        "CREATE INDEX IF NOT EXISTS idx_artists_deezer_url ON artists(deezer_url)",
        "CREATE INDEX IF NOT EXISTS idx_dedup_suggestions_artist ON dedup_suggestions(artist_id, status)",
        "CREATE INDEX IF NOT EXISTS idx_dedup_pair_decisions_artist ON dedup_pair_decisions(artist_id, decision)",
    ]
    for sql in indexes:
        try:
            conn.execute(sql)
        except sqlite3.OperationalError:
            pass  # index exists under a different definition
    conn.commit()

    # Fold any WAL content back into the main .db file so that copying just
    # music-release-tracker.db (without its -wal/-shm sidecars) always
    # carries the full data. Cheap and safe to run on every startup.
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.OperationalError:
        pass

    # Drop cache entries nothing has touched in months (deleted releases leave
    # orphans behind) so the cache can't grow without bound.
    try:
        cache_prune()
    except sqlite3.OperationalError:
        pass


def get_counts() -> dict[str, int]:
    """Return artist/release totals (for startup diagnostics)."""
    conn = get_db()
    artists = conn.execute("SELECT COUNT(*) c FROM artists").fetchone()["c"]
    releases = conn.execute("SELECT COUNT(*) c FROM releases").fetchone()["c"]
    return {"artists": artists, "releases": releases}


def backup_database(keep: int = 5) -> str | None:
    """Save a timestamped, consistent snapshot of the database into BACKUP/.

    Uses SQLite's online backup API instead of copying the file. In WAL mode a
    plain copy can catch a half-checkpointed main file, or miss the -wal
    sidecar entirely, producing a corrupt or empty backup. The copy is written
    to a temporary file, integrity-checked, then renamed into place so a failed
    backup never leaves a broken .db behind.

    Never raises: returns the backup path, or None when anything goes wrong.
    """
    from datetime import datetime
    try:
        backup_dir = Path(DB_PATH).parent / "BACKUP"
        backup_dir.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = backup_dir / f"music-release-tracker-{stamp}.db"
        tmp = backup_dir / f"{dest.name}.tmp"
        try:
            tmp.unlink()
        except OSError:
            pass

        try:
            dest_conn = sqlite3.connect(tmp)
            try:
                get_db().backup(dest_conn)
                status = dest_conn.execute("PRAGMA integrity_check").fetchone()[0]
                if status != "ok":
                    raise sqlite3.DatabaseError(f"backup integrity check failed: {status}")
            finally:
                dest_conn.close()
            tmp.replace(dest)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise

        existing = sorted(backup_dir.glob("music-release-tracker-*.db"))
        for old in existing[:-keep] if len(existing) > keep else []:
            try:
                old.unlink()
            except OSError:
                pass
        return str(dest)
    except Exception:
        return None


def _artists_export_payload(artists: list[dict]) -> dict:
    """Build the importable artist export payload."""
    return {
        "version": ARTISTS_EXPORT_VERSION,
        "artists": [
            {
                "mbid": a.get("mbid", "") or "",
                "name": a.get("name", ""),
                "disambiguation": a.get("disambiguation", "") or "",
                "note_source": a.get("note_source", "") or "",
                "itunes_artist_id": a.get("itunes_artist_id"),
                "soundcloud_permalink": a.get("soundcloud_permalink"),
                "bandcamp_url": a.get("bandcamp_url"),
                "bandcamp_band_id": a.get("bandcamp_band_id"),
                "deezer_id": a.get("deezer_id"),
                "deezer_url": a.get("deezer_url"),
                "mb_confirmed_links": artist_confirmed_links(a),
                "links_checked_at": a.get("links_checked_at", "") or "",
                "archived": bool(a.get("archived")),
                "favorite": bool(a.get("favorite")),
            }
            for a in artists
        ],
    }


def artists_export_payload() -> dict:
    """Artist export payload, shared by the API endpoint and backups."""
    return _artists_export_payload(get_all_artists())


def _backup_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def backup_artists_json(keep: int = ARTIST_BACKUP_KEEP) -> str | None:
    """Save a timestamped JSON snapshot of tracked artists into BACKUP/.

    Called before init_db() runs migrations at startup, so a future schema
    change can never strand the artist list, and refreshed once a day while
    the app stays open. The payload matches /api/artists/export, so a
    snapshot can be re-imported from the Artists page.

    Never raises: returns the path, or None when there is nothing to save or
    anything goes wrong.
    """
    from datetime import datetime
    db_file = Path(DB_PATH)
    try:
        # A fresh install has no database yet: don't create one just to find
        # an empty artist list.
        if not db_file.exists() or db_file.stat().st_size == 0:
            return None
        artists = get_all_artists()
        if not artists:
            return None
        payload = _artists_export_payload(artists)

        backup_dir = db_file.parent / "BACKUP"
        backup_dir.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = backup_dir / f"music-release-tracker-artists-{stamp}.json"
        if dest.exists():
            # Two snapshots in the same second (startup + immediate refresh).
            dest = backup_dir / (
                f"music-release-tracker-artists-{stamp}-"
                f"{datetime.now().strftime('%f')}.json"
            )
        tmp = backup_dir / f"{dest.name}.tmp"
        try:
            tmp.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            tmp.replace(dest)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise

        existing = sorted(
            backup_dir.glob("music-release-tracker-artists-*.json"),
            key=_backup_mtime,
        )
        for old in existing[:-keep] if len(existing) > keep else []:
            try:
                old.unlink()
            except OSError:
                pass
        return str(dest)
    except Exception:
        return None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# --- Artists ---

def add_artist(
    mbid: str,
    name: str,
    disambiguation: str = "",
    itunes_artist_id: int | None = None,
    soundcloud_permalink: str | None = None,
    bandcamp_url: str | None = None,
    bandcamp_band_id: str | None = None,
    deezer_id: int | None = None,
    deezer_url: str | None = None,
    archived: bool = False,
    favorite: bool = False,
    note_source: str = "",
    mb_confirmed_links: dict | str | None = None,
    links_checked_at: str = "",
) -> dict:
    conn = get_db()
    note_source = (note_source or "").strip().lower()
    if not note_source and (disambiguation or "").strip():
        note_source = "manual"
    if isinstance(mb_confirmed_links, dict):
        confirmed_text = (
            json.dumps(mb_confirmed_links, sort_keys=True) if mb_confirmed_links else ""
        )
    else:
        confirmed_text = str(mb_confirmed_links or "").strip()
    cursor = conn.execute(
        "INSERT INTO artists (mbid, name, disambiguation, note_source, note_checked_at, "
        "itunes_artist_id, soundcloud_permalink, bandcamp_url, bandcamp_band_id, "
        "deezer_id, deezer_url, mb_confirmed_links, links_checked_at, "
        "archived, favorite, added_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            mbid, name, disambiguation, note_source, "", itunes_artist_id,
            soundcloud_permalink, bandcamp_url, bandcamp_band_id, deezer_id,
            deezer_url, confirmed_text, str(links_checked_at or "").strip(),
            1 if archived else 0, 1 if favorite else 0, _now_iso(),
        ),
    )
    _maybe_commit()
    # Return the row that was just inserted. Looking it up by source ID could
    # return an older row when two artists share a profile URL (e.g. a
    # duplicated import), which would mix their releases.
    row = conn.execute(
        "SELECT * FROM artists WHERE id = ?", (cursor.lastrowid,)
    ).fetchone()
    return dict(row)


def remove_artist(artist_id: int):
    conn = get_db()
    conn.execute("DELETE FROM artists WHERE id = ?", (artist_id,))
    _maybe_commit()


def get_all_artists(include_archived: bool = True) -> list[dict]:
    """Return tracked artists, excluding archived ones when requested.

    Archive excludes an artist from full scans, not from the library: the
    Artists page and feed still receive them unless ``include_archived`` is
    False.
    """
    conn = get_db()
    rows = conn.execute("SELECT * FROM artists ORDER BY name").fetchall()
    artists = [dict(r) for r in rows]
    if not include_archived:
        artists = [a for a in artists if not a.get("archived")]
    # SQLite's BINARY collation sorts case-sensitively (all-caps before all
    # lowercase) and scatters accented names by codepoint — sort naturally.
    artists.sort(key=lambda a: _artist_sort_key(a.get("name", "")))
    return artists


# Manual transliterations for letters with no NFKD decomposition.
_NON_DECOMPOSABLE = {
    "ø": "o",
    "ł": "l",
    "æ": "ae",
    "œ": "oe",
    "đ": "d",
    "ð": "d",
    "þ": "th",
    "ı": "i",
    "ŋ": "n",
}


def _artist_sort_key(name: str) -> str:
    """Natural sort key: case-insensitive, diacritics stripped.

    'aszewo' sorts with the A's, 'XYLØ' with the X's, 'hanna ögonsten'
    with the H's — instead of SQLite byte order (Zedd before aszewo).
    """
    import unicodedata
    folded = (name or "").casefold()
    decomposed = unicodedata.normalize("NFKD", folded)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return "".join(_NON_DECOMPOSABLE.get(c, c) for c in stripped)


def get_artist_by_id(artist_id: int) -> dict | None:
    """Look up an artist by internal row ID (explicit link target)."""
    conn = get_db()
    row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
    return dict(row) if row else None


def get_artist_by_mbid(mbid: str) -> dict | None:
    conn = get_db()
    row = conn.execute("SELECT * FROM artists WHERE mbid = ?", (mbid,)).fetchone()
    return dict(row) if row else None


def get_artist_by_itunes_id(itunes_artist_id: int) -> dict | None:
    """Look up an artist by their iTunes artist ID."""
    conn = get_db()
    row = conn.execute("SELECT * FROM artists WHERE itunes_artist_id = ?", (itunes_artist_id,)).fetchone()
    return dict(row) if row else None


def get_artist_by_soundcloud_permalink(permalink: str) -> dict | None:
    """Look up an artist by their SoundCloud permalink."""
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM artists WHERE soundcloud_permalink = ?", (permalink,)
    ).fetchone()
    return dict(row) if row else None


def get_artist_by_bandcamp_url(bandcamp_url: str) -> dict | None:
    """Look up an artist by their Bandcamp host (artist.bandcamp.com)."""
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM artists WHERE bandcamp_url = ?", (bandcamp_url,)
    ).fetchone()
    return dict(row) if row else None


def get_artist_by_deezer_id(deezer_id: int) -> dict | None:
    """Look up an artist by their numeric Deezer artist ID."""
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM artists WHERE deezer_id = ?", (int(deezer_id),)
    ).fetchone()
    return dict(row) if row else None


def get_artist_by_deezer_url(deezer_url: str) -> dict | None:
    """Look up an artist by their canonical Deezer artist URL."""
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM artists WHERE deezer_url = ?", (deezer_url,)
    ).fetchone()
    return dict(row) if row else None


def artist_confirmed_links(artist: dict) -> dict[str, str]:
    """Return the stored MusicBrainz-confirmed source values for an artist.

    The map keys are source names (``itunes``, ``soundcloud``, ``bandcamp``,
    ``deezer``) and values are the identifiers confirmed by artist URL
    relationships. Callers compare these with the artist's current fields so a
    manually changed or removed link is never shown as confirmed.
    """
    raw = (artist or {}).get("mb_confirmed_links")
    if isinstance(raw, dict):
        data = raw
    else:
        text = (raw or "").strip()
        if not text:
            return {}
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            return {}
    if not isinstance(data, dict):
        return {}
    return {
        str(key): str(value)
        for key, value in data.items()
        if value not in (None, "")
    }


def set_artist_mb_links(
    artist_id: int,
    updates: dict,
    confirmed_links: dict[str, str],
) -> dict | None:
    """Apply MB link backfill fields and store confirmation state.

    Each update is applied only when that field is still empty on the latest
    row, so an in-flight backfill can never overwrite a link the user just set.
    ``confirmed_links`` replaces the stored confirmation map with the values
    currently verified against the artist's MusicBrainz relations.
    """
    allowed = {
        "itunes_artist_id",
        "soundcloud_permalink",
        "bandcamp_url",
        "bandcamp_band_id",
        "deezer_id",
        "deezer_url",
    }
    for column in updates:
        if column not in allowed:
            raise ValueError(f"Unsupported artist link field: {column}")
    conn = get_db()
    current = conn.execute(
        "SELECT * FROM artists WHERE id = ?", (artist_id,)
    ).fetchone()
    if current is None:
        return None
    row = dict(current)
    empty_fields = {
        "itunes_artist_id": not row.get("itunes_artist_id"),
        "soundcloud_permalink": not str(row.get("soundcloud_permalink") or "").strip(),
        "bandcamp_url": not str(row.get("bandcamp_url") or "").strip(),
        "bandcamp_band_id": not str(row.get("bandcamp_band_id") or "").strip(),
        "deezer_id": not row.get("deezer_id"),
        "deezer_url": not str(row.get("deezer_url") or "").strip(),
    }
    assignments: list[str] = []
    params: list[object] = []
    for column, value in updates.items():
        if not empty_fields[column]:
            continue
        assignments.append(f"{column} = ?")
        params.append(value)
    clean_confirmed = {
        str(key): str(value)
        for key, value in (confirmed_links or {}).items()
        if str(key) in ("itunes", "soundcloud", "bandcamp", "deezer")
        and value not in (None, "")
    }
    assignments.append("mb_confirmed_links = ?")
    params.append(
        json.dumps(clean_confirmed, sort_keys=True) if clean_confirmed else ""
    )
    assignments.append("links_checked_at = ?")
    params.append(_now_iso())
    params.append(artist_id)
    conn.execute(
        f"UPDATE artists SET {', '.join(assignments)} WHERE id = ?",
        params,
    )
    _maybe_commit()
    row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
    return dict(row) if row else None


def link_artist(
    artist_id: int,
    mbid: str,
    itunes_artist_id: int | None,
    soundcloud_permalink: str | None = None,
    bandcamp_url: str | None = None,
    bandcamp_band_id: str | None = None,
    deezer_id: int | None = None,
    deezer_url: str | None = None,
) -> dict:
    """Link a supported external artist ID or URL to an artist."""
    conn = get_db()
    if mbid:
        current = conn.execute(
            "SELECT mbid FROM artists WHERE id = ?", (artist_id,)
        ).fetchone()
        if current is not None and (current["mbid"] or "") != mbid:
            # Confirmations were derived from the previous MusicBrainz artist.
            conn.execute(
                "UPDATE artists SET mb_confirmed_links = '', links_checked_at = '' "
                "WHERE id = ?",
                (artist_id,),
            )
        conn.execute(
            "UPDATE artists SET mbid = ? WHERE id = ?",
            (mbid, artist_id),
        )
    if itunes_artist_id:
        conn.execute(
            "UPDATE artists SET itunes_artist_id = ? WHERE id = ?",
            (itunes_artist_id, artist_id),
        )
    if soundcloud_permalink:
        conn.execute(
            "UPDATE artists SET soundcloud_permalink = ? WHERE id = ?",
            (soundcloud_permalink, artist_id),
        )
    if bandcamp_url:
        current = conn.execute(
            "SELECT bandcamp_url FROM artists WHERE id = ?", (artist_id,)
        ).fetchone()
        url_changed = current is None or (current["bandcamp_url"] or "") != bandcamp_url
        if bandcamp_band_id:
            conn.execute(
                "UPDATE artists SET bandcamp_url = ?, bandcamp_band_id = ? WHERE id = ?",
                (bandcamp_url, str(bandcamp_band_id), artist_id),
            )
        elif url_changed:
            # New profile without a resolved band id: clear the stale id so
            # tracklist lookups cannot hit the previous band.
            conn.execute(
                "UPDATE artists SET bandcamp_url = ?, bandcamp_band_id = NULL "
                "WHERE id = ?",
                (bandcamp_url, artist_id),
            )
        else:
            conn.execute(
                "UPDATE artists SET bandcamp_url = ? WHERE id = ?",
                (bandcamp_url, artist_id),
            )
    elif bandcamp_band_id:
        conn.execute(
            "UPDATE artists SET bandcamp_band_id = ? WHERE id = ?",
            (str(bandcamp_band_id), artist_id),
        )
    if deezer_id is not None or deezer_url:
        if deezer_url:
            conn.execute(
                "UPDATE artists SET deezer_id = ?, deezer_url = ? WHERE id = ?",
                (int(deezer_id) if deezer_id is not None else None, deezer_url, artist_id),
            )
        else:
            conn.execute(
                "UPDATE artists SET deezer_id = ? WHERE id = ?",
                (int(deezer_id), artist_id),
            )
    _maybe_commit()
    row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
    return dict(row)


def _drop_confirmed_links(conn, artist_id: int, keys: set[str]) -> None:
    """Remove source keys from an artist's stored MB confirmation map."""
    row = conn.execute(
        "SELECT mb_confirmed_links FROM artists WHERE id = ?", (artist_id,)
    ).fetchone()
    if row is None:
        return
    confirmed = artist_confirmed_links(dict(row))
    remaining = {key: value for key, value in confirmed.items() if key not in keys}
    conn.execute(
        "UPDATE artists SET mb_confirmed_links = ? WHERE id = ?",
        (json.dumps(remaining, sort_keys=True) if remaining else "", artist_id),
    )


def unlink_artist_itunes(artist_id: int) -> dict:
    """Remove iTunes ID from an artist entry and delete associated iTunes releases."""
    conn = get_db()
    # Delete all iTunes releases for this artist
    conn.execute(
        "DELETE FROM releases WHERE artist_id = ? AND source = 'itunes'",
        (artist_id,),
    )
    _drop_confirmed_links(conn, artist_id, {"itunes"})
    # Clear the iTunes ID
    conn.execute(
        "UPDATE artists SET itunes_artist_id = NULL WHERE id = ?",
        (artist_id,),
    )
    _maybe_commit()
    row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
    return dict(row)


def unlink_artist_mb(artist_id: int) -> dict:
    """Remove MusicBrainz ID from an artist entry and delete associated MB releases."""
    conn = get_db()
    # Delete all MusicBrainz releases for this artist
    conn.execute(
        "DELETE FROM releases WHERE artist_id = ? AND source = 'musicbrainz'",
        (artist_id,),
    )
    # Clear the MB ID and everything confirmed from its URL relationships
    conn.execute(
        "UPDATE artists SET mbid = NULL, mb_confirmed_links = '', "
        "links_checked_at = '' WHERE id = ?",
        (artist_id,),
    )
    _maybe_commit()
    row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
    return dict(row)


def unlink_artist_soundcloud(artist_id: int) -> dict:
    """Remove SoundCloud permalink from an artist entry and delete associated SC releases."""
    conn = get_db()
    conn.execute(
        "DELETE FROM releases WHERE artist_id = ? AND source = 'soundcloud'",
        (artist_id,),
    )
    _drop_confirmed_links(conn, artist_id, {"soundcloud"})
    conn.execute(
        "UPDATE artists SET soundcloud_permalink = NULL WHERE id = ?",
        (artist_id,),
    )
    _maybe_commit()
    row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
    return dict(row)


def unlink_artist_bandcamp(artist_id: int) -> dict:
    """Remove Bandcamp IDs from an artist entry and delete its BC releases."""
    conn = get_db()
    conn.execute(
        "DELETE FROM releases WHERE artist_id = ? AND source = 'bandcamp'",
        (artist_id,),
    )
    _drop_confirmed_links(conn, artist_id, {"bandcamp"})
    conn.execute(
        "UPDATE artists SET bandcamp_url = NULL, bandcamp_band_id = NULL "
        "WHERE id = ?",
        (artist_id,),
    )
    _maybe_commit()
    row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
    return dict(row)


def unlink_artist_deezer(artist_id: int) -> dict:
    """Remove Deezer artist identifiers and delete Deezer releases."""
    conn = get_db()
    conn.execute(
        "DELETE FROM releases WHERE artist_id = ? AND source = 'deezer'",
        (artist_id,),
    )
    _drop_confirmed_links(conn, artist_id, {"deezer"})
    conn.execute(
        "UPDATE artists SET deezer_id = NULL, deezer_url = NULL WHERE id = ?",
        (artist_id,),
    )
    _maybe_commit()
    row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
    return dict(row)


def get_artist_bandcamp_item_ids(artist_id: int) -> set[str]:
    """Item ids already stored for an artist's Bandcamp source.

    Lets a scan skip per-release detail requests for releases it already has.
    """
    conn = get_db()
    rows = conn.execute(
        "SELECT bandcamp_item_id FROM releases "
        "WHERE artist_id = ? AND source = 'bandcamp' AND bandcamp_item_id IS NOT NULL",
        (artist_id,),
    ).fetchall()
    return {str(r["bandcamp_item_id"]) for r in rows if r["bandcamp_item_id"]}


def set_artist_bandcamp_band_id(artist_id: int, bandcamp_band_id: str) -> None:
    """Persist a resolved Bandcamp band id (tracklists need the numeric id)."""
    conn = get_db()
    conn.execute(
        "UPDATE artists SET bandcamp_band_id = ? WHERE id = ?",
        (str(bandcamp_band_id), artist_id),
    )
    _maybe_commit()


def update_artist_disambiguation(artist_id: int, disambiguation: str) -> dict | None:
    """Set a tracked artist's note from the UI.

    Marked ``manual`` even when cleared: an intentional blank must stay blank
    and never be refilled by the automatic note backfill.
    """
    conn = get_db()
    conn.execute(
        "UPDATE artists SET disambiguation = ?, note_source = 'manual' WHERE id = ?",
        ((disambiguation or "").strip()[:200], artist_id),
    )
    _maybe_commit()
    row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
    return dict(row) if row else None


def get_artists_missing_note() -> list[dict]:
    """Artists whose note is blank and has never been set or auto-filled."""
    return [
        a for a in get_all_artists()
        if not (a.get("disambiguation") or "").strip()
        and not (a.get("note_source") or "").strip()
    ]


def set_artist_auto_note(artist_id: int, disambiguation: str, source: str) -> dict | None:
    """Fill a blank, untouched note from an automatic provider.

    Guarded in SQL so a concurrent manual edit (or any existing note) always
    wins. Returns the updated artist, or None when the row is not eligible.
    """
    note = (disambiguation or "").strip()[:200]
    source = (source or "").strip().lower()
    if not note or not source or source == "manual":
        return None
    conn = get_db()
    cursor = conn.execute(
        "UPDATE artists SET disambiguation = ?, note_source = ?, note_checked_at = ? "
        "WHERE id = ? "
        "AND TRIM(COALESCE(disambiguation, '')) = '' "
        "AND COALESCE(note_source, '') = ''",
        (note, source, _now_iso(), artist_id),
    )
    _maybe_commit()
    if cursor.rowcount == 0:
        return None
    row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
    return dict(row) if row else None


def mark_artist_note_checked(artist_id: int) -> None:
    """Record that a note backfill attempt ran for this artist."""
    conn = get_db()
    conn.execute(
        "UPDATE artists SET note_checked_at = ? WHERE id = ?",
        (_now_iso(), artist_id),
    )
    _maybe_commit()


def set_artist_archived(artist_id: int, archived: bool) -> dict | None:
    """Archive an artist (skip in full scans) or restore them to scans."""
    conn = get_db()
    conn.execute(
        "UPDATE artists SET archived = ? WHERE id = ?",
        (1 if archived else 0, artist_id),
    )
    _maybe_commit()
    row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
    return dict(row) if row else None


def set_artist_favorite(artist_id: int, favorite: bool) -> dict | None:
    """Star/unstar an artist (priority group checked first)."""
    conn = get_db()
    conn.execute(
        "UPDATE artists SET favorite = ? WHERE id = ?",
        (1 if favorite else 0, artist_id),
    )
    _maybe_commit()
    row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
    return dict(row) if row else None


# --- Releases ---

def _track_titles_json(track_titles: list[str] | None) -> str:
    """JSON-encode a tracklist, dropping blanks; "" when there is none."""
    titles = [str(t).strip() for t in (track_titles or []) if str(t).strip()]
    return json.dumps(titles) if titles else ""


def _track_count_value(value) -> int | None:
    """Positive integer track count, or None when missing/unknown."""
    try:
        count = int(value)
    except (TypeError, ValueError):
        return None
    return count if count > 0 else None


def add_release(
    mbid: str,
    artist_id: int,
    title: str,
    release_type: str,
    release_date: str,
    notified: int = 0,
    mb_url: str = "",
    source: str = "musicbrainz",
    itunes_collection_id: str | None = None,
    artwork_url: str = "",
    credits: str = "",
    soundcloud_track_id: str | None = None,
    soundcloud_playlist_id: str | None = None,
    bandcamp_item_id: str | None = None,
    bandcamp_item_type: str | None = None,
    deezer_album_id: int | None = None,
    return_id: bool = False,
    track_titles: list[str] | None = None,
    track_count: int | None = None,
) -> bool | int:
    """Insert a release, or update release_date if it already exists.
    
    Returns True if inserted or updated, False if unchanged. With
    ``return_id=True``, returns the row id for inserts/updates instead, so the
    caller can check whether dedup left that exact row visible.
    Updates ensure bootleg/unofficial dates get replaced with official dates
    on the next sync.

    credits: JSON string of credited artists (from MusicBrainz artist-credit).
    Existing rows are silently backfilled when credit data arrives or changes —
    this does NOT count as a new release. Missing/changed mb_url is backfilled
    the same way, so rows imported before a source stored URLs still get a
    working link on the next sync.

    track_titles: album/EP tracklist used by duplicate detection. Backfilled
    silently when supplied; an empty fetch never clears an existing list.

    track_count: the source's total track count (e.g. iTunes trackCount), or
    inferred from ``track_titles``. Used to show Tracklist on multi-track
    Singles; backfilled silently when supplied, never cleared.
    """
    conn = get_db()
    # For non-MB releases, use their own ID as uniqueness key
    if source == "itunes":
        unique_key = itunes_collection_id or mbid
    elif source == "soundcloud":
        unique_key = soundcloud_playlist_id or soundcloud_track_id or mbid
    elif source == "bandcamp":
        unique_key = bandcamp_item_id or mbid
    elif source == "deezer":
        unique_key = str(deezer_album_id) if deezer_album_id else mbid
    else:
        unique_key = mbid

    track_titles_json = _track_titles_json(track_titles)
    effective_track_count = _track_count_value(track_count)
    if effective_track_count is None and track_titles_json:
        try:
            stored_titles = json.loads(track_titles_json)
        except ValueError:
            stored_titles = []
        if isinstance(stored_titles, list) and stored_titles:
            effective_track_count = len(stored_titles)

    # Build the uniqueness query based on available identifiers
    existing_select = (
        "SELECT id, release_date, credits, mb_url, track_titles, track_count "
        "FROM releases "
    )
    if source == "deezer" and deezer_album_id:
        existing = conn.execute(
            existing_select + "WHERE artist_id = ? AND deezer_album_id = ?",
            (artist_id, deezer_album_id),
        ).fetchone()
    elif soundcloud_playlist_id:
        existing = conn.execute(
            existing_select + "WHERE artist_id = ? AND soundcloud_playlist_id = ?",
            (artist_id, soundcloud_playlist_id),
        ).fetchone()
    elif soundcloud_track_id:
        existing = conn.execute(
            existing_select + "WHERE artist_id = ? AND soundcloud_track_id = ?",
            (artist_id, soundcloud_track_id),
        ).fetchone()
    elif bandcamp_item_id:
        existing = conn.execute(
            existing_select + "WHERE artist_id = ? AND bandcamp_item_id = ?",
            (artist_id, bandcamp_item_id),
        ).fetchone()
    elif itunes_collection_id:
        existing = conn.execute(
            existing_select
            + "WHERE artist_id = ? AND source = 'itunes' "
            "AND (mbid = ? OR itunes_collection_id = ?)",
            (artist_id, unique_key, unique_key),
        ).fetchone()
    else:
        existing = conn.execute(
            existing_select + "WHERE artist_id = ? AND mbid = ?",
            (artist_id, unique_key),
        ).fetchone()

    if existing:
        changed = False
        # Update release_date if it differs (e.g., bootleg date -> official date)
        if existing["release_date"] != release_date:
            conn.execute(
                "UPDATE releases SET release_date = ? WHERE id = ?",
                (release_date, existing["id"]),
            )
            changed = True
        # Silently backfill credits when they arrive/changed (not counted as new)
        if credits and existing["credits"] != credits:
            conn.execute(
                "UPDATE releases SET credits = ? WHERE id = ?",
                (credits, existing["id"]),
            )
        # Backfill/refresh mb_url when missing or changed (not counted as new).
        # Rows imported before source URLs were stored (e.g. SoundCloud tracks)
        # get their real permalink URL on the next sync.
        if mb_url and existing["mb_url"] != mb_url:
            conn.execute(
                "UPDATE releases SET mb_url = ? WHERE id = ?",
                (mb_url, existing["id"]),
            )
        # Store/refresh the tracklist when the source supplied one. This is
        # a silent backfill like credits, not a new-release change.
        if track_titles_json and existing["track_titles"] != track_titles_json:
            conn.execute(
                "UPDATE releases SET track_titles = ? WHERE id = ?",
                (track_titles_json, existing["id"]),
            )
        if (effective_track_count
                and existing["track_count"] != effective_track_count):
            conn.execute(
                "UPDATE releases SET track_count = ? WHERE id = ?",
                (effective_track_count, existing["id"]),
            )
        _maybe_commit()
        if return_id and changed:
            return existing["id"]
        return changed  # True only for inserts / date updates

    cursor = conn.execute(
        """INSERT INTO releases
           (mbid, artist_id, source, title, release_type, release_date, first_seen_at, notified, mb_url, itunes_collection_id, artwork_url, credits, soundcloud_track_id, soundcloud_playlist_id, bandcamp_item_id, bandcamp_item_type, deezer_album_id, track_titles, track_count)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (unique_key, artist_id, source, title, release_type, release_date, _now_iso(), notified, mb_url, itunes_collection_id, artwork_url, credits, soundcloud_track_id, soundcloud_playlist_id, bandcamp_item_id, bandcamp_item_type, deezer_album_id, track_titles_json, effective_track_count),
    )
    _maybe_commit()
    return cursor.lastrowid if return_id else True


def _escape_like(value: str) -> str:
    """Escape LIKE wildcards so a user's search text matches literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _normalize_hidden_reason_filter(value: str) -> str:
    """Validate the hidden_reason filter; 'unknown' covers legacy/blank rows."""
    reason = (value or "").strip()
    if reason == "unknown":
        return reason
    if reason in (
        HIDE_REASON_MANUAL,
        HIDE_REASON_DEDUP_TITLE,
        HIDE_REASON_DEDUP_TRACK,
    ):
        return reason
    return ""


# Unseen releases dated within this many days (or in the future) count as
# fresh finds; anything older is treated as backfilled catalogue.
UNSEEN_RECENT_DAYS = 30


def _unseen_bucket_clause(unseen_bucket: str) -> tuple[str, list]:
    """SQL fragment splitting unseen rows into recent releases vs catalogue."""
    bucket = (unseen_bucket or "").strip().lower()
    if bucket not in ("recent", "catalogue"):
        return "", []
    cutoff = (date.today() - timedelta(days=UNSEEN_RECENT_DAYS)).isoformat()
    if bucket == "recent":
        return "r.release_date >= ?", [cutoff]
    return (
        "(r.release_date IS NULL OR r.release_date = '' OR r.release_date < ?)",
        [cutoff],
    )


def _release_filters(
    artist_id: int | None = None,
    release_type: list[str] | None = None,
    unseen_only: bool = False,
    include_hidden: bool = False,
    hidden_only: bool = False,
    hidden_reason: str = "",
    q: str = "",
    when: str = "",
    source: str = "",
    unseen_bucket: str = "",
    favorites_only: bool = False,
    date_from: str = "",
    date_to: str = "",
) -> tuple[str, list]:
    """Build the shared WHERE clause + params for release queries.

    Used by get_releases() (page fetch) and count_releases() so the feed
    total and its rows can never disagree about which releases match.
    """
    where: list[str] = []
    params: list = []

    reason_filter = _normalize_hidden_reason_filter(hidden_reason)
    if hidden_only or reason_filter:
        where.append("r.is_visible = 0")
    elif not include_hidden:
        where.append("r.is_visible = 1")
    if reason_filter == "unknown":
        where.append("(r.hidden_reason IS NULL OR r.hidden_reason = '')")
    elif reason_filter:
        where.append("r.hidden_reason = ?")
        params.append(reason_filter)
    if artist_id is not None:
        where.append("r.artist_id = ?")
        params.append(artist_id)
    if favorites_only:
        where.append("a.favorite = 1")
    if release_type:
        placeholders = ", ".join("?" for _ in release_type)
        where.append(f"r.release_type IN ({placeholders})")
        params.extend(release_type)
    if unseen_only:
        where.append("r.notified = 0")
        bucket_clause, bucket_params = _unseen_bucket_clause(unseen_bucket)
        if bucket_clause:
            where.append(bucket_clause)
            params.extend(bucket_params)
    src = (source or "").strip().lower()
    if src:
        where.append("r.source = ?")
        params.append(src)
    query = (q or "").strip()
    if query:
        needle = f"%{_escape_like(query.lower())}%"
        where.append(
            "(MRT_LOWER(r.title) LIKE ? ESCAPE '\\' OR MRT_LOWER(a.name) LIKE ? ESCAPE '\\')"
        )
        params.extend([needle, needle])
    today = date.today().isoformat()
    if when == "upcoming":
        where.append("r.release_date >= ?")
        params.append(today)
    elif when == "month":
        where.append("substr(r.release_date, 1, 7) = ?")
        params.append(today[:7])
    # Inclusive date range for the feed/assistant. Release dates may be
    # partial (YYYY or YYYY-MM), so normalise them to YYYY-MM-DD for comparison.
    start = (date_from or "").strip()
    end = (date_to or "").strip()
    if start:
        where.append(f"r.release_date != '' AND {_RELEASE_DATE_SORT} >= ?")
        params.append(start)
    if end:
        where.append(f"r.release_date != '' AND {_RELEASE_DATE_SORT} <= ?")
        params.append(end)

    clause = (" WHERE " + " AND ".join(where)) if where else ""
    return clause, params


# Normalised release date used for chronological ordering and date-range
# filtering. Partial dates sort at the start of their period.
_RELEASE_DATE_SORT = (
    "CASE length(r.release_date)"
    " WHEN 4 THEN r.release_date || '-01-01'"
    " WHEN 7 THEN r.release_date || '-01'"
    " ELSE COALESCE(r.release_date, '') END"
)


# Feed ordering. The default "date" ordering is newest-first in both timeline
# sections: upcoming releases appear above the Today divider with the latest
# dates first, then today and past releases newest-first. Each mode has a total
# order (id tiebreaker) so keyset cursors stay unambiguous.
_DATE_PHASE = "(CASE WHEN r.release_date > ? THEN 0 ELSE 1 END)"
_DATE_ORDER = (
    " ORDER BY " + _DATE_PHASE + " ASC,"
    " CASE WHEN r.release_date > ? THEN r.release_date END DESC,"
    " CASE WHEN r.release_date <= ? THEN r.release_date END DESC,"
    " r.first_seen_at DESC, r.id DESC"
)
_RELEASE_ORDER = _DATE_ORDER  # legacy alias


def _legacy_cursor(parts: list[str], today: str) -> list[str] | None:
    """Accept the old date cursor ("release_date|first_seen|id") too."""
    if len(parts) != 3:
        return None
    date_value, time_value, raw_id = parts
    phase = "1" if date_value <= today else "0"
    return ["date", phase, date_value, time_value, raw_id]


def _resolve_survivors(conn: sqlite3.Connection, rows: list[dict]) -> None:
    """Attach the final visible survivor to hidden rows in place.

    A hidden row's ``duplicate_of`` can itself point at a hidden row (e.g. a
    SoundCloud album track whose owning album lost the duplicate-title contest
    to a MusicBrainz copy). Walk the chain until a visible row is reached so
    the Hidden view can link straight to the copy that is actually in the feed.
    """
    hidden_ids = [
        row["id"]
        for row in rows
        if row.get("is_visible") == 0 and row.get("duplicate_of")
    ]
    for row in rows:
        if row.get("is_visible") == 0:
            row.setdefault("survivor_id", None)
            row.setdefault("survivor_title", None)
            row.setdefault("survivor_source", None)
            row.setdefault("survivor_release_type", None)
            row.setdefault("survivor_release_date", None)
    if not hidden_ids:
        return

    survivors: dict[int, dict] = {}
    for start in range(0, len(hidden_ids), 400):
        chunk = hidden_ids[start:start + 400]
        placeholders = ", ".join("?" for _ in chunk)
        query = f"""
            WITH RECURSIVE chain(start_id, node_id, depth) AS (
                SELECT id, duplicate_of, 1
                FROM releases
                WHERE id IN ({placeholders}) AND duplicate_of IS NOT NULL
                UNION ALL
                SELECT chain.start_id, r.duplicate_of, chain.depth + 1
                FROM chain
                JOIN releases r ON r.id = chain.node_id
                WHERE r.is_visible = 0
                  AND r.duplicate_of IS NOT NULL
                  AND chain.depth < 25
            )
            SELECT chain.start_id, chain.depth,
                   s.id AS survivor_id, s.title AS survivor_title,
                   s.source AS survivor_source,
                   s.release_type AS survivor_release_type,
                   s.release_date AS survivor_release_date
            FROM chain
            JOIN releases s ON s.id = chain.node_id
            WHERE s.is_visible = 1
            ORDER BY chain.start_id, chain.depth ASC
        """
        for res in conn.execute(query, chunk).fetchall():
            start_id = res["start_id"]
            if start_id not in survivors:
                survivors[start_id] = dict(res)

    for row in rows:
        if row.get("is_visible") != 0:
            continue
        found = survivors.get(row["id"])
        if found:
            row["survivor_id"] = found["survivor_id"]
            row["survivor_title"] = found["survivor_title"]
            row["survivor_source"] = found["survivor_source"]
            row["survivor_release_type"] = found["survivor_release_type"]
            row["survivor_release_date"] = found["survivor_release_date"]


def get_releases(
    artist_id: int | None = None,
    release_type: list[str] | None = None,
    unseen_only: bool = False,
    include_hidden: bool = False,
    hidden_only: bool = False,
    hidden_reason: str = "",
    limit: int | None = None,
    cursor: list[str] | None = None,
    sort: str = "date",
    q: str = "",
    when: str = "",
    source: str = "",
    unseen_bucket: str = "",
    favorites_only: bool = False,
    date_from: str = "",
    date_to: str = "",
    offset: int = 0,
) -> list[dict]:
    """Fetch releases for the feed.

    ``limit``/``cursor`` drive feed pagination. The cursor is the sort key of
    the last row already shown, so hiding or marking a visible card can't make
    the next page skip a release. Without ``limit`` every matching row is
    returned (internal callers).
    """
    conn = get_db()
    clause, params = _release_filters(
        artist_id=artist_id,
        release_type=release_type,
        unseen_only=unseen_only,
        include_hidden=include_hidden,
        hidden_only=hidden_only,
        hidden_reason=hidden_reason,
        q=q,
        when=when,
        source=source,
        unseen_bucket=unseen_bucket,
        favorites_only=favorites_only,
        date_from=date_from,
        date_to=date_to,
    )

    if sort not in ("date", "recent", "artist", "oldest", "newest"):
        sort = "date"
    # The Python-lowercased artist key is only needed for artist sort/cursors;
    # omitting it for date/recent feeds avoids running it for every row.
    artist_sort_sql = (
        "MRT_LOWER(a.name) as artist_sort_key, " if sort == "artist" else ""
    )
    query = (
        "SELECT r.*, a.name as artist_name, " + artist_sort_sql +
        "a.mbid as artist_mbid, "
        "a.soundcloud_permalink as artist_soundcloud_permalink, "
        "a.bandcamp_url as artist_bandcamp_url, "
        "d.title as duplicate_title, "
        "d.release_type as duplicate_release_type, "
        "d.release_date as duplicate_release_date, "
        "d.source as duplicate_source, "
        "d.is_visible as duplicate_is_visible "
        "FROM releases r JOIN artists a ON r.artist_id = a.id "
        "LEFT JOIN releases d ON d.id = r.duplicate_of" + clause
    )

    today = date.today().isoformat()
    if cursor and cursor[0] not in ("date", "recent", "artist"):
        cursor = _legacy_cursor(cursor, today)

    if sort == "newest":
        # Undated rows go last so the top results are real releases.
        query += (
            " ORDER BY CASE WHEN COALESCE(r.release_date, '') = '' THEN 1 ELSE 0 END ASC, "
            + _RELEASE_DATE_SORT + " DESC, r.id DESC"
        )
    elif sort == "oldest":
        query += " ORDER BY " + _RELEASE_DATE_SORT + " ASC, r.id ASC"
    elif sort == "recent":
        if cursor and len(cursor) >= 3 and cursor[0] == "recent":
            c_time, c_id = cursor[1], int(cursor[2])
            query += (
                " AND (r.first_seen_at < ?"
                " OR (r.first_seen_at = ? AND r.id < ?))"
            )
            params.extend([c_time, c_time, c_id])
        query += " ORDER BY r.first_seen_at DESC, r.id DESC"
    elif sort == "artist":
        if cursor and len(cursor) >= 4 and cursor[0] == "artist":
            c_name, c_date, c_id = cursor[1], cursor[2], int(cursor[3])
            query += (
                " AND (MRT_LOWER(a.name) > ?"
                " OR (MRT_LOWER(a.name) = ? AND (r.release_date < ?"
                " OR (r.release_date = ? AND r.id < ?))))"
            )
            params.extend([c_name, c_name, c_date, c_date, c_id])
        query += " ORDER BY MRT_LOWER(a.name) ASC, r.release_date DESC, r.id DESC"
    else:
        if cursor and len(cursor) >= 5 and cursor[0] == "date":
            c_phase = cursor[1]
            c_date, c_time, c_id = cursor[2], cursor[3], int(cursor[4])
            tail = (
                "r.release_date = ? AND (r.first_seen_at < ?"
                " OR (r.first_seen_at = ? AND r.id < ?))"
            )
            if c_phase == "0":
                query += (
                    f" AND ({_DATE_PHASE} > 0 OR ({_DATE_PHASE} = 0 AND"
                    f" (r.release_date < ? OR ({tail}))))"
                )
                params.extend([
                    today, today, c_date, c_date, c_time, c_time, c_id,
                ])
            else:
                query += (
                    f" AND ({_DATE_PHASE} = 1 AND"
                    f" (r.release_date < ? OR ({tail})))"
                )
                params.extend([today, c_date, c_date, c_time, c_time, c_id])
        query += _DATE_ORDER
        params.extend([today, today, today])

    if limit is not None:
        query += " LIMIT ?"
        params.append(int(limit))
        if offset:
            query += " OFFSET ?"
            params.append(int(offset))

    rows = conn.execute(query, params).fetchall()
    results = [dict(r) for r in rows]
    if any(row.get("is_visible") == 0 for row in results):
        _resolve_survivors(conn, results)
    return results


# Visual-only cross-artist collaboration grouping. This never changes release
# rows, visibility or dedup state: it only folds copies that already survive
# the per-artist dedup pass into one feed card when they represent the same
# release under two or more tracked artists.
_COLLAB_TITLE_SUFFIX_RE = re.compile(r"\s*-\s*(?:single|ep)\s*$", re.IGNORECASE)
_COLLAB_MEMBER_FIELDS = (
    "id", "artist_id", "artist_name", "source", "mbid", "title",
    "release_type", "release_date", "notified", "is_visible", "mb_url",
    "artwork_url", "credits", "itunes_collection_id", "soundcloud_track_id",
    "soundcloud_playlist_id", "bandcamp_item_id", "bandcamp_item_type",
    "deezer_album_id", "track_count", "artist_bandcamp_url",
    "artist_soundcloud_permalink", "mb_submission_opened_at",
    "mb_submission_submitted_at", "mb_submission_release_mbid",
)


def _collab_title_key(title: str) -> str:
    text = re.sub(r"\s+", " ", (title or "").strip()).lower()
    return _COLLAB_TITLE_SUFFIX_RE.sub("", text).strip()


def _collab_strong_key(row: dict) -> str:
    """Canonical source-qualified ID shared by copies of one release."""
    source = (row.get("source") or "").strip().lower()
    mbid = str(row.get("mbid") or "").strip()
    if source == "musicbrainz":
        return f"musicbrainz:{mbid.lower()}" if mbid else ""
    if source == "itunes":
        ident = row.get("itunes_collection_id") or mbid
        return f"itunes:{ident}" if ident else ""
    if source == "deezer":
        ident = row.get("deezer_album_id") or mbid
        return f"deezer:{ident}" if ident else ""
    if source == "soundcloud":
        playlist = row.get("soundcloud_playlist_id")
        track = row.get("soundcloud_track_id")
        if playlist:
            return f"soundcloud:playlist:{playlist}"
        if track:
            return f"soundcloud:track:{track}"
        return f"soundcloud:{mbid}" if mbid else ""
    if source == "bandcamp":
        ident = row.get("bandcamp_item_id") or mbid
        kind = (row.get("bandcamp_item_type") or "").strip().lower()
        return f"bandcamp:{kind}:{ident}" if ident else ""
    return ""


def _collab_member_summary(row: dict, suppressed: bool = False) -> dict:
    summary = {field: row.get(field) for field in _COLLAB_MEMBER_FIELDS}
    summary["collab_suppressed"] = suppressed
    return summary


def _collab_credit_refs(raw) -> list[tuple[str, str]]:
    """Parse a stored credits JSON value into ordered (name, mbid) pairs."""
    if not raw:
        return []
    data = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            return []
    if not isinstance(data, list):
        return []
    refs: list[tuple[str, str]] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip().lower()
        mbid = str(entry.get("mbid") or "").strip().lower()
        if name or mbid:
            refs.append((name, mbid))
    return refs


def _collab_artist_order(members: list[dict]) -> list:
    """Return unique artist IDs ordered like the source release credits.

    MusicBrainz credits keep the source credit order of the other artists on
    each row, so rows for three or more co-artists provide pairwise ordering
    constraints that a topological sort resolves. With only two artists (or
    missing credits) there are no pairwise constraints, so fall back to the
    earliest-stored copy first; that matches the usual source order and stays
    stable across feed sort modes.
    """
    artists: dict = {}
    for row in members:
        aid = row.get("artist_id")
        if aid is None:
            continue
        info = artists.setdefault(aid, {
            "names": set(),
            "mbids": set(),
            "first_seen": "",
            "min_id": row.get("id") or 0,
        })
        name = (row.get("artist_name") or "").strip().lower()
        if name:
            info["names"].add(name)
        mbid = (row.get("artist_mbid") or "").strip().lower()
        if mbid:
            info["mbids"].add(mbid)
        seen = row.get("first_seen_at") or ""
        if seen and (not info["first_seen"] or seen < info["first_seen"]):
            info["first_seen"] = seen
        row_id = row.get("id") or 0
        if row_id and (not info["min_id"] or row_id < info["min_id"]):
            info["min_id"] = row_id

    if len(artists) < 2:
        return list(artists)

    name_to_aid: dict[str, object] = {}
    mbid_to_aid: dict[str, object] = {}
    for aid, info in artists.items():
        for name in info["names"]:
            name_to_aid.setdefault(name, aid)
        for mbid in info["mbids"]:
            mbid_to_aid.setdefault(mbid, aid)

    # Directed edges a -> b mean a is credited before b in the source.
    edges: dict = {aid: set() for aid in artists}
    for row in members:
        own = row.get("artist_id")
        ordered: list = []
        for name, mbid in _collab_credit_refs(row.get("credits")):
            aid = mbid_to_aid.get(mbid) if mbid else None
            if aid is None and name:
                aid = name_to_aid.get(name)
            if aid is None or aid == own or aid in ordered:
                continue
            ordered.append(aid)
        for left, right in zip(ordered, ordered[1:]):
            edges[left].add(right)

    indegree = {aid: 0 for aid in artists}
    for outs in edges.values():
        for other in outs:
            if other in indegree:
                indegree[other] += 1

    def sort_key(aid):
        info = artists[aid]
        seen = info["first_seen"]
        return (1, "", info["min_id"], aid) if not seen else (
            0, seen, info["min_id"], aid
        )

    remaining = set(artists)
    order: list = []
    while remaining:
        available = [aid for aid in remaining if indegree[aid] == 0]
        # Cycles shouldn't occur with consistent credit rows, but if one does
        # keep every artist and break it at the most stable fallback node.
        aid = min(available or remaining, key=sort_key)
        order.append(aid)
        remaining.remove(aid)
        for other in edges[aid]:
            if other in remaining:
                indegree[other] = max(0, indegree[other] - 1)
    return order


def group_collaboration_releases(rows: list[dict]) -> list[dict]:
    """Fold cross-artist collaboration copies into one visual feed card.

    ``rows`` must already be in the requested feed sort order. Copies are
    linked by a source-qualified canonical ID (same MusicBrainz release group,
    iTunes collection, Deezer album, SoundCloud playlist/track, Bandcamp item)
    or, for cross-source copies without a shared ID, by identical normalized
    title + release date + release type when the sources do not conflict.
    Groups containing only one artist are left untouched.

    Within a folded group the configured source priority picks the displayed
    source: copies from the highest-priority source(s) supply the card's
    metadata/source links, while lower-priority copies stay in
    ``collab_members`` marked ``collab_suppressed`` so artist names, unseen
    state and hide/seen actions still cover every row. Members are ordered to
    follow the source release's artist-credit order where recoverable. The
    representative is the first non-suppressed member in feed order. The
    database state is never modified; every row remains stored and visible
    exactly as before.
    """
    if not rows:
        return []

    parent = {row["id"]: row["id"] for row in rows}

    def find(ident: int) -> int:
        root = ident
        while parent[root] != root:
            root = parent[root]
        while parent[ident] != ident:
            nxt = parent[ident]
            parent[ident] = root
            ident = nxt
        return root

    def union(a: int, b: int) -> None:
        root_a, root_b = find(a), find(b)
        if root_a != root_b:
            parent[root_b] = root_a

    strong_first: dict[str, int] = {}
    for row in rows:
        key = _collab_strong_key(row)
        if not key:
            continue
        if key in strong_first:
            union(strong_first[key], row["id"])
        else:
            strong_first[key] = row["id"]

    # Cross-source fallback (e.g. a MusicBrainz copy under one artist and a
    # Deezer copy under the co-artist). This also folds extra-platform copies
    # into an existing strong-key group so a release displays as one card;
    # source priority later decides which copy represents it. Requiring the
    # exact normalized title, release date and type keeps same-named separate
    # singles apart; refusing to merge when two groups share a source also
    # keeps distinct releases from the same platform apart.
    buckets: dict[tuple[str, str, str], list[dict]] = {}
    for row in rows:
        title_key = _collab_title_key(row.get("title") or "")
        release_date = (row.get("release_date") or "").strip()
        release_type = (row.get("release_type") or "").strip().lower()
        source = (row.get("source") or "").strip().lower()
        if not title_key or not release_date or not release_type or not source:
            continue
        buckets.setdefault((title_key, release_date, release_type), []).append(row)

    for bucket in buckets.values():
        roots: dict[int, set[str]] = {}
        for row in bucket:
            root = find(row["id"])
            roots.setdefault(root, set()).add(
                (row.get("source") or "").strip().lower()
            )
        if len(roots) < 2:
            continue
        seen_sources: set[str] = set()
        conflict = False
        for sources in roots.values():
            if seen_sources & sources:
                conflict = True
                break
            seen_sources |= sources
        if conflict:
            continue
        root_list = list(roots)
        for other in root_list[1:]:
            union(root_list[0], other)

    groups: dict[int, list[dict]] = {}
    for row in rows:
        groups.setdefault(find(row["id"]), []).append(row)

    # Plan each folded group: pick its display representative from the
    # highest-priority source(s) present, in existing feed order.
    display_plan: dict[int, tuple[int, list[dict], set[int]]] = {}
    for root, members in groups.items():
        if len({member.get("artist_id") for member in members}) < 2:
            continue
        best_rank = min(
            source_priority(member.get("source") or "") for member in members
        )
        primary_ids = {
            member["id"] for member in members
            if source_priority(member.get("source") or "") == best_rank
        }
        representative = next(
            member for member in members if member["id"] in primary_ids
        )
        suppressed_ids = {
            member["id"] for member in members if member["id"] not in primary_ids
        }
        display_plan[root] = (representative["id"], members, suppressed_ids)

    output: list[dict] = []
    for row in rows:
        root = find(row["id"])
        plan = display_plan.get(root)
        if plan is None:
            # Single-artist group (or no group): keep every row as-is.
            output.append(row)
            continue
        representative_id, members, suppressed_ids = plan
        if row["id"] != representative_id:
            continue
        artist_rank = {
            aid: idx for idx, aid in enumerate(_collab_artist_order(members))
        }
        member_rows = [
            (artist_rank.get(member.get("artist_id"), len(artist_rank)), idx,
             _collab_member_summary(
                 member, suppressed=member["id"] in suppressed_ids
             ))
            for idx, member in enumerate(members)
        ]
        member_rows.sort(key=lambda item: (item[0], item[1]))
        representative = dict(row)
        representative["collab_members"] = [
            summary for _, _, summary in member_rows
        ]
        output.append(representative)
    return output


# Feed requests regroup the full filtered set on every page/filter toggle so
# collaboration copies split across page boundaries still fold together. The
# result only depends on the filter/sort plus DB state, so keep a few recent
# grouped feeds keyed by (state stamp, sort, filters). Cache entries are
# invalidated immediately by any feed-relevant write via _db_state_stamp().
_FEED_GROUP_CACHE_MAX = 4
_feed_group_cache: "OrderedDict[tuple, tuple[list[dict], int]]" = OrderedDict()


def get_grouped_releases(
    sort: str = "date", **filters
) -> tuple[list[dict], int]:
    """Return ``(grouped_rows, total)`` for the feed, with an LRU cache.

    The returned row dicts are shared with the cache: callers must copy any
    row they mutate before annotating or stripping fields.
    """
    if sort not in ("date", "recent", "artist", "oldest", "newest"):
        sort = "date"
    key_parts = []
    for name in sorted(filters):
        value = filters[name]
        if isinstance(value, list):
            value = tuple(value)
        key_parts.append((name, value))
    cache_key = (_db_state_stamp(), sort, tuple(key_parts))
    cached = _feed_group_cache.get(cache_key)
    if cached is not None:
        _feed_group_cache.move_to_end(cache_key)
        return cached

    rows = get_releases(sort=sort, **filters)
    grouped = group_collaboration_releases(rows)
    result = (grouped, len(grouped))
    _feed_group_cache[cache_key] = result
    while len(_feed_group_cache) > _FEED_GROUP_CACHE_MAX:
        _feed_group_cache.popitem(last=False)
    return result


def get_visible_release_ids(
    release_ids: list[int],
    unseen_only: bool = False,
) -> set[int]:
    """Return the subset of release row IDs that are still visible.

    With ``unseen_only``, also require ``notified = 0`` so callers can match
    the feed's NEW badge exactly. Used after the scan's final dedup pass so
    summaries only report releases the feed will actually show as new.
    """
    ids = [int(i) for i in release_ids if i is not None]
    if not ids:
        return set()
    conn = get_db()
    visible: set[int] = set()
    visibility = "is_visible = 1" + (" AND notified = 0" if unseen_only else "")
    # Stay below SQLite's variable limit for very large scans.
    for start in range(0, len(ids), 900):
        chunk = ids[start:start + 900]
        placeholders = ", ".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT id FROM releases WHERE {visibility} AND id IN ({placeholders})",
            chunk,
        ).fetchall()
        visible.update(r["id"] for r in rows)
    return visible


def count_releases(
    artist_id: int | None = None,
    release_type: list[str] | None = None,
    unseen_only: bool = False,
    include_hidden: bool = False,
    hidden_only: bool = False,
    hidden_reason: str = "",
    q: str = "",
    when: str = "",
    source: str = "",
    unseen_bucket: str = "",
    favorites_only: bool = False,
    date_from: str = "",
    date_to: str = "",
) -> int:
    """Total releases matching the same filters get_releases() uses."""
    conn = get_db()
    clause, params = _release_filters(
        artist_id=artist_id,
        release_type=release_type,
        unseen_only=unseen_only,
        include_hidden=include_hidden,
        hidden_only=hidden_only,
        hidden_reason=hidden_reason,
        q=q,
        when=when,
        source=source,
        unseen_bucket=unseen_bucket,
        favorites_only=favorites_only,
        date_from=date_from,
        date_to=date_to,
    )
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM releases r JOIN artists a ON r.artist_id = a.id" + clause,
        params,
    ).fetchone()
    return row["c"] if row else 0


def release_aggregates(
    artist_id: int | None = None,
    release_type: list[str] | None = None,
    include_hidden: bool = False,
    q: str = "",
    source: str = "",
    date_from: str = "",
    date_to: str = "",
) -> dict:
    """Aggregate matching releases in SQL for the assistant summary tool.

    Uses the same filters as get_releases()/count_releases() so totals agree
    with the feed, without loading every row into Python.
    """
    conn = get_db()
    clause, params = _release_filters(
        artist_id=artist_id,
        release_type=release_type,
        include_hidden=include_hidden,
        q=q,
        source=source,
        date_from=date_from,
        date_to=date_to,
    )
    base = " FROM releases r JOIN artists a ON r.artist_id = a.id" + clause

    row = conn.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN TRIM(COALESCE(r.release_date, '')) != '' THEN 1 ELSE 0 END) AS dated"
        + base,
        params,
    ).fetchone()
    total = int(row["total"] or 0) if row else 0
    dated = int(row["dated"] or 0) if row else 0

    non_empty = "TRIM(COALESCE(r.release_date, '')) != ''"
    non_empty_clause = clause + (" AND " + non_empty if clause else " WHERE " + non_empty)
    first_row = conn.execute(
        f"SELECT r.release_date FROM releases r JOIN artists a ON r.artist_id = a.id"
        f"{non_empty_clause} ORDER BY {_RELEASE_DATE_SORT} ASC, r.id ASC LIMIT 1",
        params,
    ).fetchone()
    last_row = conn.execute(
        f"SELECT r.release_date FROM releases r JOIN artists a ON r.artist_id = a.id"
        f"{non_empty_clause} ORDER BY {_RELEASE_DATE_SORT} DESC, r.id DESC LIMIT 1",
        params,
    ).fetchone()

    def _group(key_expr: str, key_name: str, extra_where: str = "") -> list[dict]:
        sql_clause = clause + (
            " AND " + extra_where if clause and extra_where
            else (" WHERE " + extra_where if extra_where else "")
        )
        rows = conn.execute(
            f"SELECT {key_expr} AS k, COUNT(*) AS c "
            f"FROM releases r JOIN artists a ON r.artist_id = a.id"
            f"{sql_clause} GROUP BY k",
            params,
        ).fetchall()
        items = [
            {key_name: r["k"], "count": int(r["c"] or 0)} for r in rows
        ]
        items.sort(
            key=lambda item: (
                -item["count"],
                str(item[key_name] or "").casefold(),
            )
        )
        return items

    by_month_rows = conn.execute(
        "SELECT CASE WHEN length(TRIM(r.release_date)) >= 7 "
        "THEN substr(TRIM(r.release_date), 1, 7) "
        "ELSE substr(TRIM(r.release_date), 1, 4) END AS month, COUNT(*) AS c "
        "FROM releases r JOIN artists a ON r.artist_id = a.id"
        f"{non_empty_clause} GROUP BY month ORDER BY month ASC",
        params,
    ).fetchall()

    return {
        "total": total,
        "dated": dated,
        "undated": total - dated,
        "first_date": (first_row["release_date"] or "") if first_row else "",
        "last_date": (last_row["release_date"] or "") if last_row else "",
        "by_type": _group(
            "COALESCE(NULLIF(TRIM(r.release_type), ''), 'Other')", "release_type"
        ),
        "by_source": _group(
            "COALESCE(NULLIF(TRIM(r.source), ''), 'musicbrainz')", "source"
        ),
        "by_artist": _group(
            "COALESCE(a.name, '')", "artist"
        ),
        "by_month": [
            {"month": r["month"], "count": int(r["c"] or 0)}
            for r in by_month_rows
        ],
    }


def unseen_bucket_counts(
    artist_id: int | None = None,
    release_type: list[str] | None = None,
    hidden_only: bool = False,
    hidden_reason: str = "",
    q: str = "",
    when: str = "",
    source: str = "",
    favorites_only: bool = False,
) -> dict:
    """Count unseen releases split into recent releases vs older catalogue.

    Mirrors the feed's ``unseen_bucket`` filter so the triage chips can show
    how many unseen rows each bucket would reveal under the other filters.
    """
    conn = get_db()
    cutoff = (date.today() - timedelta(days=UNSEEN_RECENT_DAYS)).isoformat()
    clause, params = _release_filters(
        artist_id=artist_id,
        release_type=release_type,
        unseen_only=True,
        include_hidden=hidden_only,
        hidden_only=hidden_only,
        hidden_reason=hidden_reason,
        q=q,
        when=when,
        source=source,
        favorites_only=favorites_only,
    )
    row = conn.execute(
        "SELECT COUNT(*) AS total, "
        "COALESCE(SUM(CASE WHEN r.release_date >= ? THEN 1 ELSE 0 END), 0) AS recent "
        "FROM releases r JOIN artists a ON r.artist_id = a.id" + clause,
        [cutoff] + params,
    ).fetchone()
    total = row["total"] if row else 0
    recent = row["recent"] if row else 0
    return {"all": total, "recent": recent, "catalogue": max(0, total - recent)}


def hidden_reason_counts(
    artist_id: int | None = None,
    release_type: list[str] | None = None,
    unseen_only: bool = False,
    q: str = "",
    when: str = "",
    source: str = "",
    unseen_bucket: str = "",
    favorites_only: bool = False,
) -> dict:
    """Count hidden releases per hidden_reason under the other active filters.

    ``hidden_reason`` is deliberately not applied so every reason chip keeps
    showing how many hidden rows it would reveal, while artist/type/search/
    source/date filters do narrow the counts.
    """
    conn = get_db()
    clause, params = _release_filters(
        artist_id=artist_id,
        release_type=release_type,
        unseen_only=unseen_only,
        hidden_only=True,
        q=q,
        when=when,
        source=source,
        unseen_bucket=unseen_bucket,
        favorites_only=favorites_only,
    )
    rows = conn.execute(
        "SELECT COALESCE(r.hidden_reason, '') AS reason, COUNT(*) AS c "
        "FROM releases r JOIN artists a ON r.artist_id = a.id"
        + clause
        + " GROUP BY COALESCE(r.hidden_reason, '')",
        params,
    ).fetchall()
    counts = {
        "all": 0,
        "manual": 0,
        "dedup_title": 0,
        "dedup_track": 0,
        "unknown": 0,
    }
    for row in rows:
        reason = row["reason"]
        key = reason if reason in ("manual", "dedup_title", "dedup_track") else "unknown"
        counts[key] += row["c"]
        counts["all"] += row["c"]
    return counts


def mark_release_seen(release_id: int):
    """Mark a single release as seen (notified)."""
    conn = get_db()
    conn.execute("UPDATE releases SET notified = 1 WHERE id = ?", (release_id,))
    _maybe_commit()


# Why a release is hidden. '' on legacy hidden rows (before provenance existed)
# and on visible rows; treated as "unknown" so dedup never touches it.
HIDE_REASON_MANUAL = "manual"
HIDE_REASON_DEDUP_TITLE = "dedup_title"
HIDE_REASON_DEDUP_TRACK = "dedup_track"
HIDE_REASON_DEDUP_AI = "dedup_ai"


def set_release_visible(release_id: int, visible: bool):
    """Show or hide a release in the feed.

    Showing marks the row as user-preferred (`dedup_ignored`) and clears any
    dedup provenance, so a later dedup pass keeps it visible and removes other
    copies instead. Hiding here is always a manual hide, never a dedup one.
    """
    conn = get_db()
    if visible:
        conn.execute(
            "UPDATE releases SET is_visible = 1, hidden_reason = '', "
            "duplicate_of = NULL, dedup_ignored = 1 WHERE id = ?",
            (release_id,),
        )
    else:
        conn.execute(
            "UPDATE releases SET is_visible = 0, hidden_reason = ?, "
            "duplicate_of = NULL, dedup_ignored = 0 WHERE id = ?",
            (HIDE_REASON_MANUAL, release_id),
        )
    _maybe_commit()


def hide_release_as_duplicate(release_id: int, reason: str, duplicate_of: int | None):
    """Hide a release because dedup matched it to ``duplicate_of``."""
    conn = get_db()
    conn.execute(
        "UPDATE releases SET is_visible = 0, hidden_reason = ?, "
        "duplicate_of = ?, dedup_ignored = 0 WHERE id = ?",
        (reason, duplicate_of, release_id),
    )
    _maybe_commit()


def restore_dedup_release(release_id: int):
    """Unhide a release that was hidden by dedup (not by the user)."""
    conn = get_db()
    conn.execute(
        "UPDATE releases SET is_visible = 1, hidden_reason = '', "
        "duplicate_of = NULL WHERE id = ?",
        (release_id,),
    )
    _maybe_commit()


def _unhide_release_ids(conn: sqlite3.Connection, release_ids: list[int]) -> int:
    """Unhide the given rows with user-preferred semantics; returns count."""
    ids = sorted({int(i) for i in release_ids if i is not None})
    updated = 0
    for start in range(0, len(ids), 900):
        chunk = ids[start:start + 900]
        placeholders = ", ".join("?" for _ in chunk)
        cur = conn.execute(
            "UPDATE releases SET is_visible = 1, hidden_reason = '', "
            "duplicate_of = NULL, dedup_ignored = 1 "
            f"WHERE is_visible = 0 AND id IN ({placeholders})",
            chunk,
        )
        updated += cur.rowcount or 0
    return updated


def unhide_releases_by_ids(release_ids: list[int]) -> int:
    """Bulk-unhide specific releases (same effect as clicking Unhide)."""
    conn = get_db()
    updated = _unhide_release_ids(conn, release_ids or [])
    if updated:
        _maybe_commit()
    return updated


def unhide_releases_matching(
    artist_id: int | None = None,
    release_type: list[str] | None = None,
    unseen_only: bool = False,
    hidden_reason: str = "",
    q: str = "",
    when: str = "",
    source: str = "",
    unseen_bucket: str = "",
) -> int:
    """Bulk-unhide every hidden release matching the current hidden filters."""
    conn = get_db()
    clause, params = _release_filters(
        artist_id=artist_id,
        release_type=release_type,
        unseen_only=unseen_only,
        hidden_only=True,
        hidden_reason=hidden_reason,
        q=q,
        when=when,
        source=source,
        unseen_bucket=unseen_bucket,
    )
    rows = conn.execute(
        "SELECT r.id FROM releases r JOIN artists a ON r.artist_id = a.id" + clause,
        params,
    ).fetchall()
    updated = _unhide_release_ids(conn, [row["id"] for row in rows])
    if updated:
        _maybe_commit()
    return updated


# Known release sources and the default survivor order when choosing which copy
# of a duplicate stays visible. MusicBrainz is authoritative; iTunes and
# Bandcamp are complementary and only fill in releases MB has no entry for
# (yet). Bandcamp outranks SoundCloud by default because its album/EP pages
# carry richer release metadata. Users can reorder this in Settings; unknown
# sources rank after every known source.
KNOWN_SOURCES: tuple[str, ...] = (
    "musicbrainz",
    "itunes",
    "bandcamp",
    "soundcloud",
    "deezer",
)
DEFAULT_SOURCE_PRIORITY: list[str] = list(KNOWN_SOURCES)
# Kept for compatibility with callers that inspect default ranks.
SOURCE_PRIORITY = {name: rank for rank, name in enumerate(KNOWN_SOURCES)}
_source_priority_cache: tuple[list[str], dict[str, int]] | None = None


def clean_source_priority(priority) -> list[str]:
    """Validate a source-priority order and return a complete list.

    Strict: must be a list of known source names with no duplicates. Any known
    source omitted from the list is appended in default order. Raises
    ValueError with a user-facing message for invalid input.
    """
    if not isinstance(priority, list):
        raise ValueError("priority must be a list")
    order: list[str] = []
    seen: set[str] = set()
    for entry in priority:
        if not isinstance(entry, str):
            raise ValueError("priority entries must be strings")
        name = entry.strip().lower()
        if name not in KNOWN_SOURCES:
            raise ValueError(f"unknown source: {entry}")
        if name in seen:
            raise ValueError(f"duplicate source: {name}")
        seen.add(name)
        order.append(name)
    for name in DEFAULT_SOURCE_PRIORITY:
        if name not in seen:
            order.append(name)
    return order


def _source_priority_state() -> tuple[list[str], dict[str, int]]:
    global _source_priority_cache
    if _source_priority_cache is None:
        order = list(DEFAULT_SOURCE_PRIORITY)
        raw = get_meta("setting_source_priority")
        if raw:
            try:
                order = clean_source_priority(json.loads(raw))
            except (TypeError, ValueError, json.JSONDecodeError):
                order = list(DEFAULT_SOURCE_PRIORITY)
        ranks = {name: i for i, name in enumerate(order)}
        _source_priority_cache = (order, ranks)
    return _source_priority_cache


def get_source_priority() -> list[str]:
    """Return the configured source priority order (highest priority first)."""
    order, _ = _source_priority_state()
    return list(order)


def set_source_priority(priority) -> list[str]:
    """Validate and persist source priority, returning the cleaned order."""
    cleaned = clean_source_priority(priority)
    set_meta("setting_source_priority", json.dumps(cleaned))
    return cleaned


def source_priority(source: str) -> int:
    """Rank a release source under the configured priority; lower wins.

    Unknown sources rank after every known source.
    """
    _, ranks = _source_priority_state()
    return ranks.get((source or "").strip().lower(), len(ranks))


def normalize_release_type(release_type: str) -> str:
    """Normalize a release type's case/whitespace for comparison.

    Sources already store canonical types (Album/EP/Single/Other). Exact-type
    checks use this; duplicate matching goes through ``release_type_family``
    because iTunes and SoundCloud routinely classify EPs as albums.
    """
    return (release_type or "").strip().casefold()


def release_type_family(release_type: str) -> str:
    """Return the type family used to find duplicate releases.

    Album and EP share one family: iTunes and SoundCloud often have no EP
    classification and report EPs as albums, so an MB EP must be able to
    match their copy. Singles and Other stay separate, so a single and an
    album that share a title remain different releases.
    """
    norm = normalize_release_type(release_type)
    return "album" if norm == "ep" else norm


def are_duplicate_types(
    type_a: str, source_a: str, type_b: str, source_b: str
) -> bool:
    """Whether two release types can describe the same duplicate copy.

    An exact type match is always a duplicate. Album vs EP only counts across
    different sources: MusicBrainz can legitimately have both an album and an
    EP with the same title, and those must stay distinct.
    """
    norm_a = normalize_release_type(type_a)
    norm_b = normalize_release_type(type_b)
    if norm_a == norm_b:
        return True
    if norm_a in ("album", "ep") and norm_b in ("album", "ep"):
        return (source_a or "").strip().casefold() != (
            source_b or ""
        ).strip().casefold()
    return False


def hide_lower_priority_title_duplicates(artist_id: int, source: str) -> int:
    """Hide visible lower-priority rows matching a ``source`` release.

    A match requires both the same normalized title *and* the same
    release-type family: Album and EP compare together because iTunes and
    SoundCloud often report EPs as albums, so an MB EP can take over their
    copy. Singles and Other stay distinct: an MB album and an iTunes single
    that happen to share a title are different releases and must both stay
    visible. Used right after importing a source so a newly-arrived
    higher-priority entry takes over immediately instead of waiting for the
    next dedup run (e.g. MB appearing for a release iTunes previously
    covered). Rows the user manually restored (`dedup_ignored`) are never
    hidden here.

    Returns the number of rows hidden.
    """
    rank = source_priority(source)
    conn = get_db()
    rows = conn.execute(
        "SELECT id, title, release_type, source, dedup_ignored FROM releases "
        "WHERE artist_id = ? AND is_visible = 1 "
        "ORDER BY first_seen_at, id",
        (artist_id,),
    ).fetchall()

    keepers: dict[tuple[str, str], int] = {}
    for row in rows:
        if (row["source"] or "").lower() != source.lower():
            continue
        norm = normalize_release_title(row["title"])
        if norm:
            key = (norm, release_type_family(row["release_type"]))
            keepers.setdefault(key, row["id"])
    if not keepers:
        return 0

    hidden = 0
    for row in rows:
        if row["dedup_ignored"]:
            continue  # user chose to keep this copy visible
        if source_priority(row["source"]) <= rank:
            continue
        norm = normalize_release_title(row["title"])
        if not norm:
            continue
        key = (norm, release_type_family(row["release_type"]))
        keeper = keepers.get(key)
        if keeper is not None:
            hide_release_as_duplicate(row["id"], HIDE_REASON_DEDUP_TITLE, keeper)
            hidden += 1
    return hidden


def mark_releases_seen_in_scope(
    artist_id: int | None = None,
    release_type: list[str] | None = None,
    include_hidden: bool = False,
    hidden_only: bool = False,
    hidden_reason: str = "",
    q: str = "",
    when: str = "",
    source: str = "",
    unseen_bucket: str = "",
    favorites_only: bool = False,
    date_from: str = "",
    date_to: str = "",
) -> list[int]:
    """Mark only currently unseen releases matching the feed scope.

    The SELECT and UPDATE use the same shared filter builder as the feed. The
    UPDATE also checks notified=0 so concurrent or repeated calls cannot report
    rows that were already seen. RETURNING gives the exact changed IDs for undo.
    """
    clause, params = _release_filters(
        artist_id=artist_id,
        release_type=release_type,
        unseen_only=True,
        include_hidden=include_hidden,
        hidden_only=hidden_only,
        hidden_reason=hidden_reason,
        q=q,
        when=when,
        source=source,
        unseen_bucket=unseen_bucket,
        favorites_only=favorites_only,
        date_from=date_from,
        date_to=date_to,
    )
    conn = get_db()
    rows = conn.execute(
        "SELECT r.id FROM releases r JOIN artists a ON r.artist_id = a.id"
        + clause
        + " ORDER BY r.id",
        params,
    ).fetchall()
    ids = [row["id"] for row in rows]
    changed_ids: list[int] = []
    # Keep each statement below SQLite's bound-parameter limit for large feeds.
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        placeholders = ", ".join("?" for _ in chunk)
        updated = conn.execute(
            f"UPDATE releases SET notified = 1 "
            f"WHERE notified = 0 AND id IN ({placeholders}) RETURNING id",
            chunk,
        ).fetchall()
        changed_ids.extend(row["id"] for row in updated)
    _maybe_commit()
    return sorted(changed_ids)


def unmark_releases_seen(release_ids: list[int]) -> list[int]:
    """Reset notified only for the supplied IDs that were actually seen."""
    ids = list(dict.fromkeys(int(release_id) for release_id in release_ids))
    conn = get_db()
    changed_ids: list[int] = []
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        placeholders = ", ".join("?" for _ in chunk)
        updated = conn.execute(
            f"UPDATE releases SET notified = 0 "
            f"WHERE notified = 1 AND id IN ({placeholders}) RETURNING id",
            chunk,
        ).fetchall()
        changed_ids.extend(row["id"] for row in updated)
    _maybe_commit()
    return sorted(changed_ids)



def get_releases_due_today() -> list[dict]:
    """Find releases with today's exact date (YYYY-MM-DD) not yet notified for release day."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    conn = get_db()
    rows = conn.execute(
        """SELECT r.*, a.name as artist_name
           FROM releases r
           JOIN artists a ON r.artist_id = a.id
           WHERE r.release_date = ? AND r.release_day_notified = 0
             AND r.is_visible = 1""",
        (today,),
    ).fetchall()
    return [dict(r) for r in rows]


def mark_release_day_notified(release_id: int):
    conn = get_db()
    conn.execute("UPDATE releases SET release_day_notified = 1 WHERE id = ?", (release_id,))
    _maybe_commit()


def get_unseen_count() -> int:
    conn = get_db()
    row = conn.execute("SELECT COUNT(*) as cnt FROM releases WHERE notified = 0 AND is_visible = 1").fetchone()
    return row["cnt"]


def get_artist_single_titles(artist_id: int) -> list[str]:
    """Return lowercase titles of all visible Single releases for an artist.

    Hidden copies must not feed the tracklist ``SINGLE`` badge: dedup hides
    SoundCloud album tracks as duplicate Singles, and those hidden rows would
    otherwise badge every album track.
    """
    conn = get_db()
    rows = conn.execute(
        "SELECT title FROM releases "
        "WHERE artist_id = ? AND release_type = 'Single' AND is_visible = 1",
        (artist_id,),
    ).fetchall()
    return [row["title"].strip().lower() for row in rows if row["title"]]


def get_artist_id_by_release_mbid(mbid: str) -> int | None:
    """Look up artist_id from a release MBID."""
    conn = get_db()
    row = conn.execute(
        "SELECT artist_id FROM releases WHERE mbid = ?", (mbid,)
    ).fetchone()
    return row["artist_id"] if row else None


def get_release_by_mbid(mbid: str, artist_id: int) -> dict | None:
    """Look up a release by mbid and artist_id."""
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM releases WHERE mbid = ? AND artist_id = ?",
        (mbid, artist_id),
    ).fetchone()
    return dict(row) if row else None


def get_release_with_artist(release_id: int) -> dict | None:
    """Look up one release by its internal row id, including artist fields."""
    conn = get_db()
    row = conn.execute(
        """SELECT r.*, a.name as artist_name, a.mbid as artist_mbid
           FROM releases r
           JOIN artists a ON r.artist_id = a.id
           WHERE r.id = ?""",
        (int(release_id),),
    ).fetchone()
    return dict(row) if row else None


def get_release_by_id(release_id: str, source: str | None = None) -> dict | None:
    """Look up a release by its mbid or itunes_collection_id.

    Returns the full release row including artist info, or None. When
    ``source`` is given, restrict the lookup to that source so numeric IDs
    reused across sources (e.g. iTunes collection and Deezer album IDs)
    resolve to the requested release.
    """
    conn = get_db()
    sql = (
        "SELECT r.*, a.name as artist_name, a.mbid as artist_mbid "
        "FROM releases r "
        "JOIN artists a ON r.artist_id = a.id "
        "WHERE (r.mbid = ? OR r.itunes_collection_id = ?)"
    )
    params: list = [release_id, release_id]
    source_key = (source or "").strip().lower()
    if source_key:
        sql += " AND r.source = ?"
        params.append(source_key)
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


# --- MusicBrainz submission candidacy (local only) ---
# A release that already has a MusicBrainz entry must never be offered as a
# submission candidate. MusicBrainz itself is slow, so candidacy is decided
# purely from local state. Rows form equivalence classes under two duplicate
# signals, both of which the dedup pass uses:
#   1. ``duplicate_of`` links (in either direction, any depth), and
#   2. same artist + normalized title + duplicate-compatible type
#      (Album/EP cross-source, exact type otherwise).
# A candidate is blocked when its class contains any MusicBrainz-sourced
# row — so MB = iTunes = SoundCloud chains block the SoundCloud copy even
# when only one link is a recorded ``duplicate_of`` and the other is just
# a title/family match. Neighbourhoods are fetched on demand and shared
# across a page's candidates; no MusicBrainz requests are made.


# Equivalence lookups are reused across requests until feed-relevant DB state
# changes, so paging/annotating the same rows does not reload artist
# neighbourhoods every time.
_mb_equiv_stamp: tuple[int, int] | None = None
_mb_equiv_cache: dict = {}


def _mb_equivalence_cache() -> dict:
    global _mb_equiv_stamp, _mb_equiv_cache
    stamp = _db_state_stamp()
    if stamp != _mb_equiv_stamp:
        _mb_equiv_stamp = stamp
        _mb_equiv_cache = {
            "conn": get_db(),
            "rows": {},
            "artists": {},
            "reverse": {},
            "node_results": {},
            "results": {},
        }
    return _mb_equiv_cache


def _equivalence_reaches_musicbrainz(candidate_id: int, cache: dict | None = None) -> bool:
    """Whether the candidate's equivalence class contains a MusicBrainz row.

    Walks ``duplicate_of`` edges both ways and title/family matches,
    fetching only the neighbourhood it actually touches (rows by id, rows
    pointing at a row, and rows of the same artist). MB = iTunes =
    SoundCloud equivalence is transitive regardless of which mechanism
    hid which copy. ``cache`` is shared across candidates in one pass so
    repeated artist neighbourhoods are fetched once.
    """
    if cache is None:
        cache = _mb_equivalence_cache()
    elif cache.get("conn") is not get_db():
        # A caller-supplied cache from another connection cannot be reused.
        cache = _mb_equivalence_cache()
    if candidate_id in cache.get("results", {}):
        return cache["results"][candidate_id]
    conn = cache.setdefault("conn", get_db())
    row_cache = cache.setdefault("rows", {})
    artist_cache = cache.setdefault("artists", {})
    reverse_cache = cache.setdefault("reverse", {})

    def row_by_id(rid: int) -> dict | None:
        if rid not in row_cache:
            found = conn.execute(
                "SELECT id, artist_id, title, release_type, source, duplicate_of "
                "FROM releases WHERE id = ?", (rid,)).fetchone()
            row_cache[rid] = dict(found) if found else None
        return row_cache[rid]

    def rows_for_artist(artist_id) -> list[dict]:
        if artist_id not in artist_cache:
            rows = [dict(r) for r in conn.execute(
                "SELECT id, artist_id, title, release_type, source, duplicate_of "
                "FROM releases WHERE artist_id = ?", (artist_id,)).fetchall()]
            buckets: dict[str, list[dict]] = {}
            for r in rows:
                row_cache.setdefault(r["id"], r)
                key = normalize_release_title(r.get("title") or "")
                if key:
                    buckets.setdefault(key, []).append(r)
            artist_cache[artist_id] = {"rows": rows, "buckets": buckets}
        return artist_cache[artist_id]["rows"]

    def title_matches(artist_id, title_key: str) -> list[dict]:
        rows_for_artist(artist_id)
        return artist_cache[artist_id]["buckets"].get(title_key, [])

    def reverse_of(rid: int) -> list[int]:
        if rid not in reverse_cache:
            reverse_cache[rid] = [r["id"] for r in conn.execute(
                "SELECT id FROM releases WHERE duplicate_of = ?", (rid,))]
        return reverse_cache[rid]

    node_results = cache.setdefault("node_results", {})
    visited: set[int] = set()
    stack = [candidate_id]
    result = False
    while stack:
        current = stack.pop()
        if current in visited:
            continue
        visited.add(current)
        if current in node_results:
            if node_results[current]:
                result = True
                break
            continue  # component already explored: no MB in it
        row = row_by_id(current)
        if not row:
            continue
        if current != candidate_id and \
                (row.get("source") or "").strip().lower() == "musicbrainz":
            result = True
            break
        if row.get("duplicate_of"):
            stack.append(row["duplicate_of"])
        stack.extend(reverse_of(current))
        title_key = normalize_release_title(row.get("title") or "")
        if title_key:
            for other in title_matches(row.get("artist_id"), title_key):
                if other["id"] == current:
                    continue
                if are_duplicate_types(
                        row.get("release_type") or "", row.get("source") or "",
                        other.get("release_type") or "", other.get("source") or ""):
                    stack.append(other["id"])
    # Every visited node shares the candidate's component, so its MB
    # reachability (excluding itself) is the same outcome — memoize it.
    for node_id in visited:
        node_row = row_cache.get(node_id)
        if node_row and (node_row.get("source") or "").strip().lower() != "musicbrainz":
            node_results[node_id] = result
    cache.setdefault("results", {})[candidate_id] = result
    return result


def has_local_musicbrainz_duplicate(rows: list[dict]) -> bool:
    """Whether any of ``rows`` already has a MusicBrainz duplicate locally."""
    cache = _mb_equivalence_cache()
    return any(
        (r.get("source") or "").strip().lower() != "musicbrainz"
        and r.get("id") is not None
        and _equivalence_reaches_musicbrainz(int(r["id"]), cache)
        for r in rows or []
    )


def annotate_musicbrainz_duplicates(rows: list[dict]) -> list[dict]:
    """Set ``has_musicbrainz_duplicate`` on each feed row (local queries).

    Grouped collaboration cards are checked for every member, not just the
    representative, since a hidden MusicBrainz copy may sit under a
    co-artist. MusicBrainz-sourced rows are never candidates.
    """
    if not rows:
        return rows
    keys: list[tuple[dict, dict]] = []  # (output row, candidate row)
    for row in rows:
        candidates = [row]
        for member in row.get("collab_members") or []:
            if isinstance(member, dict):
                candidates.append(member)
        for candidate in candidates:
            if candidate.get("id") is not None:
                keys.append((row, candidate))
    if not keys:
        return rows
    for row in rows:
        row["has_musicbrainz_duplicate"] = False
    cache = _mb_equivalence_cache()
    for row, candidate in keys:
        if (candidate.get("source") or "").strip().lower() != "musicbrainz" \
                and _equivalence_reaches_musicbrainz(int(candidate["id"]), cache):
            row["has_musicbrainz_duplicate"] = True
    return rows


# --- Duplicate cover fallback ---
# A visible MusicBrainz release group can lack Cover Art Archive art while a
# dedup-hidden copy from another provider already carries artwork. Feed rows
# are annotated with that artwork (and its source metadata) so the browser can
# swap it in when the CAA proxy answers 404, and so the card can offer a
# pre-seeded MusicBrainz add-cover-art form.

_FALLBACK_COVER_SELECT = (
    "SELECT r.id, r.artist_id, r.source, r.title, r.release_type, r.mbid, "
    "r.mb_url, r.artwork_url, r.is_visible, r.hidden_reason, "
    "r.itunes_collection_id, r.deezer_album_id, r.soundcloud_track_id, "
    "r.soundcloud_playlist_id, r.bandcamp_item_id, r.bandcamp_item_type, "
    "a.name AS artist_name, a.bandcamp_url AS artist_bandcamp_url, "
    "a.soundcloud_permalink AS artist_soundcloud_permalink "
    "FROM releases r JOIN artists a ON a.id = r.artist_id "
)
_FALLBACK_COVER_SUMMARY_FIELDS = (
    "id", "source", "mbid", "title", "artist_name", "artwork_url",
)
_fallback_cover_stamp: tuple[int, int] | None = None
_fallback_cover_cache: dict = {}


def _fallback_cover_state() -> dict:
    global _fallback_cover_stamp, _fallback_cover_cache
    stamp = _db_state_stamp()
    if stamp != _fallback_cover_stamp:
        _fallback_cover_stamp = stamp
        _fallback_cover_cache = {
            "conn": get_db(),
            "rows": {},
            "artists": {},
            "neighbors": {},
            "components": {},
            "results": {},
        }
    return _fallback_cover_cache


def _duplicate_component_ids(conn: sqlite3.Connection, release_id: int,
                             cache: dict) -> set[int]:
    """Release ids connected to ``release_id`` via ``duplicate_of`` links."""
    if release_id in cache["components"]:
        return cache["components"][release_id]
    seen = {release_id}
    stack = [release_id]
    while stack:
        current = stack.pop()
        neighbors = cache["neighbors"].get(current)
        if neighbors is None:
            neighbors = []
            row = conn.execute(
                "SELECT duplicate_of FROM releases WHERE id = ?", (current,)
            ).fetchone()
            if row and row["duplicate_of"]:
                neighbors.append(int(row["duplicate_of"]))
            neighbors.extend(
                int(r["id"]) for r in conn.execute(
                    "SELECT id FROM releases WHERE duplicate_of = ?", (current,)
                )
            )
            cache["neighbors"][current] = neighbors
        for other in neighbors:
            if other not in seen:
                seen.add(other)
                stack.append(other)
    cache["components"][release_id] = seen
    return seen


def _cover_candidate_row(conn: sqlite3.Connection, release_id: int,
                         cache: dict) -> dict | None:
    if release_id in cache["rows"]:
        return cache["rows"][release_id]
    found = conn.execute(
        _FALLBACK_COVER_SELECT + "WHERE r.id = ?", (release_id,)
    ).fetchone()
    row = dict(found) if found else None
    if row and not str(row.get("artwork_url") or "").strip():
        row = None
    cache["rows"][release_id] = row
    return row


def _artist_cover_rows(conn: sqlite3.Connection, artist_id,
                       cache: dict) -> list[dict]:
    if artist_id in cache["artists"]:
        return cache["artists"][artist_id]
    rows = [
        dict(r) for r in conn.execute(
            _FALLBACK_COVER_SELECT
            + "WHERE r.artist_id = ? AND TRIM(COALESCE(r.artwork_url, '')) != ''",
            (artist_id,),
        ).fetchall()
    ]
    cache["artists"][artist_id] = rows
    for row in rows:
        cache["rows"].setdefault(int(row["id"]), row)
    return rows


def find_duplicate_cover(row: dict) -> dict | None:
    """Return a local duplicate row carrying artwork for a MusicBrainz row.

    Candidates come from the row's ``duplicate_of`` component (both directions,
    any chain) plus hidden same-artist dedup siblings with the same normalized
    title and a duplicate-compatible type family. MusicBrainz candidates are
    skipped because their own cover lives in the CAA (the thing that missed).
    """
    if not row or row.get("id") is None:
        return None
    cache = _fallback_cover_state()
    conn = cache["conn"]
    release_id = int(row["id"])
    if release_id in cache["results"]:
        return cache["results"][release_id]

    row_norm = normalize_release_title(row.get("title") or "")
    row_type = row.get("release_type") or ""
    row_source = row.get("source") or ""
    related = _duplicate_component_ids(conn, release_id, cache)

    candidates: list[tuple[bool, dict]] = []
    seen_ids: set[int] = set()
    for cid in related:
        if cid == release_id:
            continue
        candidate = _cover_candidate_row(conn, cid, cache)
        if candidate is not None:
            candidates.append((True, candidate))
            seen_ids.add(int(candidate["id"]))

    artist_id = row.get("artist_id")
    if artist_id is not None and row_norm:
        for candidate in _artist_cover_rows(conn, artist_id, cache):
            cid = int(candidate["id"])
            if cid == release_id or cid in seen_ids:
                continue
            if candidate.get("is_visible") != 0:
                continue
            if candidate.get("hidden_reason") not in (
                HIDE_REASON_DEDUP_TITLE, HIDE_REASON_DEDUP_TRACK,
                HIDE_REASON_DEDUP_AI,
            ):
                continue
            if normalize_release_title(candidate.get("title") or "") != row_norm:
                continue
            if not are_duplicate_types(
                row_type, row_source,
                candidate.get("release_type") or "",
                candidate.get("source") or "",
            ):
                continue
            candidates.append((False, candidate))

    best: tuple[tuple, dict] | None = None
    for linked, candidate in candidates:
        source = (candidate.get("source") or "").strip()
        if not source or source.casefold() == "musicbrainz":
            continue
        if not str(candidate.get("artwork_url") or "").strip():
            continue
        same_title = bool(
            row_norm
            and normalize_release_title(candidate.get("title") or "") == row_norm
        )
        # A linked duplicate may have a differently punctuated title; an
        # unlinked one must match title+type above. Prefer matching titles,
        # then the configured source priority, then oldest row id.
        score = (
            0 if same_title else 1,
            0 if linked else 1,
            source_priority(source),
            int(candidate["id"]),
        )
        if best is None or score < best[0]:
            best = (score, candidate)
    result = best[1] if best else None
    cache["results"][release_id] = result
    return result


def annotate_duplicate_covers(rows: list[dict]) -> list[dict]:
    """Attach ``duplicate_cover`` to MusicBrainz feed rows/members.

    Callers pass fresh row copies: grouped feed members may be mutated here.
    """
    if not rows:
        return rows
    for row in rows:
        targets = [row]
        for member in row.get("collab_members") or []:
            if isinstance(member, dict):
                targets.append(member)
        for target in targets:
            if (target.get("source") or "musicbrainz").strip().lower() != "musicbrainz":
                continue
            found = find_duplicate_cover(target)
            if found:
                target["duplicate_cover"] = {
                    field: found.get(field) for field in _FALLBACK_COVER_SUMMARY_FIELDS
                }
    return rows


# --- MusicBrainz submission state ---
# Submission is a human-in-the-loop handoff to MusicBrainz's own prefilled
# Release Editor. The app only records that the editor was opened and, when
# MusicBrainz redirects back with release_mbid, the resulting release MBID.
# Credentials are never stored because the user signs in on MusicBrainz.

MB_SUBMISSION_PENDING_PREFIX = "mb_submit:"
MB_SUBMISSION_PENDING_TTL_HOURS = 48


def _clean_release_ids(release_ids) -> list[int]:
    ids: list[int] = []
    for value in release_ids or []:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in ids:
            ids.append(number)
    return ids


def mark_mb_submission_opened(release_ids) -> str:
    """Record the first time the prefilled MusicBrainz editor was opened."""
    ids = _clean_release_ids(release_ids)
    if not ids:
        return ""
    now = _now_iso()
    placeholders = ",".join("?" * len(ids))
    conn = get_db()
    conn.execute(
        "UPDATE releases SET mb_submission_opened_at = ? "
        "WHERE COALESCE(mb_submission_opened_at, '') = '' "
        f"AND id IN ({placeholders})",
        [now, *ids],
    )
    _maybe_commit()
    return now


def mark_mb_submission_submitted(release_ids, release_mbid: str) -> str:
    """Record a submission MBID returned by MusicBrainz's redirect_uri."""
    ids = _clean_release_ids(release_ids)
    mbid = str(release_mbid or "").strip()
    if not ids or not mbid:
        return ""
    now = _now_iso()
    placeholders = ",".join("?" * len(ids))
    conn = get_db()
    conn.execute(
        "UPDATE releases SET "
        "mb_submission_submitted_at = CASE "
        "WHEN COALESCE(mb_submission_submitted_at, '') = '' THEN ? "
        "ELSE mb_submission_submitted_at END, "
        "mb_submission_release_mbid = ?, "
        "mb_submission_opened_at = CASE "
        "WHEN COALESCE(mb_submission_opened_at, '') = '' THEN ? "
        "ELSE mb_submission_opened_at END "
        f"WHERE id IN ({placeholders})",
        [now, mbid, now, *ids],
    )
    _maybe_commit()
    return now


def get_releases_by_submission_mbid(release_mbid: str) -> list[dict]:
    """Return release rows recorded as submitted under one MB release MBID."""
    mbid = str(release_mbid or "").strip()
    if not mbid:
        return []
    conn = get_db()
    rows = conn.execute(
        "SELECT r.id, r.title, r.artist_id, r.source, "
        "r.mb_submission_opened_at, r.mb_submission_submitted_at, "
        "r.mb_submission_release_mbid, a.name as artist_name "
        "FROM releases r JOIN artists a ON r.artist_id = a.id "
        "WHERE r.mb_submission_release_mbid = ? ORDER BY r.id",
        (mbid,),
    ).fetchall()
    return [dict(row) for row in rows]


def get_musicbrainz_releases_for_artists(artist_ids) -> list[dict]:
    """List MusicBrainz-sourced rows for the given artists (for duplicate checks)."""
    ids = _clean_release_ids(artist_ids)
    if not ids:
        return []
    placeholders = ",".join("?" * len(ids))
    conn = get_db()
    rows = conn.execute(
        "SELECT r.id, r.artist_id, r.source, r.mbid, r.title, r.release_type, "
        "r.release_date, r.mb_url, r.is_visible, r.hidden_reason, "
        "a.name as artist_name "
        "FROM releases r JOIN artists a ON r.artist_id = a.id "
        "WHERE r.source = 'musicbrainz' "
        f"AND r.artist_id IN ({placeholders}) ORDER BY r.id",
        ids,
    ).fetchall()
    return [dict(row) for row in rows]


def create_mb_submission_pending(release_ids) -> str:
    """Create a short-lived redirect token mapping back to grouped release rows."""
    ids = _clean_release_ids(release_ids)
    if not ids:
        return ""
    token = secrets.token_urlsafe(18)
    now = datetime.now(timezone.utc)
    cutoff = (
        now - timedelta(hours=MB_SUBMISSION_PENDING_TTL_HOURS)
    ).isoformat()
    conn = get_db()
    rows = conn.execute(
        "SELECT key, value FROM meta WHERE key LIKE ?",
        (f"{MB_SUBMISSION_PENDING_PREFIX}%",),
    ).fetchall()
    for row in rows:
        expired = False
        try:
            payload = json.loads(row["value"])
            created = str(payload.get("created_at") or "") if isinstance(payload, dict) else ""
            expired = not created or created < cutoff
        except (TypeError, ValueError):
            expired = True
        if expired:
            conn.execute("DELETE FROM meta WHERE key = ?", (row["key"],))
    payload = {"ids": ids, "created_at": now.isoformat()}
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (f"{MB_SUBMISSION_PENDING_PREFIX}{token}", json.dumps(payload)),
    )
    _maybe_commit()
    return token


def pop_mb_submission_pending(token: str) -> list[int]:
    """Consume a redirect token and return its release row ids (or [])."""
    token = str(token or "").strip()
    if not token:
        return []
    key = f"{MB_SUBMISSION_PENDING_PREFIX}{token}"
    conn = get_db()
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    if not row:
        return []
    conn.execute("DELETE FROM meta WHERE key = ?", (key,))
    _maybe_commit()
    try:
        payload = json.loads(row["value"])
    except (TypeError, ValueError):
        return []
    if not isinstance(payload, dict):
        return _clean_release_ids(payload)
    created = str(payload.get("created_at") or "")
    try:
        created_dt = datetime.fromisoformat(created)
        if created_dt.tzinfo is None:
            created_dt = created_dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return []
    age = datetime.now(timezone.utc) - created_dt
    if age > timedelta(hours=MB_SUBMISSION_PENDING_TTL_HOURS):
        return []
    return _clean_release_ids(payload.get("ids"))


# --- API response cache ---
# Persisted TTL cache for on-demand upstream reads (tracklists, streaming
# links, an artist's MB links). Entries are keyed "<kind>:<args>" and carry an
# ISO fetch time; cache.py owns the TTLs. The table predates this code (a
# previously-removed cache layer used the same key convention), so reusing it
# keeps the schema stable and drops straight onto existing databases.

def cache_get(key: str) -> tuple[str, str] | None:
    """Return (value_json, fetched_at) for a cached entry, or None."""
    conn = get_db()
    row = conn.execute(
        "SELECT value, fetched_at FROM api_cache WHERE key = ?", (key,)
    ).fetchone()
    return (row["value"], row["fetched_at"]) if row else None


def cache_put(key: str, value: str):
    """Store/refresh one cache entry. ``value`` is a JSON string."""
    conn = get_db()
    conn.execute(
        "INSERT INTO api_cache (key, value, fetched_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
        "fetched_at = excluded.fetched_at",
        (key, value, _now_iso()),
    )
    _maybe_commit()


def cache_prune(max_age_days: int = 90) -> int:
    """Delete cache entries older than ``max_age_days``; returns rows removed."""
    conn = get_db()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).isoformat()
    cur = conn.execute("DELETE FROM api_cache WHERE fetched_at < ?", (cutoff,))
    _maybe_commit()
    return cur.rowcount or 0


# --- Meta (key/value state) ---

def get_meta(key: str) -> str | None:
    conn = get_db()
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def update_release_track_titles(release_id: int, track_titles: list[str]):
    """Store track titles (and track count) for a release (JSON list)."""
    titles = [str(t).strip() for t in (track_titles or []) if str(t).strip()]
    conn = get_db()
    conn.execute(
        "UPDATE releases SET track_titles = ?, "
        "track_count = COALESCE(?, track_count) WHERE id = ?",
        (json.dumps(track_titles), len(titles) or None, release_id),
    )
    _maybe_commit()



def update_release_track_count(release_id: int, track_count: int | None) -> bool:
    """Persist a learned track count (e.g. after an on-demand track fetch)."""
    value = _track_count_value(track_count)
    if value is None:
        return False
    conn = get_db()
    cur = conn.execute(
        "UPDATE releases SET track_count = ? "
        "WHERE id = ? AND COALESCE(track_count, 0) != ?",
        (value, int(release_id), value),
    )
    changed = bool(cur.rowcount)
    if changed:
        _maybe_commit()
    return changed


def update_release_mb_url(release_id: int, mb_url: str):
    """Store a release's source page URL (backfill for rows imported without one)."""
    conn = get_db()
    conn.execute(
        "UPDATE releases SET mb_url = ? WHERE id = ?",
        (mb_url, release_id),
    )
    _maybe_commit()


# --- Dedup title ignore rules ---

DEFAULT_DEDUP_IGNORES: list[str] = [" - Single", " - EP", "(DJ Mix)", "(Clean)"]

DEDUP_IGNORES_MAX_RULES = 50
DEDUP_IGNORES_MAX_LEN = 60


def get_dedup_ignores() -> list[str]:
    """Return user-defined title suffixes ignored for duplicate detection.

    Falls back to DEFAULT_DEDUP_IGNORES when nothing is stored yet.
    """
    import json
    raw = get_meta("setting_dedup_ignores")
    if not raw:
        return list(DEFAULT_DEDUP_IGNORES)
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return list(DEFAULT_DEDUP_IGNORES)
    if not isinstance(data, list):
        return list(DEFAULT_DEDUP_IGNORES)
    cleaned = clean_dedup_ignores(data)
    return cleaned or list(DEFAULT_DEDUP_IGNORES)


def clean_dedup_ignores(rules) -> list[str]:
    """Validate/normalize a raw rule list.

    Leading whitespace is significant (' - Single' needs its space), so only
    trailing whitespace is removed. Dedupe is case-insensitive on the
    surrounding-whitespace-stripped form. Rules that are only wildcards
    ('*', ' * ') are rejected since they'd erase every title. No quotes
    needed — rules are matched literally except '*' (wildcard = any text).
    """
    import re
    seen: set[str] = set()
    out: list[str] = []
    if not isinstance(rules, list):
        return out
    for r in rules:
        if not isinstance(r, str):
            continue
        if not r.strip():
            continue
        t = r.rstrip()
        if len(t) > DEDUP_IGNORES_MAX_LEN:
            t = t[:DEDUP_IGNORES_MAX_LEN].rstrip()
            if not t.strip():
                continue
        # Reject wildcard-only rules (would match everything)
        if not re.sub(r'[\*\s]', '', t):
            continue
        key = t.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(t)
        if len(out) >= DEDUP_IGNORES_MAX_RULES:
            break
    return out


def set_dedup_ignores(rules) -> list[str]:
    """Persist validated ignore rules, returning the cleaned list."""
    import json
    cleaned = clean_dedup_ignores(rules)
    set_meta("setting_dedup_ignores", json.dumps(cleaned))
    return cleaned


def _rule_to_suffix_pattern(rule: str):
    """Compile a rule into an end-anchored regex.

    The rule is literal text except '*' which matches any text (including
    empty). Matching is case-insensitive, e.g. '(feat.*' strips
    '(feat. Artist)' or '(FEAT. X & Y)' off the end of a title.

    A '*' inside properly closed parens matches only within that block
    ('[^)]*'), so '(feat.*)' strips exactly '(feat. Artist)' while an
    unclosed '(feat.*' stays greedy and also eats trailing tags.
    """
    import re
    return re.compile(_rule_to_suffix_body(rule) + r"\s*$", re.IGNORECASE)


def _rule_to_global_pattern(rule: str):
    """Compile a closed-paren rule into a anywhere-matching regex.

    Returns None unless the rule contains properly closed parens, e.g.
    '(feat.*)' or '(Clean)'. Used to remove tag blocks wherever they sit
    in the title — e.g. 'Song (feat. A) F*ck' needs the feat block gone
    from the middle, which end-anchored stripping can never reach.
    """
    import re
    if "(" not in rule or ")" not in rule:
        return None
    stack = 0
    for ch in rule:
        if ch == "(":
            stack += 1
        elif ch == ")":
            stack -= 1
            if stack == 0:
                break
    else:
        return None
    if stack != 0:
        return None
    return re.compile(_rule_to_suffix_body(rule), re.IGNORECASE)


def _rule_to_suffix_body(rule: str) -> str:
    """Shared body compiler: '*' inside closed parens is '[^)]*', else '.*'."""
    import re
    closed: list[tuple[int, int]] = []
    stack: list[int] = []
    for i, ch in enumerate(rule):
        if ch == "(":
            stack.append(i)
        elif ch == ")" and stack:
            closed.append((stack.pop(), i))

    def _in_closed(pos: int) -> bool:
        return any(s < pos < e for s, e in closed)

    parts = []
    for i, ch in enumerate(rule):
        if ch == "*":
            parts.append("[^)]*" if _in_closed(i) else ".*")
        else:
            parts.append(re.escape(ch))
    return "".join(parts)


def _explicit_to_token_pattern(censored: str):
    """Compile a censored form into a full-token regex.

    '*' matches any text; the whole token must match. Only applied to
    tokens containing a literal '*', so clean titles are never rewritten.
    """
    import re
    parts = censored.split("*")
    body = ".*".join(re.escape(p) for p in parts)
    return re.compile(body + r"\Z", re.IGNORECASE)


# Compiled dedup/explicit rules, rebuilt only when the underlying settings
# change (see _invalidate_rule_cache). Without this, every title
# normalization re-read both settings from SQLite and recompiled every
# rule's regex — the single hottest CPU path during scans.
_compiled_rules: dict | None = None
_rule_version = 0


def _invalidate_rule_cache():
    """Drop compiled rules; called whenever a setting_ meta row is written."""
    global _compiled_rules, _rule_version
    _compiled_rules = None
    _rule_version += 1


def _get_compiled_rules() -> dict:
    """Compile (once) the default dedup/explicit rules from settings."""
    global _compiled_rules
    if _compiled_rules is None:
        ignores = get_dedup_ignores()
        explicit_map = get_explicit_map()
        # Closed-paren tags match anywhere; the rest only match at the end
        global_patterns = []
        suffix_rules = []
        for s in [s for s in ignores if s and s.strip()]:
            gp = _rule_to_global_pattern(s)
            if gp is not None:
                global_patterns.append(gp)
            else:
                suffix_rules.append(s)
        # Longest rules first for stability
        suffix_rules = sorted(suffix_rules, key=len, reverse=True)
        _compiled_rules = {
            "global": global_patterns,
            "suffix": [(_rule_to_suffix_pattern(s), len(s)) for s in suffix_rules],
            "explicit": sorted(
                ((_explicit_to_token_pattern(c), clean)
                 for c, clean in explicit_map if c and clean),
                key=lambda pc: len(pc[0].pattern),
                reverse=True,
            ),
        }
    return _compiled_rules


@lru_cache(maxsize=65536)
def _normalize_title_cached(title: str, version: int) -> str:
    """Core normalization against the cached rules.

    lru_cache keyed on (title, _rule_version): a settings write bumps the
    version, so stale entries can never be served after a rule change.
    Scans re-check the same thousands of titles every pass, so the hit
    rate is what makes repeated scans cheap.
    """
    rules = _compiled_rules if _compiled_rules is not None else _get_compiled_rules()
    return _apply_rules(title, rules)


def _apply_rules(title: str, rules: dict) -> str:
    """Apply precompiled rules to one title (steps 1-4 of the docstring)."""
    text = (title or "").strip()
    token_patterns = rules["explicit"]
    if token_patterns and "*" in text:
        words = []
        for token in text.split():
            if "*" in token:
                for pattern, clean in token_patterns:
                    if pattern.match(token):
                        token = clean
                        break
            words.append(token)
        text = " ".join(words)
    for pattern in rules["global"]:
        new_text = pattern.sub("", text)
        if new_text != text:
            text = re.sub(r"\s+", " ", new_text).strip()
    # Cap passes to avoid pathological loops
    for _ in range(20):
        stripped_any = False
        for pattern, _size in rules["suffix"]:
            new_text = pattern.sub("", text).strip()
            if new_text != text:
                text = new_text
                stripped_any = True
                break
        if not stripped_any or not text:
            break
    text = text.lower().strip()
    text = re.sub(r'[^\w\s]', '', text)
    text = re.sub(r'\s+', ' ', text)
    return text


def normalize_release_title(title: str, ignores: list[str] | None = None,
                              explicit_map: list | None = None) -> str:
    """Normalize a release/track title for duplicate detection.

    1. Rewrites censored tokens (containing '*') to their clean form via
       the explicit-word map — clean tokens are never touched. This runs
       first so greedy suffix patterns (e.g. '(feat.*') see resolved text
       instead of swallowing explicit words.
    2. Removes closed-paren tag blocks (e.g. '(feat.*)', '(Clean)')
       wherever they sit in the title — mid-title blocks are unreachable
       for end-anchored stripping.
    3. Strips each remaining rule from the end of the title
       (case-insensitive, repeatedly; unclosed '*' stays greedy).
    4. Lowercases, strips punctuation and collapses whitespace.

    With the default rules (the app's only call pattern) results are
    cached per (title, settings version). Explicit ignores/explicit_map
    arguments compile fresh rules per call and stay uncached.
    """
    if ignores is None and explicit_map is None:
        return _normalize_title_cached(title or "", _rule_version)
    if ignores is None:
        ignores = get_dedup_ignores()
    if explicit_map is None:
        explicit_map = get_explicit_map()
    active = [s for s in ignores if s and s.strip()]
    global_patterns = []
    suffix_rules = []
    for s in active:
        gp = _rule_to_global_pattern(s)
        if gp is not None:
            global_patterns.append(gp)
        else:
            suffix_rules.append(s)
    suffix_rules = sorted(suffix_rules, key=len, reverse=True)
    rules = {
        "global": global_patterns,
        "suffix": [(_rule_to_suffix_pattern(s), len(s)) for s in suffix_rules],
        "explicit": sorted(
            ((_explicit_to_token_pattern(c), clean)
             for c, clean in explicit_map if c and clean),
            key=lambda pc: len(pc[0].pattern),
            reverse=True,
        ),
    }
    return _apply_rules(title, rules)


# --- Explicit-word mappings (censored -> clean) ---

DEFAULT_EXPLICIT_MAP: list[list[str]] = [
    ["sh*t", "shit"],
    ["s**t", "shit"],
    ["f*ck", "fuck"],
    ["f**k", "fuck"],
    ["f*cking", "fucking"],
    ["sh*tting", "shitting"],
    ["b*tch", "bitch"],
    ["b****", "bitch"],
    ["p*ssy", "pussy"],
    ["d*ck", "dick"],
    ["c*nt", "cunt"],
    ["wh*re", "whore"],
    ["sl*t", "slut"],
    ["a**", "ass"],
    ["d*mn", "damn"],
]

EXPLICIT_MAP_MAX_PAIRS = 100
EXPLICIT_MAP_MAX_LEN = 60


def get_explicit_map() -> list[list[str]]:
    """Return user-defined [censored, clean] pairs for duplicate detection.

    Falls back to DEFAULT_EXPLICIT_MAP when nothing is stored yet.
    """
    import json
    raw = get_meta("setting_explicit_map")
    if not raw:
        return [list(p) for p in DEFAULT_EXPLICIT_MAP]
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return [list(p) for p in DEFAULT_EXPLICIT_MAP]
    if not isinstance(data, list):
        return [list(p) for p in DEFAULT_EXPLICIT_MAP]
    cleaned = clean_explicit_map(data)
    return cleaned or [list(p) for p in DEFAULT_EXPLICIT_MAP]


def clean_explicit_map(pairs) -> list[list[str]]:
    """Validate/normalize raw mapping pairs.

    Rules: exactly [censored, clean] strings; censored must contain '*'
    (otherwise the mapping could never trigger safely); wildcard-only
    censored forms ('*', ' * ') are rejected since they'd match everything;
    clean must not contain '*'. Dedupe case-insensitively on the censored side.
    """
    import re
    seen: set[str] = set()
    out: list[list[str]] = []
    if not isinstance(pairs, list):
        return out
    for entry in pairs:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            continue
        censored, clean = entry
        if not isinstance(censored, str) or not isinstance(clean, str):
            continue
        censored = censored.strip()
        clean = clean.strip()
        if not censored or not clean:
            continue
        if "*" not in censored or "*" in clean:
            continue
        if not re.sub(r'[\*\s]', '', censored):
            continue
        if len(censored) > EXPLICIT_MAP_MAX_LEN:
            continue
        if len(clean) > EXPLICIT_MAP_MAX_LEN:
            continue
        key = censored.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append([censored, clean])
        if len(out) >= EXPLICIT_MAP_MAX_PAIRS:
            break
    return out


def set_explicit_map(pairs) -> list[list[str]]:
    """Persist validated mappings, returning the cleaned list."""
    import json
    cleaned = clean_explicit_map(pairs)
    set_meta("setting_explicit_map", json.dumps(cleaned))
    return cleaned


# Settings are read on hot paths (per artist during scans, per search) but
# written rarely, so the full dict is cached until the next write.
_settings_cache: dict[str, str] | None = None


def set_meta(key: str, value: str):
    conn = get_db()
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    if key.startswith("setting_"):
        _invalidate_settings_cache()
    _maybe_commit()


def get_all_settings() -> dict[str, str]:
    """Return all settings as a dict. Settings are stored in the meta table
    with keys prefixed by 'setting_'."""
    global _settings_cache
    if _settings_cache is None:
        conn = get_db()
        rows = conn.execute(
            "SELECT key, value FROM meta WHERE key LIKE 'setting_%'"
        ).fetchall()
        # Strip the 'setting_' prefix for the returned keys
        _settings_cache = {row["key"][8:]: row["value"] for row in rows}
    return dict(_settings_cache)


def _invalidate_settings_cache():
    global _settings_cache, _source_priority_cache
    _settings_cache = None
    _source_priority_cache = None
    _invalidate_rule_cache()


def set_setting(key: str, value: str):
    """Save a setting (stored in meta with 'setting_' prefix)."""
    set_meta(f"setting_{key}", value)


# --- AI duplicate suggestions (dedup_ai) ---

DEDUP_SUGGESTION_PENDING = "pending"
DEDUP_SUGGESTION_CONFIRMED = "confirmed"
DEDUP_SUGGESTION_DISMISSED = "dismissed"
DEDUP_SUGGESTION_STALE = "stale"
# The UI labels a dismissed dedup pair explicitly as "not a duplicate".
DEDUP_DISMISSED_LABEL = "Not a duplicate"
DEDUP_PAIR_DECISION_NOT_DUPLICATE = "not_duplicate"
DEDUP_PAIR_DECISION_CONFIRMED = "confirmed"


def dedup_suggestion_status_label(status: str) -> str:
    """Human label for a dedup suggestion/pair status."""
    status = str(status or "").strip().lower()
    if status == DEDUP_SUGGESTION_DISMISSED:
        return DEDUP_DISMISSED_LABEL
    if status == DEDUP_SUGGESTION_CONFIRMED:
        return "Confirmed"
    if status == DEDUP_SUGGESTION_PENDING:
        return "Pending"
    if status == DEDUP_SUGGESTION_STALE:
        return "Stale"
    return status.replace("_", " ").capitalize() if status else ""


def get_visible_releases_for_ai_dedup() -> list[dict]:
    """Visible releases of non-archived artists, ordered for candidate pairs."""
    conn = get_db()
    rows = conn.execute(
        """SELECT r.id, r.artist_id, a.name AS artist_name, r.title,
                  r.release_type, r.release_date, r.source, r.dedup_ignored,
                  r.mb_url, r.mbid
           FROM releases r
           JOIN artists a ON a.id = r.artist_id
           WHERE r.is_visible = 1 AND COALESCE(a.archived, 0) = 0
           ORDER BY r.artist_id, r.first_seen_at, r.id"""
    ).fetchall()
    return [dict(r) for r in rows]


def get_dedup_suggestion_pair_keys(artist_id: int) -> set[frozenset]:
    """Pair keys that already have a suggestion (any status) for this artist,
    so re-runs skip them regardless of hide/keeper direction."""
    conn = get_db()
    rows = conn.execute(
        "SELECT hide_release, keeper_release FROM dedup_suggestions "
        "WHERE artist_id = ?",
        (artist_id,),
    ).fetchall()
    return {frozenset((r["hide_release"], r["keeper_release"])) for r in rows}


def create_dedup_suggestion(artist_id: int, hide_release: int, keeper_release: int,
                            confidence: float, reason: str) -> int | None:
    """Insert a pending suggestion. Returns the row id, or None when this pair
    already has a suggestion (any status) for this artist."""
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO dedup_suggestions "
            "(artist_id, hide_release, keeper_release, confidence, reason, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (artist_id, hide_release, keeper_release, confidence, reason,
             DEDUP_SUGGESTION_PENDING, _now_iso()),
        )
    except sqlite3.IntegrityError:
        return None
    _maybe_commit()
    return cur.lastrowid


def get_dedup_suggestions(status: str | None = None) -> list[dict]:
    """Suggestions with both release rows and the artist name embedded."""
    conn = get_db()
    sql = (
        "SELECT s.id, s.artist_id, s.hide_release, s.keeper_release, s.confidence, "
        "s.reason, s.status, s.created_at, s.decided_at, a.name AS artist_name, "
        "hr.title AS hide_title, hr.release_type AS hide_type, "
        "hr.release_date AS hide_date, hr.source AS hide_source, "
        "kr.title AS keeper_title, kr.release_type AS keeper_type, "
        "kr.release_date AS keeper_date, kr.source AS keeper_source "
        "FROM dedup_suggestions s "
        "JOIN artists a ON a.id = s.artist_id "
        "JOIN releases hr ON hr.id = s.hide_release "
        "JOIN releases kr ON kr.id = s.keeper_release "
    )
    params: tuple = ()
    if status:
        sql += "WHERE s.status = ? "
        params = (status,)
    sql += "ORDER BY s.created_at DESC, s.id DESC"
    rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def get_dedup_suggestion(suggestion_id: int) -> dict | None:
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM dedup_suggestions WHERE id = ?", (suggestion_id,)
    ).fetchone()
    return dict(row) if row else None


def set_dedup_suggestion_status(suggestion_id: int, status: str):
    conn = get_db()
    conn.execute(
        "UPDATE dedup_suggestions SET status = ?, decided_at = ? WHERE id = ?",
        (status, _now_iso(), suggestion_id),
    )
    _maybe_commit()


def update_dedup_suggestion_direction(
    suggestion_id: int, hide_release: int, keeper_release: int
) -> bool:
    """Rewrite a suggestion's hide/keeper direction before it is confirmed.

    Returns False when the reversed pair already has another suggestion row
    (the UNIQUE constraint would be violated); callers can still hide the
    recomputed direction, leaving the old row untouched.
    """
    conn = get_db()
    try:
        conn.execute(
            "UPDATE dedup_suggestions SET hide_release = ?, keeper_release = ? "
            "WHERE id = ?",
            (hide_release, keeper_release, suggestion_id),
        )
    except sqlite3.IntegrityError:
        return False
    _maybe_commit()
    return True


def count_dedup_suggestions(status: str | None = None) -> int:
    conn = get_db()
    if status:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM dedup_suggestions WHERE status = ?",
            (status,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM dedup_suggestions"
        ).fetchone()
    return int(row["cnt"])


# --- Candidate pair decisions (dismissed "not a duplicate" / confirmed) ---
# Heuristic candidate cards have no dedup_suggestions row. Persisting their
# decisions here keeps opted-out pairs out of future candidate and AI runs,
# regardless of which release is the higher-priority (hide) copy.

def _dedup_pair_bounds(release_a: int, release_b: int) -> tuple[int, int]:
    a, b = int(release_a), int(release_b)
    return (a, b) if a < b else (b, a)


def get_dedup_pair_decision(
    artist_id: int, release_a: int, release_b: int
) -> dict | None:
    low, high = _dedup_pair_bounds(release_a, release_b)
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM dedup_pair_decisions "
        "WHERE artist_id = ? AND release_low = ? AND release_high = ?",
        (int(artist_id), low, high),
    ).fetchone()
    return dict(row) if row else None


def get_dedup_pair_decisions(artist_id: int | None = None) -> list[dict]:
    conn = get_db()
    if artist_id is not None:
        rows = conn.execute(
            "SELECT * FROM dedup_pair_decisions WHERE artist_id = ? "
            "ORDER BY id DESC",
            (int(artist_id),),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM dedup_pair_decisions ORDER BY id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_dedup_pair_decision_keys(artist_id: int) -> set[frozenset]:
    """Canonical unordered pair keys already decided for this artist."""
    conn = get_db()
    rows = conn.execute(
        "SELECT release_low, release_high FROM dedup_pair_decisions "
        "WHERE artist_id = ?",
        (int(artist_id),),
    ).fetchall()
    return {frozenset((r["release_low"], r["release_high"])) for r in rows}


def set_dedup_pair_decision(
    artist_id: int,
    release_a: int,
    release_b: int,
    decision: str,
    *,
    origin: str = "candidate_card",
    reason: str = "",
) -> int:
    """Record or replace one unordered pair's decision; returns the row id."""
    low, high = _dedup_pair_bounds(release_a, release_b)
    now = _now_iso()
    conn = get_db()
    conn.execute(
        "INSERT INTO dedup_pair_decisions "
        "(artist_id, release_low, release_high, decision, origin, reason, "
        "created_at, decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(artist_id, release_low, release_high) DO UPDATE SET "
        "decision = excluded.decision, origin = excluded.origin, "
        "reason = excluded.reason, decided_at = excluded.decided_at",
        (
            int(artist_id), low, high, str(decision), str(origin),
            str(reason or "")[:200], now, now,
        ),
    )
    _maybe_commit()
    row = conn.execute(
        "SELECT id FROM dedup_pair_decisions "
        "WHERE artist_id = ? AND release_low = ? AND release_high = ?",
        (int(artist_id), low, high),
    ).fetchone()
    return int(row["id"])


def clear_dedup_pair_decision(
    artist_id: int, release_a: int, release_b: int
) -> bool:
    """Remove one pair decision (undo); returns True when a row was removed."""
    low, high = _dedup_pair_bounds(release_a, release_b)
    conn = get_db()
    cur = conn.execute(
        "DELETE FROM dedup_pair_decisions "
        "WHERE artist_id = ? AND release_low = ? AND release_high = ?",
        (int(artist_id), low, high),
    )
    _maybe_commit()
    return cur.rowcount > 0


def clear_dedup_pair_decision_for_pair(release_a: int, release_b: int) -> bool:
    """Remove a pair decision when only the two release ids are known."""
    low, high = _dedup_pair_bounds(release_a, release_b)
    conn = get_db()
    cur = conn.execute(
        "DELETE FROM dedup_pair_decisions "
        "WHERE release_low = ? AND release_high = ?",
        (low, high),
    )
    _maybe_commit()
    return cur.rowcount > 0


def clear_dedup_pair_decisions_for_release(release_id: int) -> int:
    """Remove decisions involving one release (legacy undo without pair ids)."""
    rid = int(release_id)
    conn = get_db()
    cur = conn.execute(
        "DELETE FROM dedup_pair_decisions "
        "WHERE release_low = ? OR release_high = ?",
        (rid, rid),
    )
    _maybe_commit()
    return cur.rowcount
