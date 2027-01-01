"""FastAPI endpoint tests (no network, no live server)."""
from __future__ import annotations

import app
import db


def test_index_and_static(api_client):
    r = api_client.get("/")
    assert r.status_code == 200
    assert "Music Release Tracker" in r.text
    assert api_client.get("/static/js/core.js").status_code == 200


def test_artists_and_releases_crud(api_client, artist, release):
    a = artist(name="Alpha")
    rel = release(a["id"], title="First Album", release_type="Album")

    r = api_client.get("/api/artists")
    assert r.status_code == 200
    assert any(x["id"] == a["id"] for x in r.json())

    r = api_client.get("/api/releases")
    assert r.status_code == 200
    assert r.headers["x-total-count"] == "1"
    assert r.json()[0]["id"] == rel["id"]

    assert api_client.post(f"/api/releases/{rel['id']}/seen").json()["status"] == "ok"
    assert api_client.post(f"/api/releases/{rel['id']}/hide").json()["status"] == "hidden"
    assert api_client.post(f"/api/releases/{rel['id']}/unhide").json()["status"] == "visible"
    assert api_client.post(f"/api/artists/{a['id']}/favorite", json={"favorite": True}).json()["status"] == "ok"
    assert api_client.post(f"/api/artists/{a['id']}/archive", json={"archived": True}).json()["status"] == "ok"


def test_settings_hide_secrets(api_client):
    db.set_setting("llm_api_key", "super-secret-key")
    db.set_setting("webhook_secret", "super-secret-hook")
    data = api_client.get("/api/settings").json()
    assert data["llm_api_key"] == ""
    assert data["llm_api_key_set"] == "1"
    assert data["webhook_secret"] == ""
    assert data["webhook_secret_set"] == "1"
    assert "super-secret" not in str(data)


def test_save_settings_validation(api_client):
    assert api_client.post("/api/settings", json={"port": "99999"}).json()["status"] == "ok"
    assert db.get_all_settings().get("port") != "99999"
    assert api_client.post("/api/settings", json={"llm_base_url": "ftp://bad"}).json()["status"] == "ok"
    assert db.get_all_settings().get("llm_base_url") != "ftp://bad"
    assert api_client.post("/api/settings", json={"webhook_on_scan": True}).json()["status"] == "ok"
    assert db.get_all_settings()["webhook_on_scan"] == "1"


def test_import_artists_rejects_bad_json_shapes(api_client):
    for payload in (b"[]", b'{"artists": null}', b'{"artists": 42}'):
        r = api_client.post(
            "/api/artists/import",
            files={"file": ("artists.json", payload, "application/json")},
        )
        assert r.status_code == 200
        assert r.json()["status"] == "error", payload


def test_import_artists_valid(api_client):
    payload = b'{"artists": [{"name": "Imported Artist", "mbid": "imp-1"}]}'
    r = api_client.post(
        "/api/artists/import",
        files={"file": ("artists.json", payload, "application/json")},
    )
    assert r.json()["status"] == "ok"
    assert r.json()["added"] == 1
    assert api_client.get("/api/artists").json()[0]["name"] == "Imported Artist"


def test_calendar_ics(api_client, artist, release):
    a = artist(name="Cal Artist")
    release(a["id"], title="Future Drop", release_date="2099-06-01")
    r = api_client.get("/api/calendar.ics")
    assert r.status_code == 200
    assert "BEGIN:VCALENDAR" in r.text
    assert "Future Drop" in r.text


def test_artwork_download_rejects_unknown_host(api_client):
    r = api_client.get("/api/artwork/download", params={
        "source": "itunes", "artwork_url": "https://evil.example/x.jpg",
    })
    assert r.status_code == 404


def test_startup_entrypoint_and_core_helpers():
    """Regression: app.py __main__ must resolve port helpers via mrt_app.core."""
    from mrt_app import core

    assert core._preferred_port() >= core.MIN_PORT
    assert core.MIN_PORT <= core._find_free_port(core.DEFAULT_PORT) <= core.MAX_PORT
    assert callable(core.run)
    assert app._preferred_port is core._preferred_port
    assert app._find_free_port is core._find_free_port
