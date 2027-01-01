"""Shared fixtures for the Music Release Tracker test suite.

The app uses a single module-level SQLite connection (db._conn) pointed at
db.DB_PATH. Isolating tests means pointing both at a throwaway database
*before* importing any module that reads settings, and restoring the original
values afterwards so a live app in the same process is untouched.
"""
from __future__ import annotations

import sqlite3
import sys
import uuid
import ctypes
import threading
from contextlib import nullcontext
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session", autouse=True)
def isolated_db():
    """Give the whole test session its own SQLite database under .pytest_cache."""
    import db

    orig_path, orig_conn = db.DB_PATH, db._conn
    orig_batch = db._batch_depth
    test_dir = ROOT / ".pytest_cache" / f"db-{uuid.uuid4().hex[:8]}"
    test_dir.mkdir(parents=True, exist_ok=True)
    db.DB_PATH = str(test_dir / "test.db")
    db._conn = None
    db._batch_depth = 0
    db.init_db()
    try:
        yield db
    finally:
        if db._conn is not None:
            db._conn.close()
        db.DB_PATH, db._conn = orig_path, orig_conn
        db._batch_depth = orig_batch


@pytest.fixture(autouse=True)
def clean_state(isolated_db):
    """Reset rows and settings between tests."""
    conn = isolated_db.get_db()
    for table in (
        "releases", "artists", "api_cache", "meta",
        "dedup_suggestions", "dedup_pair_decisions",
    ):
        conn.execute(f"DELETE FROM {table}")
    conn.commit()
    isolated_db._lower_cache.clear()
    yield
    conn.rollback()


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def api_client(isolated_db, monkeypatch):
    """ASGI TestClient with the app's lifespan disabled.

    The app is designed around one SQLite connection owned by the main event
    loop thread; TestClient dispatches requests through a portal thread.
    Startup work is tested separately, here we only allow cross-thread access
    to that connection so endpoint behavior can be exercised directly.
    """
    from fastapi.testclient import TestClient
    import app

    original_lifespan = app.app.router.lifespan_context
    app.app.router.lifespan_context = lambda _: nullcontext()

    # sqlite3.Connection.check_same_thread is a read-only C attribute. In
    # CPython 3.13 the connection's thread id lives at PyObject offset 60
    # (unsigned 32-bit). TestClient dispatches through a portal thread; keep
    # the field synchronized to whichever thread is running the current request
    # by patching sqlite3.connect to return a wrapper whose execute/cursor/
    # commit/rollback/update methods set the connection's thread id first.
    conn = isolated_db.get_db()
    tid_field = ctypes.c_uint32.from_address(id(conn) + 60)

    class _ThreadAgileConnection:
        def __init__(self, real):
            object.__setattr__(self, "_real", real)

        def __getattr__(self, name):
            attr = getattr(self._real, name)
            if not callable(attr):
                return attr

            def _call(*args, **kwargs):
                tid_field.value = threading.get_ident() & 0xFFFFFFFF
                return attr(*args, **kwargs)

            return _call

    orig_get_db = isolated_db.get_db
    monkeypatch.setattr(isolated_db, "get_db", lambda: _ThreadAgileConnection(orig_get_db()))
    monkeypatch.setattr(app.db, "get_db", isolated_db.get_db)
    try:
        with TestClient(app.app, raise_server_exceptions=True) as c:
            yield c
    finally:
        app.app.router.lifespan_context = original_lifespan
        tid_field.value = threading.get_ident() & 0xFFFFFFFF


@pytest.fixture
def artist(isolated_db):
    """Factory: insert one artist and return its row dict."""
    counter = [0]

    def make(name="Test Artist", **kwargs):
        counter[0] += 1
        mbid = kwargs.pop("mbid", f"test-artist-{counter[0]}")
        return dict(isolated_db.add_artist(mbid=mbid, name=name, **kwargs))

    return make


@pytest.fixture
def release(isolated_db):
    """Factory: insert one release and return its full row dict."""
    counter = [0]

    def make(artist_id, title="Test Release", source="musicbrainz",
             release_type="Album", release_date="2026-01-15", **kwargs):
        counter[0] += 1
        mbid = kwargs.pop("mbid", f"test-release-{counter[0]}")
        rid = isolated_db.add_release(
            mbid=mbid, artist_id=artist_id, title=title,
            release_type=release_type, release_date=release_date,
            source=source, return_id=True, **kwargs,
        )
        return dict(isolated_db.get_db().execute(
            "SELECT * FROM releases WHERE id = ?", (rid,)).fetchone())

    return make
