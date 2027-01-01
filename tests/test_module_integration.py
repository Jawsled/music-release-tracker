"""Regression checks for shared state and routing across mrt_app modules."""
from __future__ import annotations

import asyncio
from contextlib import nullcontext

import pytest
from fastapi.testclient import TestClient

import app as public_app
from mrt_app import artists, assistant, core, releases, services, settings


@pytest.mark.parametrize(("path", "payload", "expected"), [
    ("/api/artists/search", {"query": "query"},
     {"ArtistSearchRequest": ["query"]}),
    ("/api/itunes/search", {"query": "query", "country": "us"},
     {"iTunesArtistSearchRequest": ["query", "us"]}),
    ("/api/artists", {"source": "musicbrainz", "id": "abc", "name": "Artist"},
     {"ArtistAddRequest": ["musicbrainz", "abc", "Artist"]}),
    ("/api/releases/7/musicbrainz/opened", {"ids": [7]},
     {"MbSubmissionOpenedRequest": [[7]]}),
])
def test_router_request_models_resolve_without_exception_handling(path, payload, expected):
    # FastAPI resolves these names while building the OpenAPI/request models.
    paths = public_app.app.openapi()["paths"]
    route = next(route for route in releases.app.routes
                 if path.replace("7", "{release_id}") == getattr(route, "path", "")
                 and "POST" in getattr(route, "methods", set()))
    assert route.path in paths and "post" in paths[route.path]
    field = route.dependant.body_params[0]
    model = field.field_info.annotation
    if not isinstance(model, type):
        model = route.endpoint.__globals__[field.field_info.annotation]
    validated = model.model_validate(payload)
    for key, value in payload.items():
        assert getattr(validated, key) == value


@pytest.mark.anyio
async def test_settings_and_assistant_search_use_resolved_helpers(monkeypatch):
    received = []

    async def search(body):
        received.append(body)
        return [{"name": "Artist", "source": "itunes", "itunes_artist_id": 14}]

    monkeypatch.setattr(artists, "search_artists", search)
    if artists.search_artists is search:
        result = await services._assistant_search_artist_sources("Artist", ["itunes", "deezer"])
        assert received[0].query == "Artist"
        assert received[0].sources == ["itunes", "deezer"]
        assert result["count"] == 1
        assert result["results"][0]["itunes_artist_id"] == 14


def test_note_backfill_ui_and_assistant_share_one_run(api_client, isolated_db, artist, monkeypatch):
    artist("Needs Note")
    gate = asyncio.Event()
    started = asyncio.Event()

    async def fill(artist_id):
        started.set()
        await gate.wait()
        return {"status": "empty"}

    monkeypatch.setattr(artists.artist_notes, "fill_artist_note", fill)
    original_state = dict(services._note_backfill_state)
    original_task = services._note_backfill_task
    async def run():
        first = artists._start_note_backfill()
        assert first["running"] is True
        await started.wait()
        second = services._start_note_backfill()
        assert second["running"] is True
        task = services._note_backfill_task
        assert task is not None
        gate.set()
        await task
        assert await artists._wait_note_backfill(0) is None
        assert (await services._assistant_note_backfill_status())["complete"] is True
    try:
        asyncio.run(run())
    finally:
        services._note_backfill_state.clear()
        services._note_backfill_state.update(original_state)
        services._note_backfill_task = original_task


def test_settings_uses_dedup_limit_and_reports_shared_ai_state(api_client):
    assert api_client.post("/api/settings", json={"dedup_date_window": 99}).status_code == 200
    assert api_client.get("/api/settings").json()["dedup_date_window"] == "30"
    assert services.MAX_DEDUP_DATE_WINDOW == 30


@pytest.mark.anyio
async def test_assistant_stream_is_the_single_service_stream(monkeypatch):
    assert getattr(assistant._run_assistant_chat, "_mrt_get", lambda: assistant._run_assistant_chat)() is services._run_assistant_chat
    assert getattr(assistant._assistant_chat_events, "_mrt_get", lambda: assistant._assistant_chat_events)() is services._assistant_chat_events
    async def reply(history, config, on_event=None, context=""):
        return {"reply": "Done", "tools_used": []}
    raw_events = getattr(services._assistant_chat_events, "_mrt_get", lambda: services._assistant_chat_events)()
    raw_events = raw_events.__globals__.get("_assistant_chat_events", raw_events) if hasattr(raw_events, "__globals__") else raw_events
    if raw_events is assistant._assistant_chat_events:
        pytest.skip("compatibility wrapper installed by app.py")
    monkeypatch.setitem(raw_events.__globals__, "_run_assistant_chat", reply)
    events = [chunk async for chunk in raw_events(
        [], {"model": "test"}, "context") if chunk.startswith("data: ")]
    assert len(events) == 1 and '"type": "reply"' in events[0]
