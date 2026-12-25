"""Verification script for webhook notifications + AI dedup suggestions.

Run from the repo root:
    & .venv-run\\Scripts\\python.exe verify_webhook_dedup.py

Exercises webhook.py, the webhook/AI-dedup endpoints in app.py, and
dedup_ai.py against an isolated SQLite database with stubbed HTTP (httpx)
and stubbed LLM (llm.chat). Exits non-zero if any check fails.
"""
import asyncio
import json
import os
import shutil
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.getcwd())

# --- Isolate the DB BEFORE importing db/app consumers ---
_tmpdir = os.path.join(os.getcwd(), ".tmp-verify")
shutil.rmtree(_tmpdir, ignore_errors=True)
os.makedirs(_tmpdir, exist_ok=True)
import db  # noqa: E402

db.DB_PATH = os.path.join(_tmpdir, "verify.db")
db._conn = None
db.init_db()

import app  # noqa: E402
import cache  # noqa: E402
import webhook  # noqa: E402
import dedup_ai  # noqa: E402
import llm  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(name)


# ---------- stubs ----------

class _FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code


class _FakeClient:
    def __init__(self, fx):
        self._fx = fx

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, headers=None):
        self._fx.attempts.append(
            {"url": url, "json": json, "headers": dict(headers or {})})
        outcome = self._fx.outcomes.pop(0) if self._fx.outcomes else 200
        if isinstance(outcome, BaseException):
            raise outcome
        return _FakeResponse(outcome)


class _FakeHttpx:
    def __init__(self):
        self.attempts = []
        self.outcomes = []

    def reset(self, outcomes=None):
        self.attempts.clear()
        self.outcomes = list(outcomes or [])

    def AsyncClient(self, timeout=None):  # noqa: N802 - mimic module attr
        return _FakeClient(self)


fx = _FakeHttpx()
webhook.httpx = fx
webhook.WEBHOOK_RETRY_BACKOFF_S = (0.0, 0.0)

LLM_VERDICTS = {}      # (a_id, b_id) -> verdict overrides
LLM_MODE = ["normal"]  # normal | malformed | raise


async def fake_chat(messages, *, tools=None, config=None, temperature=0.2,
                    max_tokens=None, response_format=None, **kwargs):
    if LLM_MODE[0] == "raise":
        raise llm.LLMError("boom")
    if LLM_MODE[0] == "malformed":
        return {"content": "Sorry, I cannot help with that.", "finish_reason": "stop"}
    data = json.loads(messages[-1]["content"])
    out = []
    for p in data["pairs"]:
        a_id, b_id = p["a"]["id"], p["b"]["id"]
        verdict = dict(LLM_VERDICTS.get((a_id, b_id), {}))
        verdict.setdefault("id", p["id"])
        verdict.setdefault("duplicate", True)
        verdict.setdefault("keeper", dedup_ai._fallback_keeper(p)["id"])
        verdict.setdefault("reason", "Same release ingested twice.")
        verdict.setdefault("confidence", 0.9)
        out.append(verdict)
    return {"content": json.dumps({"pairs": out})}


llm.chat = fake_chat

# ---------- fixtures helpers ----------

_mbid_counter = [0]


def mk_artist(name):
    slug = name.lower().replace(" ", "-")
    return db.add_artist(mbid=f"vfy-artist-{slug}", name=name)["id"]


def mk_release(source, title, rtype, rdate, artist_id, **kw):
    _mbid_counter[0] += 1
    mbid = kw.pop("mbid", f"vfy-{source}-{_mbid_counter[0]}")
    return db.add_release(
        mbid=mbid,
        artist_id=artist_id,
        title=title,
        release_type=rtype,
        release_date=rdate,
        notified=1,
        source=source,
        return_id=True,
        **kw,
    )


def rel_row(rid):
    return dict(db.get_db().execute(
        "SELECT * FROM releases WHERE id = ?", (rid,)).fetchone())


def set_title(rid, title):
    conn = db.get_db()
    conn.execute("UPDATE releases SET title = ? WHERE id = ?", (title, rid))
    conn.commit()


def suggestions_for(artist_id):
    return [s for s in db.get_dedup_suggestions() if s["artist_id"] == artist_id]


def reset_webhook_settings():
    db.set_setting("webhook_url", "")
    db.set_setting("webhook_secret", "")
    db.set_setting("webhook_on_scan", "0")
    db.set_setting("webhook_release_day", "0")


# =====================================================================
print("\n=== 1. webhook config + payload building ===")
# =====================================================================
reset_webhook_settings()
cfg = webhook.get_webhook_config()
check("defaults: url empty", cfg["url"] == "", repr(cfg["url"]))
check("defaults: secret empty", cfg["secret"] == "")
check("defaults: toggles off", cfg["on_scan"] is False and cfg["release_day"] is False)
check("defaults: not enabled", webhook.webhook_enabled() is False)

db.set_setting("webhook_url", "  https://example.com/hook  ")
db.set_setting("webhook_secret", "  s3cret  ")
db.set_setting("webhook_on_scan", "1")
db.set_setting("webhook_release_day", "0")
cfg = webhook.get_webhook_config()
check("config strips url", cfg["url"] == "https://example.com/hook", repr(cfg["url"]))
check("config strips secret", cfg["secret"] == "s3cret", repr(cfg["secret"]))
check("config on_scan parsed", cfg["on_scan"] is True)
check("config release_day parsed", cfg["release_day"] is False)
check("enabled when url set", webhook.webhook_enabled() is True)

row_mb_url = {"mb_url": "https://mb.example/x", "mbid": "", "source": "itunes"}
check("release_url: mb_url wins",
      webhook.release_url(row_mb_url) == "https://mb.example/x")
row_mb = {"mb_url": "", "source": "musicbrainz", "mbid": "abc-123"}
check("release_url: mb release-group",
      webhook.release_url(row_mb) == "https://musicbrainz.org/release-group/abc-123")
row_ws = {"mb_url": "   ", "source": "musicbrainz", "mbid": "abc-123"}
check("release_url: whitespace mb_url falls through",
      webhook.release_url(row_ws) == "https://musicbrainz.org/release-group/abc-123")
row_other = {"mb_url": "", "source": "itunes", "mbid": "abc-123"}
check("release_url: non-mb empty", webhook.release_url(row_other) == "")

payload_row = {
    "id": 7, "artist_name": "Payload Artist", "title": "Test Title",
    "release_type": "Album", "release_date": "2024-01-01",
    "source": "musicbrainz", "mb_url": "", "mbid": "mb-7",
}
pl = webhook.build_payload("scan", [payload_row])
check("payload envelope keys",
      set(pl.keys()) == {"event", "app", "timestamp", "total", "releases"})
check("payload event/app/total",
      pl["event"] == "scan" and pl["app"] == "music-release-tracker" and pl["total"] == 1)
check("payload timestamp is str", isinstance(pl["timestamp"], str))
item = pl["releases"][0]
check("payload item whitelist",
      set(item.keys()) == {"release_id", "artist", "title", "release_type",
                           "release_date", "source", "url"})
check("payload item values",
      item["release_id"] == 7 and item["artist"] == "Payload Artist"
      and item["title"] == "Test Title" and item["release_type"] == "Album"
      and item["release_date"] == "2024-01-01" and item["source"] == "musicbrainz"
      and item["url"] == "https://musicbrainz.org/release-group/mb-7")

tp = webhook.test_payload()
check("test payload event", tp["event"] == "test" and tp["total"] == 1)
check("test payload canned release",
      tp["releases"][0]["title"] == "Sample Release"
      and tp["releases"][0]["artist"] == "Sample Artist"
      and tp["releases"][0]["release_id"] == 0)

# =====================================================================
print("\n=== 2. post_webhook delivery / retry / overrides ===")
# =====================================================================
fx.reset([200])
status, detail = asyncio.run(webhook.post_webhook("scan", [payload_row]))
check("2xx success", status == 200 and detail == "", f"{status} {detail}")
check("2xx one attempt", len(fx.attempts) == 1)
check("2xx target url", fx.attempts[0]["url"] == "https://example.com/hook")
check("2xx payload event", fx.attempts[0]["json"]["event"] == "scan")

fx.reset([500, 200])
status, detail = asyncio.run(webhook.post_webhook("scan", []))
check("5xx then 2xx", status == 200 and detail == "", f"{status} {detail}")
check("5xx retried once", len(fx.attempts) == 2)

fx.reset([404])
status, detail = asyncio.run(webhook.post_webhook("scan", []))
check("4xx no retry", status == 404 and detail == "HTTP 404", f"{status} {detail}")
check("4xx single attempt", len(fx.attempts) == 1)

fx.reset([301])
status, detail = asyncio.run(webhook.post_webhook("scan", []))
check("3xx no retry", status == 301 and detail == "HTTP 301", f"{status} {detail}")
check("3xx single attempt", len(fx.attempts) == 1)

fx.reset([RuntimeError("down")] * 3)
status, detail = asyncio.run(webhook.post_webhook("scan", []))
check("network errors exhausted", status == 0 and detail == "RuntimeError: down",
      f"{status} {detail}")
check("3 attempts on exhaustion", len(fx.attempts) == 3)

fx.reset([200])
asyncio.run(webhook.post_webhook("scan", []))
check("secret header present when set",
      fx.attempts[0]["headers"].get(webhook.SECRET_HEADER) == "s3cret")
check("content-type always json",
      fx.attempts[0]["headers"].get("Content-Type") == "application/json")
db.set_setting("webhook_secret", "")
fx.reset([200])
asyncio.run(webhook.post_webhook("scan", []))
check("secret header absent when empty",
      webhook.SECRET_HEADER not in fx.attempts[0]["headers"])
db.set_setting("webhook_secret", "s3cret")

fx.reset([200])
asyncio.run(webhook.post_webhook("scan", [], url="https://ov.example/h", secret="ov"))
check("explicit url override", fx.attempts[0]["url"] == "https://ov.example/h")
check("explicit secret override",
      fx.attempts[0]["headers"].get(webhook.SECRET_HEADER) == "ov")

db.set_setting("webhook_url", "")
fx.reset([200])
status, detail = asyncio.run(webhook.post_webhook("scan", []))
check("no url -> no send",
      status == 0 and detail == "No webhook URL configured" and not fx.attempts,
      f"{status} {detail}")
db.set_setting("webhook_url", "  https://example.com/hook  ")

# =====================================================================
print("\n=== 3. spawn_webhook fire-and-forget ===")
# =====================================================================
db.set_setting("webhook_url", "")
check("spawn disabled -> False", webhook.spawn_webhook("scan", [payload_row]) is False)
db.set_setting("webhook_url", "https://example.com/hook")
check("spawn without running loop -> False",
      webhook.spawn_webhook("scan", [payload_row]) is False)

fx.reset([200])


async def _spawn_case():
    return webhook.spawn_webhook("scan", [payload_row], label="verify")


spawned = asyncio.run(_spawn_case())
check("spawn in loop -> True", spawned is True)
check("spawn delivered one POST", len(fx.attempts) == 1)
if fx.attempts:
    sent = fx.attempts[0]["json"]
    check("spawn payload event scan",
          sent.get("event") == "scan" and sent.get("total") == 1
          and sent["releases"][0]["artist"] == "Payload Artist")

# =====================================================================
print("\n=== 4. POST /api/webhook/test endpoint ===")
# =====================================================================
db.set_setting("webhook_url", "")
resp = asyncio.run(app.test_webhook())
check("test endpoint no url -> 400",
      isinstance(resp, JSONResponse) and resp.status_code == 400)
check("test endpoint no url message",
      json.loads(resp.body)["message"] == "Set a webhook URL first.")

db.set_setting("webhook_url", "https://example.com/hook")
db.set_setting("webhook_secret", "s3cret")
fx.reset([200])
resp = asyncio.run(app.test_webhook())
check("test endpoint 2xx ok", resp == {"status": "ok", "http_status": 200}, repr(resp))
check("test endpoint sent event test",
      len(fx.attempts) == 1 and fx.attempts[0]["json"]["event"] == "test"
      and fx.attempts[0]["json"]["releases"][0]["title"] == "Sample Release")
check("test endpoint secret header",
      fx.attempts[0]["headers"].get(webhook.SECRET_HEADER) == "s3cret")

fx.reset([500, 500, 500])
resp = asyncio.run(app.test_webhook())
check("test endpoint 5xx -> 502",
      isinstance(resp, JSONResponse) and resp.status_code == 502)
check("test endpoint 5xx message",
      "HTTP 500" in json.loads(resp.body)["message"])

# =====================================================================
print("\n=== 5. release-day catch-up notifier ===")
# =====================================================================
today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
main_artist = mk_artist("2hollis")
due_id = mk_release("musicbrainz", "Release Day Record", "Album", today, main_artist)
due_rows = db.get_releases_due_today()
check("one row due today", len(due_rows) == 1 and due_rows[0]["id"] == due_id,
      f"{len(due_rows)} due")
check("due row has artist_name", due_rows[0].get("artist_name") == "2hollis")

db.set_setting("webhook_release_day", "0")
fx.reset([200])
asyncio.run(app._notify_release_day())
check("release-day disabled: no POST", not fx.attempts)
check("release-day disabled: flag untouched",
      rel_row(due_id)["release_day_notified"] == 0)

db.set_setting("webhook_release_day", "1")
fx.reset([200])
asyncio.run(app._notify_release_day())
check("release-day enabled: one POST", len(fx.attempts) == 1)
if fx.attempts:
    sent = fx.attempts[0]["json"]
    check("release-day payload",
          sent.get("event") == "release_day" and sent.get("total") == 1
          and sent["releases"][0]["artist"] == "2hollis"
          and sent["releases"][0]["title"] == "Release Day Record")
check("release-day success marks notified",
      rel_row(due_id)["release_day_notified"] == 1)

due_id2 = mk_release("musicbrainz", "Release Day Fail", "Album", today, main_artist)
fx.reset([503, 503, 503])
asyncio.run(app._notify_release_day())
check("release-day failure retried 3x", len(fx.attempts) == 3)
check("release-day failure leaves flag 0",
      rel_row(due_id2)["release_day_notified"] == 0)
db.set_setting("webhook_release_day", "0")

# =====================================================================
print("\n=== 6. dedup_ai heuristic predicates ===")
# =====================================================================
check("titles similar: containment",
      dedup_ai._titles_similar("Moonlight", "Moonlight Sessions") is True)
check("titles similar: dissimilar",
      dedup_ai._titles_similar("Moonlight", "Ocean Drive") is False)
check("titles similar: identical -> False",
      dedup_ai._titles_similar("Moonlight", "moonlight") is False)
check("titles similar: token overlap",
      dedup_ai._titles_similar("Alpha Beta Gamma", "Alpha Beta Delta") is True)
check("titles similar: paren suffix kept",
      dedup_ai._titles_similar("Echo Chamber (Deluxe Edition)", "Echo Chamber") is True)

check("dates: 7 days apart ok",
      dedup_ai._dates_compatible("2024-05-01", "2024-05-08") is True)
check("dates: 19 days apart no",
      dedup_ai._dates_compatible("2024-05-01", "2024-05-20") is False)
check("dates: empty -> True", dedup_ai._dates_compatible("", "2024-05-01") is True)
check("dates: partial -> True",
      dedup_ai._dates_compatible("2024", "2024-05-01") is True)
check("dates: invalid -> True",
      dedup_ai._dates_compatible("2024-13-45", "2024-05-01") is True)

check("types: album/album cross-source",
      dedup_ai._types_compatible({"release_type": "Album", "source": "musicbrainz"},
                                 {"release_type": "Album", "source": "itunes"}) is True)
check("types: EP/album family match",
      dedup_ai._types_compatible({"release_type": "EP", "source": "musicbrainz"},
                                 {"release_type": "Album", "source": "itunes"}) is True)
check("types: EP/album same source still family-equal",
      dedup_ai._types_compatible({"release_type": "EP", "source": "musicbrainz"},
                                 {"release_type": "Album", "source": "musicbrainz"}) is True)
check("types: single/album no",
      dedup_ai._types_compatible({"release_type": "Single", "source": "musicbrainz"},
                                 {"release_type": "Album", "source": "itunes"}) is False)

# pair_still_valid scenarios (fresh artists)
psv_artist = mk_artist("Pair Still Valid Artist")
psv_mb = mk_release("musicbrainz", "Harbor Lights Sessions", "Album", "2024-03-01", psv_artist)
psv_it = mk_release("itunes", "Harbor Lights", "Album", "2024-03-01", psv_artist)
psv_hide_row = db.get_release_with_artist(psv_it)
psv_keep_row = db.get_release_with_artist(psv_mb)
check("pair_still_valid: fresh pair",
      dedup_ai.pair_still_valid(psv_hide_row, psv_keep_row) is True)
check("pair_still_valid: None hide",
      dedup_ai.pair_still_valid(None, psv_keep_row) is False)
check("pair_still_valid: None keeper",
      dedup_ai.pair_still_valid(psv_hide_row, None) is False)

psv_hid = mk_artist("PSV Hidden Artist")
ph1 = mk_release("musicbrainz", "Anchor Sessions", "Album", "2024-03-01", psv_hid)
ph2 = mk_release("itunes", "Anchor", "Album", "2024-03-01", psv_hid)
db.set_release_visible(ph2, False)
check("pair_still_valid: hidden hide row",
      dedup_ai.pair_still_valid(db.get_release_with_artist(ph2),
                                db.get_release_with_artist(ph1)) is False)

psv_ign = mk_artist("PSV Ignored Artist")
pi1 = mk_release("musicbrainz", "Beacon Sessions", "Album", "2024-03-01", psv_ign)
pi2 = mk_release("itunes", "Beacon", "Album", "2024-03-01", psv_ign)
db.set_release_visible(pi2, True)  # user-preferred restore -> dedup_ignored=1
check("fixture: dedup_ignored flag set", rel_row(pi2)["dedup_ignored"] == 1)
check("pair_still_valid: ignored hide row",
      dedup_ai.pair_still_valid(db.get_release_with_artist(pi2),
                                db.get_release_with_artist(pi1)) is False)

psv_tit = mk_artist("PSV Title Artist")
pt1 = mk_release("musicbrainz", "Compass Sessions", "Album", "2024-03-01", psv_tit)
pt2 = mk_release("itunes", "Compass", "Album", "2024-03-01", psv_tit)
set_title(pt2, "Zzz Qqq Xyzzy")
check("pair_still_valid: changed title",
      dedup_ai.pair_still_valid(db.get_release_with_artist(pt2),
                                db.get_release_with_artist(pt1)) is False)

psv_a = mk_artist("PSV Artist A")
psv_b = mk_artist("PSV Artist B")
pa1 = mk_release("musicbrainz", "Meridian Sessions", "Album", "2024-03-01", psv_a)
pa2 = mk_release("itunes", "Meridian", "Album", "2024-03-01", psv_b)
check("pair_still_valid: different artists",
      dedup_ai.pair_still_valid(db.get_release_with_artist(pa2),
                                db.get_release_with_artist(pa1)) is False)

# =====================================================================
print("\n=== 7. candidate pair generation ===")
# =====================================================================
cp_artist = mk_artist("Pair Artist")
cp_mb = mk_release("musicbrainz", "Neon Hours Sessions", "Album", "2024-05-01", cp_artist)
cp_it = mk_release("itunes", "Neon Hours", "Album", "2024-05-01", cp_artist)
pairs, stats = dedup_ai.generate_candidate_pairs()
cp_pairs = [p for p in pairs if p["artist_id"] == cp_artist]
check("candidate pair: exactly one", len(cp_pairs) == 1, f"{len(cp_pairs)}")
if cp_pairs:
    p = cp_pairs[0]
    check("candidate pair: ids", {p["a"]["id"], p["b"]["id"]} == {cp_mb, cp_it})
    check("candidate pair: a is first-inserted", p["a"]["id"] == cp_mb)
    check("candidate pair: artist_name", p["artist_name"] == "Pair Artist")
    check("candidate pair: unprotected", p["protected_id"] is None)
    check("candidate pair: id assigned", p["id"] == 1)
check("stats keys", set(stats.keys()) == {"artists", "candidates"})

ns_artist = mk_artist("NoSim Artist")
mk_release("musicbrainz", "Ocean Drive", "Album", "2024-05-01", ns_artist)
mk_release("musicbrainz", "Moonlight", "Album", "2024-05-01", ns_artist)
pairs, _ = dedup_ai.generate_candidate_pairs()
check("candidate: dissimilar titles -> none",
      not [p for p in pairs if p["artist_id"] == ns_artist])

fd_artist = mk_artist("FarDate Artist")
mk_release("musicbrainz", "Echo Chamber", "Album", "2024-01-01", fd_artist)
mk_release("musicbrainz", "Echo Chamber Sessions", "Album", "2024-02-01", fd_artist)
pairs, _ = dedup_ai.generate_candidate_pairs()
check("candidate: dates far apart -> none",
      not [p for p in pairs if p["artist_id"] == fd_artist])

ig_artist = mk_artist("Ignored Artist")
ig_mb = mk_release("musicbrainz", "Ghost Town Sessions", "Album", "2024-05-01", ig_artist)
ig_it = mk_release("itunes", "Ghost Town", "Album", "2024-05-01", ig_artist)
db.set_release_visible(ig_mb, True)  # user-preferred -> dedup_ignored=1
check("fixture: ignored flag set", rel_row(ig_mb)["dedup_ignored"] == 1)
pairs, _ = dedup_ai.generate_candidate_pairs()
ig_pairs = [p for p in pairs if p["artist_id"] == ig_artist]
check("candidate: protected row still paired", len(ig_pairs) == 1, f"{len(ig_pairs)}")
if ig_pairs:
    check("candidate: protected_id set", ig_pairs[0]["protected_id"] == ig_mb)

hd_artist = mk_artist("Hidden Artist")
mk_release("musicbrainz", "Tidal Sessions", "Album", "2024-05-01", hd_artist)
hd_hidden = mk_release("itunes", "Tidal", "Album", "2024-05-01", hd_artist)
db.set_release_visible(hd_hidden, False)
pairs, _ = dedup_ai.generate_candidate_pairs()
check("candidate: hidden row -> none",
      not [p for p in pairs if p["artist_id"] == hd_artist])

sk_artist = mk_artist("Skip Artist")
sk_mb = mk_release("musicbrainz", "Voyager Sessions", "Album", "2024-05-01", sk_artist)
sk_it = mk_release("itunes", "Voyager", "Album", "2024-05-01", sk_artist)
db.create_dedup_suggestion(artist_id=sk_artist, hide_release=sk_it,
                           keeper_release=sk_mb, confidence=0.5, reason="seed")
skrev_artist = mk_artist("SkipRev Artist")
skrev_mb = mk_release("musicbrainz", "Pioneer Sessions", "Album", "2024-05-01", skrev_artist)
skrev_it = mk_release("itunes", "Pioneer", "Album", "2024-05-01", skrev_artist)
db.create_dedup_suggestion(artist_id=skrev_artist, hide_release=skrev_mb,
                           keeper_release=skrev_it, confidence=0.5, reason="seed")
pairs, _ = dedup_ai.generate_candidate_pairs()
check("candidate: existing suggestion skips pair",
      not [p for p in pairs if p["artist_id"] == sk_artist])
check("candidate: reversed-direction suggestion also skips",
      not [p for p in pairs if p["artist_id"] == skrev_artist])

cap_artist = mk_artist("Cap Artist")
for i in range(1, 14):
    mk_release("musicbrainz", f"Halcyon Track {i:02d} Sessions", "Album",
               "2024-05-01", cap_artist)
pairs, _ = dedup_ai.generate_candidate_pairs()
cap_pairs = [p for p in pairs if p["artist_id"] == cap_artist]
check("candidate: per-artist cap 10", len(cap_pairs) == 10, f"{len(cap_pairs)}")

rc_artist = mk_artist("RunCap Artist")
for i in range(1, 9):
    mk_release("musicbrainz", f"Runcap Item {i:02d} Sessions", "Album",
               "2024-05-01", rc_artist)
dedup_ai.MAX_PAIRS_PER_RUN = 5
pairs, stats = dedup_ai.generate_candidate_pairs()
check("candidate: run cap truncates", len(pairs) == 5, f"{len(pairs)}")
check("candidate: stats count before truncation",
      stats["candidates"] > 5, f"{stats['candidates']}")
dedup_ai.MAX_PAIRS_PER_RUN = 50
pairs, stats = dedup_ai.generate_candidate_pairs()
check("candidate: stats candidates == returned under default cap",
      stats["candidates"] == len(pairs))

# =====================================================================
print("\n=== 8. generate_suggestions with stubbed LLM ===")
# =====================================================================
db.set_setting("llm_dedup_suggestions", "1")
db.set_setting("llm_model", "verify-model")

cfg = llm.get_config()
check("llm config: dedup_suggestions True", cfg["dedup_suggestions"] is True)
db.set_setting("llm_dedup_suggestions", "0")
check("llm config: dedup_suggestions False",
      llm.get_config()["dedup_suggestions"] is False)
db.set_setting("llm_dedup_suggestions", "1")

# default verdict: keeper = fallback (musicbrainz), hide = itunes
sv = mk_artist("Sugg Valid Artist")
sv_mb = mk_release("musicbrainz", "Starlight Sessions", "Album", "2024-06-01", sv)
sv_it = mk_release("itunes", "Starlight", "Album", "2024-06-01", sv)
summary = asyncio.run(dedup_ai.generate_suggestions())
sugg = suggestions_for(sv)
check("generate: one suggestion created", len(sugg) == 1, f"{len(sugg)}")
if sugg:
    s = sugg[0]
    check("generate: hide/keeper direction",
          s["hide_release"] == sv_it and s["keeper_release"] == sv_mb)
    check("generate: confidence 0.9", abs(s["confidence"] - 0.9) < 1e-9,
          repr(s["confidence"]))
    check("generate: reason stored", s["reason"] == "Same release ingested twice.")
    check("generate: status pending", s["status"] == db.DEDUP_SUGGESTION_PENDING)
check("generate: summary keys",
      {"artists_checked", "candidates", "suggestions_created",
       "llm_failures", "skipped_invalid"} <= set(summary.keys()))
check("generate: summary counts created", summary["suggestions_created"] >= 1)

# confidence clamping
cl = mk_artist("Sugg Clamp Artist")
cl_mb = mk_release("musicbrainz", "Polaroid Sessions", "Album", "2024-06-01", cl)
cl_it = mk_release("itunes", "Polaroid", "Album", "2024-06-01", cl)
LLM_VERDICTS[(cl_mb, cl_it)] = {"confidence": 1.7}
asyncio.run(dedup_ai.generate_suggestions())
LLM_VERDICTS.pop((cl_mb, cl_it))
sugg = suggestions_for(cl)
check("generate: confidence clamped to 1.0",
      len(sugg) == 1 and abs(sugg[0]["confidence"] - 1.0) < 1e-9,
      repr(sugg[0]["confidence"]) if sugg else "none")

# invalid keeper -> fallback by source priority
bk = mk_artist("Sugg BadKeeper Artist")
bk_mb = mk_release("musicbrainz", "Lantern Sessions", "Album", "2024-06-01", bk)
bk_it = mk_release("itunes", "Lantern", "Album", "2024-06-01", bk)
LLM_VERDICTS[(bk_mb, bk_it)] = {"keeper": 999999}
asyncio.run(dedup_ai.generate_suggestions())
LLM_VERDICTS.pop((bk_mb, bk_it))
sugg = suggestions_for(bk)
check("generate: invalid keeper falls back to mb",
      len(sugg) == 1 and sugg[0]["keeper_release"] == bk_mb
      and sugg[0]["hide_release"] == bk_it)

# The model only judges duplicate or not; keeper direction always comes from
# source priority, so an LLM-picked keeper is ignored.
ek = mk_artist("Sugg ExplicitKeeper Artist")
ek_mb = mk_release("musicbrainz", "Comet Sessions", "Album", "2024-06-01", ek)
ek_it = mk_release("itunes", "Comet", "Album", "2024-06-01", ek)
LLM_VERDICTS[(ek_mb, ek_it)] = {"keeper": ek_it}
asyncio.run(dedup_ai.generate_suggestions())
LLM_VERDICTS.pop((ek_mb, ek_it))
sugg = suggestions_for(ek)
check("generate: LLM keeper ignored, source priority wins",
      len(sugg) == 1 and sugg[0]["keeper_release"] == ek_mb
      and sugg[0]["hide_release"] == ek_it,
      repr(sugg))

# choose_direction unit checks (fixed priority + restored-copy protection)
cd_dir = dedup_ai.choose_direction(db.get_release_with_artist(ek_it),
                                   db.get_release_with_artist(ek_mb))
check("choose_direction: itunes vs musicbrainz keeps mb",
      cd_dir is not None and cd_dir[0]["id"] == ek_it
      and cd_dir[1]["id"] == ek_mb, repr(cd_dir))
check("choose_direction: same id returns None",
      dedup_ai.choose_direction(db.get_release_with_artist(ek_mb),
                                db.get_release_with_artist(ek_mb)) is None)
cpd = mk_artist("Choose Protect Artist")
cpd_mb = mk_release("musicbrainz", "Cobalt Sessions", "Album", "2024-06-01", cpd)
cpd_it = mk_release("itunes", "Cobalt", "Album", "2024-06-01", cpd)
db.set_release_visible(cpd_it, True)  # restored iTunes copy is protected
cd_prot = dedup_ai.choose_direction(db.get_release_with_artist(cpd_mb),
                                    db.get_release_with_artist(cpd_it))
check("choose_direction: restored loser flips keeper",
      cd_prot is not None and cd_prot[0]["id"] == cpd_mb
      and cd_prot[1]["id"] == cpd_it, repr(cd_prot))
db.set_release_visible(cpd_mb, True)  # both restored -> refuse
check("choose_direction: both restored returns None",
      dedup_ai.choose_direction(db.get_release_with_artist(cpd_mb),
                                db.get_release_with_artist(cpd_it)) is None)
# Keep this fixture from pairing in later generate_suggestions() counts.
set_title(cpd_it, "Zzz Qqq Xyzzy")

# duplicate=false -> not_duplicate (not skipped_invalid), no row
nd = mk_artist("Sugg NoDup Artist")
nd_mb = mk_release("musicbrainz", "Quartz Sessions", "Album", "2024-06-01", nd)
nd_it = mk_release("itunes", "Quartz", "Album", "2024-06-01", nd)
LLM_VERDICTS[(nd_mb, nd_it)] = {"duplicate": False}
summary = asyncio.run(dedup_ai.generate_suggestions())
LLM_VERDICTS.pop((nd_mb, nd_it))
check("generate: duplicate=false -> no row", not suggestions_for(nd))
check("generate: not_duplicate counted", summary["not_duplicate"] >= 1,
      repr(summary["not_duplicate"]))
check("generate: not_duplicate not skipped_invalid",
      summary["skipped_invalid"] == 0, repr(summary["skipped_invalid"]))

# malformed reply -> llm_failures (not skipped_invalid)
mf = mk_artist("Sugg Malformed Artist")
mf_mb = mk_release("musicbrainz", "Onyx Sessions", "Album", "2024-06-01", mf)
mf_it = mk_release("itunes", "Onyx", "Album", "2024-06-01", mf)
LLM_MODE[0] = "malformed"
summary = asyncio.run(dedup_ai.generate_suggestions())
LLM_MODE[0] = "normal"
check("generate: malformed -> llm_failures", summary["llm_failures"] >= 1,
      repr(summary["llm_failures"]))
check("generate: malformed -> no row", not suggestions_for(mf))

# chat exception -> llm_failures
rz = mk_artist("Sugg Raise Artist")
rz_mb = mk_release("musicbrainz", "Vertex Sessions", "Album", "2024-06-01", rz)
rz_it = mk_release("itunes", "Vertex", "Album", "2024-06-01", rz)
LLM_MODE[0] = "raise"
summary = asyncio.run(dedup_ai.generate_suggestions())
LLM_MODE[0] = "normal"
check("generate: chat exception -> llm_failures", summary["llm_failures"] >= 1,
      repr(summary["llm_failures"]))
check("generate: chat exception -> no row", not suggestions_for(rz))

# protected row as keeper -> allowed
pk = mk_artist("Sugg ProtectPass Artist")
pk_mb = mk_release("musicbrainz", "Sable Sessions", "Album", "2024-06-01", pk)
pk_it = mk_release("itunes", "Sable", "Album", "2024-06-01", pk)
db.set_release_visible(pk_mb, True)  # protected
asyncio.run(dedup_ai.generate_suggestions())
sugg = suggestions_for(pk)
check("generate: protected keeper allowed",
      len(sugg) == 1 and sugg[0]["keeper_release"] == pk_mb
      and sugg[0]["hide_release"] == pk_it)

# protected row as hide target -> keeper flipped, protected row stays
ps = mk_artist("Sugg ProtectFlip Artist")
ps_mb = mk_release("musicbrainz", "Umber Sessions", "Album", "2024-06-01", ps)
ps_it = mk_release("itunes", "Umber", "Album", "2024-06-01", ps)
db.set_release_visible(ps_mb, True)  # protected
LLM_VERDICTS[(ps_mb, ps_it)] = {"keeper": ps_it}  # would hide the protected row
summary = asyncio.run(dedup_ai.generate_suggestions())
LLM_VERDICTS.pop((ps_mb, ps_it))
sugg = suggestions_for(ps)
check("generate: protected hide target -> keeper flipped",
      len(sugg) == 1 and sugg[0]["keeper_release"] == ps_mb
      and sugg[0]["hide_release"] == ps_it,
      repr([(s["hide_release"], s["keeper_release"]) for s in sugg]))

# unconfigured -> LLMError
db.set_setting("llm_model", "")
raised = None
try:
    asyncio.run(dedup_ai.generate_suggestions())
except llm.LLMError as exc:
    raised = exc
check("generate: unconfigured raises LLMError", raised is not None)
check("generate: unconfigured message",
      raised is not None and "not configured" in str(raised))
db.set_setting("llm_model", "verify-model")

# =====================================================================
print("\n=== 9. suggestion CRUD endpoints ===")
# =====================================================================
crud = mk_artist("Crud Artist")
crud_mb = mk_release("musicbrainz", "Harbors Sessions", "Album", "2024-07-01", crud)
crud_it = mk_release("itunes", "Harbors", "Album", "2024-07-01", crud)
s1 = db.create_dedup_suggestion(artist_id=crud, hide_release=crud_it,
                                keeper_release=crud_mb, confidence=0.7,
                                reason="Same album twice.")
check("fixture: suggestion row id", s1 is not None)

res = asyncio.run(app.list_dedup_suggestions())
check("list: keys", set(res.keys()) == {"running", "summary", "suggestions", "counts"},
      repr(set(res.keys())))
check("list: pending count matches db",
      res["counts"]["pending"] == db.count_dedup_suggestions(db.DEDUP_SUGGESTION_PENDING))
listed = [s for s in res["suggestions"] if s["id"] == s1]
check("list: embedded fields",
      listed and listed[0]["artist_name"] == "Crud Artist"
      and listed[0]["hide_title"] == "Harbors")

res = asyncio.run(app.confirm_dedup_suggestion(s1))
check("confirm: ok", res.get("status") == "ok", repr(res))
hide_row = rel_row(crud_it)
check("confirm: hide row hidden with dedup_ai reason",
      hide_row["is_visible"] == 0
      and hide_row["hidden_reason"] == db.HIDE_REASON_DEDUP_AI
      and hide_row["duplicate_of"] == crud_mb)
check("confirm: keeper still visible", rel_row(crud_mb)["is_visible"] == 1)
check("confirm: status confirmed",
      db.get_dedup_suggestion(s1)["status"] == db.DEDUP_SUGGESTION_CONFIRMED)

res = asyncio.run(app.confirm_dedup_suggestion(s1))
check("confirm: non-pending rejected",
      res.get("status") == "error"
      and res.get("message") == "Suggestion is no longer pending.", repr(res))

res = asyncio.run(app.confirm_dedup_suggestion(999999))
check("confirm: missing rejected",
      res.get("status") == "error"
      and res.get("message") == "Suggestion not found.", repr(res))

st = mk_artist("Stale Artist")
st_mb = mk_release("musicbrainz", "Meadows Sessions", "Album", "2024-07-01", st)
st_it = mk_release("itunes", "Meadows", "Album", "2024-07-01", st)
s2 = db.create_dedup_suggestion(artist_id=st, hide_release=st_it,
                                keeper_release=st_mb, confidence=0.6, reason="seed")
set_title(st_it, "Zzz Qqq Xyzzy")
res = asyncio.run(app.confirm_dedup_suggestion(s2))
check("confirm: stale detected",
      res.get("status") == "error" and res.get("stale") is True, repr(res))
check("confirm: stale status set",
      db.get_dedup_suggestion(s2)["status"] == db.DEDUP_SUGGESTION_STALE)
check("confirm: stale leaves rows visible",
      rel_row(st_it)["is_visible"] == 1 and rel_row(st_mb)["is_visible"] == 1)

dm = mk_artist("Dismiss Artist")
dm_mb = mk_release("musicbrainz", "Junctions Sessions", "Album", "2024-07-01", dm)
dm_it = mk_release("itunes", "Junctions", "Album", "2024-07-01", dm)
s3 = db.create_dedup_suggestion(artist_id=dm, hide_release=dm_it,
                                keeper_release=dm_mb, confidence=0.6, reason="seed")
res = asyncio.run(app.dismiss_dedup_suggestion(s3))
check("dismiss: ok", res.get("status") == "ok", repr(res))
check("dismiss: status dismissed",
      db.get_dedup_suggestion(s3)["status"] == db.DEDUP_SUGGESTION_DISMISSED)
check("dismiss: rows still visible",
      rel_row(dm_it)["is_visible"] == 1 and rel_row(dm_mb)["is_visible"] == 1)

res = asyncio.run(app.dismiss_dedup_suggestion(s3))
check("dismiss: non-pending rejected",
      res.get("status") == "error"
      and res.get("message") == "Suggestion is no longer pending.", repr(res))

res = asyncio.run(app.dismiss_dedup_suggestion(999999))
check("dismiss: missing rejected",
      res.get("status") == "error"
      and res.get("message") == "Suggestion not found.", repr(res))

# --- undo: reopen confirmed/dismissed suggestions, restore dedup-hidden rows
ud = mk_artist("Undo Artist")
ud_mb = mk_release("musicbrainz", "Tidal Sessions", "Album", "2024-09-01", ud)
ud_it = mk_release("itunes", "Tidal", "Album", "2024-09-01", ud)
su = db.create_dedup_suggestion(artist_id=ud, hide_release=ud_it,
                                keeper_release=ud_mb, confidence=0.7,
                                reason="Same album twice.")
res = asyncio.run(app.undo_dedup_suggestion(su))
check("undo: pending rejected",
      res.get("status") == "error"
      and res.get("message") == "Only confirmed or dismissed suggestions "
                                "can be undone.", repr(res))

res = asyncio.run(app.undo_dedup_suggestion(999999))
check("undo: missing rejected",
      res.get("status") == "error"
      and res.get("message") == "Suggestion not found.", repr(res))

res = asyncio.run(app.confirm_dedup_suggestion(su))
check("undo fixture: confirmed", res.get("status") == "ok", repr(res))
res = asyncio.run(app.undo_dedup_suggestion(su))
check("undo confirmed: ok + restored title",
      res.get("status") == "ok" and res.get("restored") is True
      and res.get("title") == "Tidal", repr(res))
urow = rel_row(ud_it)
check("undo confirmed: release visible again",
      urow["is_visible"] == 1 and urow["hidden_reason"] == ""
      and urow["duplicate_of"] is None and urow["dedup_ignored"] == 0,
      repr(urow))
check("undo confirmed: status back to pending",
      db.get_dedup_suggestion(su)["status"] == db.DEDUP_SUGGESTION_PENDING)
check("undo confirmed: keeper untouched", rel_row(ud_mb)["is_visible"] == 1)

res = asyncio.run(app.confirm_dedup_suggestion(su))
check("undo then re-confirm: hidden again",
      res.get("status") == "ok" and rel_row(ud_it)["is_visible"] == 0
      and db.get_dedup_suggestion(su)["status"] == db.DEDUP_SUGGESTION_CONFIRMED,
      repr(res))

# Dismissed suggestion: undo reopens it; nothing was hidden to restore.
dd = mk_artist("Undo Dismiss Artist")
dd_mb = mk_release("musicbrainz", "Ferry Sessions", "Album", "2024-09-01", dd)
dd_it = mk_release("itunes", "Ferry", "Album", "2024-09-01", dd)
sd = db.create_dedup_suggestion(artist_id=dd, hide_release=dd_it,
                                keeper_release=dd_mb, confidence=0.6,
                                reason="seed")
res = asyncio.run(app.dismiss_dedup_suggestion(sd))
check("undo fixture: dismissed", res.get("status") == "ok", repr(res))
res = asyncio.run(app.undo_dedup_suggestion(sd))
check("undo dismissed: ok, nothing restored",
      res.get("status") == "ok" and res.get("restored") is False
      and res.get("title") == "", repr(res))
check("undo dismissed: status back to pending",
      db.get_dedup_suggestion(sd)["status"] == db.DEDUP_SUGGESTION_PENDING)
check("undo dismissed: rows still visible",
      rel_row(dd_it)["is_visible"] == 1 and rel_row(dd_mb)["is_visible"] == 1)

# Stale suggestions cannot be undone (s2 was marked stale by the confirm test).
res = asyncio.run(app.undo_dedup_suggestion(s2))
check("undo: stale rejected",
      res.get("status") == "error"
      and res.get("message") == "Only confirmed or dismissed suggestions "
                                "can be undone.", repr(res))

# User re-hid the release manually after confirming: undo keeps the manual
# hide and still reopens the suggestion.
mh = mk_artist("Undo Manual Artist")
mh_mb = mk_release("musicbrainz", "Harbor Lights Sessions", "Album", "2024-10-01", mh)
mh_it = mk_release("itunes", "Harbor Lights", "Album", "2024-10-01", mh)
sm = db.create_dedup_suggestion(artist_id=mh, hide_release=mh_it,
                                keeper_release=mh_mb, confidence=0.7,
                                reason="seed")
res = asyncio.run(app.confirm_dedup_suggestion(sm))
check("undo fixture: manual re-hide confirmed", res.get("status") == "ok", repr(res))
db.set_release_visible(mh_it, False)
res = asyncio.run(app.undo_dedup_suggestion(sm))
mh_row = rel_row(mh_it)
check("undo keeps manual hide",
      res.get("status") == "ok" and res.get("restored") is False
      and mh_row["is_visible"] == 0
      and mh_row["hidden_reason"] == db.HIDE_REASON_MANUAL, repr(mh_row))
check("undo manual: suggestion reopened",
      db.get_dedup_suggestion(sm)["status"] == db.DEDUP_SUGGESTION_PENDING)

# User restored the release via the feed (dedup_ignored) after confirming:
# undo leaves it visible and preferred, reopens the suggestion.
pr = mk_artist("Undo Preferred Artist")
pr_mb = mk_release("musicbrainz", "Lantern Sessions", "Album", "2024-10-01", pr)
pr_it = mk_release("itunes", "Lantern", "Album", "2024-10-01", pr)
sp2 = db.create_dedup_suggestion(artist_id=pr, hide_release=pr_it,
                                 keeper_release=pr_mb, confidence=0.7,
                                 reason="seed")
res = asyncio.run(app.confirm_dedup_suggestion(sp2))
check("undo fixture: preferred confirmed", res.get("status") == "ok", repr(res))
db.set_release_visible(pr_it, True)
res = asyncio.run(app.undo_dedup_suggestion(sp2))
pr_row = rel_row(pr_it)
check("undo keeps user-restored copy",
      res.get("status") == "ok" and res.get("restored") is False
      and pr_row["is_visible"] == 1 and pr_row["dedup_ignored"] == 1,
      repr(pr_row))
check("undo preferred: suggestion reopened",
      db.get_dedup_suggestion(sp2)["status"] == db.DEDUP_SUGGESTION_PENDING)

# Heuristic assistant pair (no suggestion row): undo by release id.
up = mk_artist("Undo Pair Artist")
up_mb = mk_release("musicbrainz", "Signal Sessions", "Album", "2024-11-01", up)
up_it = mk_release("itunes", "Signal", "Album", "2024-11-01", up)
res = asyncio.run(app.confirm_dedup_proposal(
    app.DedupProposalConfirmRequest(release_a_id=up_mb, release_b_id=up_it)))
check("undo pair fixture: confirmed",
      res.get("status") == "ok" and rel_row(up_it)["is_visible"] == 0, repr(res))
res = asyncio.run(app.undo_dedup_proposal(app.DedupProposalUndoRequest()))
check("undo pair: missing ids rejected", res.get("status") == "error", repr(res))
res = asyncio.run(app.undo_dedup_proposal(
    app.DedupProposalUndoRequest(release_id=up_it)))
up_row = rel_row(up_it)
check("undo pair: restored by release id",
      res.get("status") == "ok" and res.get("restored") is True
      and res.get("title") == "Signal"
      and up_row["is_visible"] == 1 and up_row["hidden_reason"] == "",
      repr(res))

# /api/dedup-proposals/undo also accepts a stored suggestion id.
us = mk_artist("Undo Stored Artist")
us_mb = mk_release("musicbrainz", "Beacon Sessions", "Album", "2024-11-01", us)
us_it = mk_release("itunes", "Beacon", "Album", "2024-11-01", us)
su2 = db.create_dedup_suggestion(artist_id=us, hide_release=us_it,
                                 keeper_release=us_mb, confidence=0.7,
                                 reason="seed")
res = asyncio.run(app.confirm_dedup_suggestion(su2))
check("undo stored fixture: confirmed", res.get("status") == "ok", repr(res))
res = asyncio.run(app.undo_dedup_proposal(
    app.DedupProposalUndoRequest(suggestion_id=su2)))
check("undo stored: proposal endpoint reopens suggestion",
      res.get("status") == "ok" and res.get("restored") is True
      and rel_row(us_it)["is_visible"] == 1
      and db.get_dedup_suggestion(su2)["status"] == db.DEDUP_SUGGESTION_PENDING,
      repr(res))

# =====================================================================
print("\n=== 10. AI dedup run endpoint gating + execution ===")
# =====================================================================
db.set_setting("llm_dedup_suggestions", "0")
res = asyncio.run(app.run_dedup_suggestions())
check("run: disabled gate",
      res.get("status") == "error"
      and res.get("message") == "Enable 'AI dedup suggestions' first.", repr(res))
db.set_setting("llm_dedup_suggestions", "1")

db.set_setting("llm_model", "")
res = asyncio.run(app.run_dedup_suggestions())
check("run: unconfigured gate",
      res.get("status") == "error"
      and res.get("message") == "Configure the AI assistant first.", repr(res))
db.set_setting("llm_model", "verify-model")


async def _run_case():
    res = await app.run_dedup_suggestions()
    for _ in range(200):
        if not app._ai_dedup_state["running"]:
            break
        await asyncio.sleep(0.02)
    return res


res = asyncio.run(_run_case())
check("run: started ok",
      res.get("status") == "ok" and res.get("running") is True, repr(res))
check("run: snapshot fields",
      {"started_at", "finished_at", "summary"} <= set(res.keys()))
check("run: task completed", app._ai_dedup_state["running"] is False)
summary = app._ai_dedup_state["summary"]
check("run: summary is dict without error",
      isinstance(summary, dict) and summary.get("error") is None, repr(summary))

# =====================================================================
print("\n=== 11. Assistant dedup tools ===")
# =====================================================================
import assistant_tools  # noqa: E402

ov = assistant_tools.execute_tool("get_library_overview", {})
check("assistant: overview includes dedup state",
      "dedup_suggestions" in ov
      and "pending" in ov["dedup_suggestions"]
      and "ai_enabled" in ov["dedup_suggestions"], repr(ov))

cres = assistant_tools.execute_tool("find_dedup_candidates", {"limit": 5})
check("assistant: find_dedup_candidates payload",
      not cres.get("error")
      and {"artists_scanned", "total_candidates", "returned",
           "truncated", "candidates"} <= set(cres)
      and len(cres.get("candidates") or []) <= 5, repr(cres))
if cres.get("candidates"):
    pair = cres["candidates"][0]
    check("assistant: candidate pair shape",
          {"artist_id", "artist", "a", "b"} <= set(pair)
          and {"release_id", "title", "type", "date", "source"} <= set(pair["a"]),
          repr(pair))

lres = assistant_tools.execute_tool("list_dedup_suggestions", {"status": "all"})
check("assistant: list_dedup_suggestions all",
      not lres.get("error")
      and lres["status_filter"] == "all"
      and lres["counts"]["all"] == lres["total_matching"]
      and lres["total_matching"] >= lres["returned"], repr(lres))
pres = assistant_tools.execute_tool("list_dedup_suggestions", {})
check("assistant: list_dedup_suggestions default pending",
      not pres.get("error") and pres["status_filter"] == "pending",
      repr(pres))

db.set_setting("llm_dedup_suggestions", "0")
rgate = asyncio.run(assistant_tools.execute_tool_async(
    "run_ai_dedup", {"wait_seconds": 0}))
check("assistant: run_ai_dedup disabled gate",
      "error" in rgate and "Maintenance" in rgate["error"], repr(rgate))
db.set_setting("llm_dedup_suggestions", "1")

rrun = asyncio.run(assistant_tools.execute_tool_async(
    "run_ai_dedup", {"wait_seconds": 5}))
check("assistant: run_ai_dedup completes",
      rrun.get("complete") is True
      and isinstance(rrun.get("summary"), dict)
      and not rrun["summary"].get("error")
      and isinstance(rrun.get("pending_suggestions"), int), repr(rrun))
rstat = asyncio.run(assistant_tools.execute_tool_async(
    "get_ai_dedup_status", {}))
check("assistant: get_ai_dedup_status",
      rstat.get("complete") is True
      and isinstance(rstat.get("pending_suggestions"), int), repr(rstat))

# =====================================================================
print("\n=== 12. Assistant dedup proposal cards + confirm endpoint ===")
# =====================================================================
pd = mk_artist("Proposal Artist")
pd_mb = mk_release("musicbrainz", "Velvet Sessions", "Album", "2024-08-01", pd)
pd_it = mk_release(
    "itunes", "Velvet", "Album", "2024-08-01", pd,
    artwork_url="https://example.com/velvet.jpg",
    track_titles=["Velvet", "Afterglow"],
)
# Tool gets the pair reversed; app still computes iTunes -> hide, MB -> keep.
pp = assistant_tools.execute_tool("propose_dedup_hide", {
    "release_a_id": pd_it,
    "release_b_id": pd_mb,
    "reason": "Same album on two stores.",
    "confidence": 0.82,
})
prop = pp.get("proposal") or {}
check("propose: requires confirmation and hides nothing",
      pp.get("requires_confirmation") is True
      and prop.get("kind") == "dedup_hide"
      and rel_row(pd_it)["is_visible"] == 1
      and rel_row(pd_mb)["is_visible"] == 1, repr(pp))
check("propose: source priority picks direction",
      (prop.get("hide") or {}).get("release_id") == pd_it
      and (prop.get("hide") or {}).get("source") == "itunes"
      and (prop.get("keeper") or {}).get("release_id") == pd_mb
      and (prop.get("keeper") or {}).get("source") == "musicbrainz",
      repr(prop))
check("propose: candidate payload fields",
      prop.get("origin") == "candidate"
      and prop.get("artist_name") == "Proposal Artist"
      and prop.get("artist_id") == pd
      and abs(float(prop.get("confidence") or 0) - 0.82) < 1e-9
      and prop.get("reason") == "Same album on two stores."
      and "rule" not in prop, repr(prop))
check("propose: card metadata (cover, tracks, link)",
      (prop.get("hide") or {}).get("artwork_url") == "https://example.com/velvet.jpg"
      and (prop.get("hide") or {}).get("tracks") == 2
      and "url" in (prop.get("hide") or {})
      and str((prop.get("keeper") or {}).get("url") or "").startswith(
          "https://musicbrainz.org/release-group/"), repr(prop))
tsum = app._assistant_tool_summary("propose_dedup_hide", pp)
check("propose: trace summary names hide/keep rows",
      "itunes" in tsum and "Velvet" in tsum
      and "musicbrainz" in tsum, repr(tsum))
sysp = app._assistant_system_prompt()
check("assistant prompt requires dedup proposal cards",
      "propose_dedup_hide" in sysp
      and "Never auto-hide" in sysp
      and "do not mention priority rules" in sysp)

pbody = app.DedupProposalConfirmRequest(release_a_id=pd_mb, release_b_id=pd_it)
cres2 = asyncio.run(app.confirm_dedup_proposal(pbody))
check("confirm proposal: ok response",
      cres2.get("status") == "ok"
      and cres2.get("hide_release") == pd_it
      and cres2.get("keeper_release") == pd_mb
      and cres2.get("artist_id") == pd, repr(cres2))
check("confirm proposal: hidden with dedup_ai reason",
      rel_row(pd_it)["is_visible"] == 0
      and rel_row(pd_it)["hidden_reason"] == db.HIDE_REASON_DEDUP_AI
      and rel_row(pd_it)["duplicate_of"] == pd_mb
      and rel_row(pd_mb)["is_visible"] == 1)

# Stored suggestion with a reversed (wrong) direction: proposal + confirm use
# source priority and rewrite the stored direction.
sr = mk_artist("Proposal Stored Artist")
sr_mb = mk_release("musicbrainz", "Amber Sessions", "Album", "2024-08-01", sr)
sr_it = mk_release("itunes", "Amber", "Album", "2024-08-01", sr)
sr_sid = db.create_dedup_suggestion(artist_id=sr, hide_release=sr_mb,
                                    keeper_release=sr_it, confidence=0.91,
                                    reason="Stored reversed direction.")
sprop = assistant_tools.execute_tool("propose_dedup_hide", {
    "suggestion_id": sr_sid,
})
sp = sprop.get("proposal") or {}
check("propose suggestion: priority overrides stored direction",
      sp.get("origin") == "suggestion"
      and sp.get("suggestion_id") == sr_sid
      and (sp.get("hide") or {}).get("release_id") == sr_it
      and (sp.get("keeper") or {}).get("release_id") == sr_mb
      and sp.get("reason") == "Stored reversed direction.", repr(sprop))
sres = asyncio.run(app.confirm_dedup_proposal(
    app.DedupProposalConfirmRequest(suggestion_id=sr_sid)))
srow = db.get_dedup_suggestion(sr_sid)
check("confirm suggestion card: hides computed loser",
      sres.get("status") == "ok"
      and sres.get("hide_release") == sr_it
      and rel_row(sr_it)["is_visible"] == 0
      and rel_row(sr_mb)["is_visible"] == 1, repr(sres))
check("confirm suggestion card: direction + status updated",
      srow["status"] == db.DEDUP_SUGGESTION_CONFIRMED
      and srow["hide_release"] == sr_it and srow["keeper_release"] == sr_mb,
      repr(srow))

# Missing/stale pair rejected cleanly; restored loser flips in proposal.
bad = asyncio.run(app.confirm_dedup_proposal(
    app.DedupProposalConfirmRequest(suggestion_id=999999)))
check("confirm proposal: missing suggestion rejected",
      bad.get("status") == "error", repr(bad))
bad2 = asyncio.run(app.confirm_dedup_proposal(
    app.DedupProposalConfirmRequest(release_a_id=pd_it,
                                    release_b_id=pd_it)))
check("confirm proposal: same release rejected",
      bad2.get("status") == "error", repr(bad2))
pf = mk_artist("Proposal Protect Artist")
pf_mb = mk_release("musicbrainz", "Willow Sessions", "Album", "2024-08-01", pf)
pf_it = mk_release("itunes", "Willow", "Album", "2024-08-01", pf)
db.set_release_visible(pf_it, True)
pfp = assistant_tools.execute_tool("propose_dedup_hide", {
    "release_a_id": pf_it, "release_b_id": pf_mb,
})
pfprop = pfp.get("proposal") or {}
check("propose: restored copy never proposed to hide",
      (pfprop.get("hide") or {}).get("release_id") == pf_mb
      and (pfprop.get("keeper") or {}).get("release_id") == pf_it
      and rel_row(pf_it)["is_visible"] == 1, repr(pfp))

# End-to-end assistant turn: a propose_dedup_hide tool call lands in the trace
# as a proposal card and hides nothing until the user confirms.
lp = mk_artist("Loop Proposal Artist")
lp_mb = mk_release("musicbrainz", "Juniper Sessions", "Album", "2024-08-01", lp)
lp_it = mk_release("itunes", "Juniper", "Album", "2024-08-01", lp)


async def propose_chat(messages, *, tools=None, config=None, **kwargs):
    if any(m.get("role") == "tool" for m in messages):
        return {"content": "Prepared a duplicate confirmation card.",
                "finish_reason": "stop"}
    return {
        "content": "",
        "tool_calls": [{
            "id": "call_prop",
            "type": "function",
            "function": {
                "name": "propose_dedup_hide",
                "arguments": json.dumps({
                    "release_a_id": lp_it,
                    "release_b_id": lp_mb,
                    "reason": "End-to-end card.",
                }),
            },
        }],
        "finish_reason": "tool_calls",
    }


llm.chat = propose_chat
try:
    loopres = asyncio.run(app._run_assistant_chat(
        [{"role": "user", "content": "Find possible duplicates"}],
        llm.get_config(),
    ))
finally:
    llm.chat = fake_chat
ltrace = loopres.get("trace") or []
lprops = [e.get("proposal") for e in ltrace
          if isinstance(e.get("proposal"), dict)]
check("assistant turn: proposal card in trace",
      loopres.get("status") == "ok"
      and len(lprops) == 1
      and lprops[0].get("kind") == "dedup_hide"
      and (lprops[0].get("hide") or {}).get("release_id") == lp_it
      and (lprops[0].get("keeper") or {}).get("release_id") == lp_mb,
      repr(loopres))
check("assistant turn: proposal did not auto-hide",
      rel_row(lp_it)["is_visible"] == 1
      and rel_row(lp_mb)["is_visible"] == 1)

# =====================================================================
print()
if FAILURES:
    print(f"{len(FAILURES)} check(s) FAILED: {FAILURES}")
    sys.exit(1)
print("All checks passed.")