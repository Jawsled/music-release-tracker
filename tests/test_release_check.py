"""Check release streams, run exclusivity, and pause/resume state."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

import app as public_app
from mrt_app import releases, services


class _AsgiClient:
    """Drive the real ASGI app without TestClient's internal thread portal."""

    def __init__(self, asgi_app):
        self.app = asgi_app

    async def send(self, method, path, *, query=None, disconnect=None, before_request=None):
        query_string = b""
        if query is not None:
            url = httpx.URL(path, params=query)
            path, query_string = url.path, url.query
        request = {"type": "http.request", "body": b"", "more_body": False}
        chunks, trailers, started = [], [], None

        local_disconnect = disconnect
        disconnected = False

        async def receive():
            nonlocal request, local_disconnect, disconnected
            if request is not None:
                incoming, request = request, None
                return incoming
            if local_disconnect is not None:
                await local_disconnect.wait()
                local_disconnect = None
            if not disconnected:
                disconnected = True
                return {"type": "http.disconnect"}
            await asyncio.Future()  # A real server allows the app to finish its cleanup.

        sent_body = asyncio.Event()

        async def send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = message
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                trailers.extend(message.get("trailers", []))
                if message.get("body"):
                    sent_body.set()

        scope = {
            "type": "http", "asgi": {"version": "3.0"},
            "http_version": "1.1", "method": method, "scheme": "http",
            "path": path.split("?", 1)[0], "raw_path": path.encode("ascii"),
            "query_string": query_string, "root_path": "",
            "headers": [(b"host", b"testserver")],
            "client": ("127.0.0.1", 123), "server": ("testserver", 80),
        }
        if before_request is not None:
            await before_request(httpx.Request(method, "http://testserver" + path, params=query))
        streaming = asyncio.create_task(self.app(scope, receive, send))
        try:
            await asyncio.wait({streaming, asyncio.create_task(sent_body.wait())}, return_when=asyncio.FIRST_COMPLETED)
            if disconnect is not None and disconnect.is_set():
                local_disconnect = None
                disconnect = None
                await asyncio.sleep(0)
            await streaming
        finally:
            if not streaming.done():
                streaming.cancel()
                await asyncio.gather(streaming, return_exceptions=True)
        return httpx.Response(started["status"], headers=started["headers"],
                              content=b"".join(chunks), extensions={"trailers": trailers})

    def get(self, path, query=None, **kwargs):
        return self.send("GET", path, query=query, **kwargs)


@pytest.fixture(autouse=True)
def reset_check_runtime(isolated_db):
    state, task = services._release_check_state, services._release_check_task
    backup = dict(state)
    reset_fields = {
        key: value.copy() if isinstance(value, (dict, list)) else value
        for key, value in backup.items()
    }

    def reset():
        state.clear()
        state.update({
            k: v.copy() if isinstance(v, (dict, list)) else v
            for k, v in reset_fields.items()
        })
        services._release_check_task = None
        services._scan_activity["active"] = 0

    reset()
    yield reset
    services._release_check_task = task
    state.clear()
    state.update(backup)


def _use_events(monkeypatch, events, *, paused=None, calls=None):
    async def iterate(**kwargs):
        (calls if calls is not None else []).append(kwargs)
        for event in events:
            if paused is not None and paused.is_set():
                try:
                    await paused.wait()
                    paused.clear()
                except asyncio.CancelledError:
                    return
            yield event

    monkeypatch.setattr(releases, "_iter_check_events", iterate)


def _sse(response):
    payload = response.content.decode("utf-8")
    assert payload.endswith("\n\n"), payload
    return [json.loads(line.removeprefix("data: ")) for line in payload.splitlines() if line]


def test_check_stream_requires_own_release_check_task_setup():
    # `app.py` is the old verification-script import path; it must not shadow
    # the real task object with a missing-name proxy from the split router.
    assert public_app._release_check_task is services._release_check_task
    assert public_app.releases.check_releases is releases.check_releases


@pytest.mark.anyio
async def test_ui_check_streams_done_and_persists_result(api_client, monkeypatch):
    events = [
        {"type": "progress", "completed": 1, "total": 2, "message": "Checked 1 of 2"},
        {"type": "warning", "message": "Artist two: upstream timeout"},
        {"type": "done", "message": "Check finished", "summary": [{"artist": "New Artist", "new_releases": ["New EP"]}],
         "failed": ["Artist two"], "failed_ids": [22], "selected_failed_ids": []},
    ]
    calls = []
    _use_events(monkeypatch, events, calls=calls)
    client = _AsgiClient(api_client.app)
    async with asyncio.timeout(2):
        response = await client.get("/api/check", {"skip": 1})
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/event-stream; charset=utf-8"
    assert "content-encoding" not in response.headers
    streamed = _sse(response)
    assert [event["type"] for event in streamed] == ["progress", "warning", "done"]
    assert streamed[0] == events[0]
    assert calls == [{"skip": 1, "artist_id": None, "favorites": False, "failed_ids": None}]
    run_id = services._release_check_state["run_id"]
    assert streamed[-1]["run_id"] == run_id
    status = api_client.get("/api/check/status").json()
    assert status["running"] is False
    assert status["run_id"] == run_id
    assert status["summary"] == events[-1]["summary"]
    assert status["total_new"] == 1
    assert status["completed"] == status["total"] == 2
    assert status["failed"] == ["Artist two"]
    assert status["failed_ids"] == [22]
    assert services._scan_activity["active"] == 0

    next_run = await client.get("/api/check")
    assert _sse(next_run)[-1]["run_id"] == run_id + 1
    assert services._release_check_state["running"] is False
    assert services._scan_activity["active"] == 0


@pytest.mark.anyio
async def test_assistant_check_success_is_mirrored_and_blocks_duplicate_runs(
    isolated_db, artist, monkeypatch
):
    one, two = artist("One"), artist("Two")
    public_app._release_check_task = None  # Verifies compatibility assignment too.
    assert services._release_check_task is None
    for index, item in enumerate((one, two)):
        isolated_db.add_release(
            mbid=f"found-{index}", artist_id=item["id"], title=f"New Release {item['id']}",
            release_type="Single", release_date="2026-01-01",
            source="itunes", notified=0, return_id=True,
        )
    started, release = asyncio.Event(), asyncio.Event()
    received = []

    async def check(artist):
        started.set()
        await release.wait()
        title = f"New Release {artist['id']}"
        row = isolated_db.get_db().execute(
            "SELECT id FROM releases WHERE artist_id = ? AND title = ?",
            (artist["id"], title),
        ).fetchone()
        assert row is not None
        return [(row["id"], title)], ""

    async def scan(**kwargs):
        received.append(kwargs)
        services._scan_activity["active"] += 1
        try:
            # Check the real scan while stubbing only network access.
            async for event in services._iter_check_events_impl(**kwargs):
                yield event
        finally:
            services._scan_activity["active"] -= 1

    async def no_webhook(*args):
        return {"hidden": 0, "restored": 0, "total_hidden": 0}

    monkeypatch.setattr(services, "_check_one_artist", check)
    monkeypatch.setattr(services, "_iter_check_events", scan)
    monkeypatch.setattr(services, "_dedupe_releases", no_webhook)
    monkeypatch.setattr(services, "_notify_release_day", no_webhook, raising=False)
    client = _AsgiClient(public_app.app)
    try:
        async with asyncio.timeout(3):
            result = await services._assistant_run_release_check(wait_seconds=0)
            assert result["started"] is True and result["running"] is True
            assert services._release_check_task is not None
            status = await public_app._assistant_release_check_status(wait_seconds=0)
            assert status["running"] is True and status["complete"] is False
            await started.wait()
            status = (await client.get("/api/check/status")).json()
            assert status["source"] == "assistant" and status["running"] is True
            assert status["total_new"] == 0 and status["failed"] == []
            assert services._scan_activity["active"] == 1
            idle = asyncio.create_task(services._wait_for_scan_idle(0.01))
            await asyncio.sleep(0.03)
            assert not idle.done(), "Dependent background work must wait for the check to finish"
            assert services._start_background_release_check() is False
            conflict = _sse(await client.get("/api/check"))
            assert len(conflict) == 1 and conflict[0]["type"] == "error"
            assert "still running" in conflict[0]["message"]
            assert services._release_check_state["run_id"] == status["run_id"]
            assert not services._release_check_task.done()
            release.set()
            await idle
            await services._wait_release_check(3)
            status = (await client.get("/api/check/status")).json()
            assert status["running"] is False and status["total_new"] == 2
            assert len(status["summary"]) == 2 and status["failed"] == []
            assert services._release_check_task is None
            assert services._release_check_tool_payload()["complete"] is True
    finally:
        release.set()
        if services._release_check_task is not None:
            await asyncio.gather(services._release_check_task, return_exceptions=True)


@pytest.mark.anyio
async def test_pause_marks_idle_and_resume_records_selected_failed_ids(api_client, monkeypatch):
    events = [{"type": "done", "summary": [], "failed": [14], "failed_ids": [14],
               "message": "Done"}]
    gate = asyncio.Event()
    entered = asyncio.Event()

    async def scan(**kwargs):
        entered.set()
        await gate.wait()
        for event in events:
            yield event

    monkeypatch.setattr(releases, "_iter_check_events", scan)
    client = _AsgiClient(api_client.app)
    params = {"skip": 1, "failed_ids": [12, 14]}

    async def before_request(request):
        assert request.url.params.multi_items() == [
            ("skip", "1"), ("failed_ids", "12"), ("failed_ids", "14"),
        ]

    disconnect = asyncio.Event()

    async def pause():
        await entered.wait()
        disconnect.set()
        await asyncio.sleep(0)
        gate.set()  # Even if iteration wakes, it must not emit a done event after pause.

    pausing = asyncio.create_task(pause())

    async with asyncio.timeout(2):
        try:
            first = await client.get("/api/check", params, before_request=before_request, disconnect=disconnect)
        finally:
            gate.set()
            await pausing
    assert first.status_code == 200 and not first.content
    assert services._release_check_state["running"] is False
    assert services._release_check_state["message"] == "Check was stopped before finishing."
    assert services._scan_activity["active"] == 0
    status = api_client.get("/api/check/status").json()
    assert status["running"] is False and status["scope"] == "failed"
    assert status["artist_name"] == ""
    assert status["selected_failed_ids"] == [12, 14]

    async with asyncio.timeout(2):
        resumed = await client.get("/api/check", params)
    assert _sse(resumed)[-1]["failed_ids"] == [14]
    assert services._release_check_state["running"] is False
    assert services._scan_activity["active"] == 0


@pytest.mark.anyio
async def test_stream_failure_does_not_jump_run_id_or_leave_waiters_running(api_client, monkeypatch):
    async def broken(**kwargs):
        yield {"type": "progress", "completed": 1, "total": 2, "message": "One finished"}
        raise RuntimeError("unexpected scan failure")

    monkeypatch.setattr(releases, "_iter_check_events", broken)
    client = _AsgiClient(api_client.app)
    with pytest.raises(ExceptionGroup) as caught:
        async with asyncio.timeout(2):
            await client.get("/api/check")
    assert [exception for exception in caught.value.exceptions
            if isinstance(exception, RuntimeError) and "unexpected scan failure" in str(exception)]
    assert services._release_check_state["running"] is False
    assert services._scan_activity["active"] == 0
    assert services._release_check_state["completed"] == 1
    status = api_client.get("/api/check/status").json()
    assert status["error"] == ""  # The failure is visible, not a fabricated successful result.
    assert status["running"] is False
