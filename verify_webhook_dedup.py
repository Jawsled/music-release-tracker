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

# choose_direction unit checks (default priority + restored-copy protection)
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
check("assistant: find_dedup_candidates asks for every duplicate-group copy",
      "EVERY remaining copy" in str(cres.get("note") or "")
      and "hides only one release row" in str(cres.get("note") or ""),
      repr(cres.get("note")))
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
      and isinstance(rrun.get("pending_suggestions"), int)
      and isinstance(rrun.get("pending_suggestion_ids"), list)
      and len(rrun["pending_suggestion_ids"]) == rrun["pending_suggestions"],
      repr(rrun))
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
      and "do not mention the configured source priority order" in sysp)
check("assistant prompt requires every copy in a duplicate group",
      "one card per song or duplicate group" in sysp
      and "EVERY remaining copy" in sysp
      and "hides only one release row" in sysp)
check("assistant card-claim detector catches export hallucination",
      app._assistant_claims_cards(
          "The confirmation cards are generated as interactive UI elements "
          "within the chat history rather than as plain text."))
check("assistant prompt forbids asking before proposing dedup cards",
      "NEVER ask the user for permission before " in sysp
      and "Should I propose the candidates?" in sysp
      and "pending_suggestion_ids" in sysp
      and "ALWAYS propose ALL pending suggestions as cards" in sysp,
      repr(sysp))
check("assistant asks-to-propose detector",
      app._assistant_asks_to_propose("Should I propose the candidates?")
      and app._assistant_asks_to_propose(
          "Would you like me to create confirmation cards for these?")
      and app._assistant_asks_to_propose(
          "I found 3 candidate pairs. Want me to propose them?")
      and not app._assistant_asks_to_propose(
          "I proposed the cards and nothing is hidden yet."))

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

# A model that asks "Should I propose the candidates?" must be corrected and
# made to create the pending AI dedup cards in the same turn.
rp_artist = mk_artist("Retry Pending Artist")
rp_mb = mk_release("musicbrainz", "Cascade Sessions", "Album", "2024-09-01", rp_artist)
rp_it = mk_release("itunes", "Cascade", "Album", "2024-09-01", rp_artist)
rp_sid = db.create_dedup_suggestion(
    artist_id=rp_artist, hide_release=rp_it, keeper_release=rp_mb,
    confidence=0.9, reason="Same album on two stores.")
retry_prompts = []


async def ask_then_propose_chat(messages, *, tools=None, config=None, **kwargs):
    retry_prompts.append([m.get("content") for m in messages])
    corrected = any(
        m.get("role") == "user"
        and "Do not ask the user for permission to propose cards"
        in str(m.get("content") or "")
        for m in messages
    )
    tool_msgs = [m for m in messages if m.get("role") == "tool"]
    if corrected and not any(m.get("role") == "tool" for m in messages[-2:]):
        return {
            "content": "",
            "tool_calls": [{
                "id": "call_prop_sid",
                "type": "function",
                "function": {
                    "name": "propose_dedup_hide",
                    "arguments": json.dumps({"suggestion_id": rp_sid}),
                },
            }],
            "finish_reason": "tool_calls",
        }
    if not tool_msgs:
        return {
            "content": "",
            "tool_calls": [{
                "id": "call_list_pending",
                "type": "function",
                "function": {
                    "name": "list_dedup_suggestions",
                    "arguments": json.dumps({"status": "pending"}),
                },
            }],
            "finish_reason": "tool_calls",
        }
    if not corrected:
        return {
            "content": "Should I propose the candidates as cards?",
            "finish_reason": "stop",
        }
    return {
        "content": "Proposed the pending suggestion as a card.",
        "finish_reason": "stop",
    }


llm.chat = ask_then_propose_chat
try:
    retryres = asyncio.run(app._run_assistant_chat(
        [{"role": "user", "content": "Show my pending AI dedup suggestions."}],
        llm.get_config(),
    ))
finally:
    llm.chat = fake_chat
retry_props = [e.get("proposal") for e in (retryres.get("trace") or [])
               if isinstance(e.get("proposal"), dict)]
check("assistant turn: permission question is corrected with cards",
      retryres.get("status") == "ok"
      and "Should I propose" not in str(retryres.get("reply") or "")
      and any(
          "Do not ask the user for permission to propose cards" in str(m)
          for call in retry_prompts for m in call
      )
      and any(
          p.get("kind") == "dedup_hide"
          and p.get("suggestion_id") == rp_sid
          for p in retry_props
      ),
      repr(retryres))

# A model that says "none are duplicates" after one non-matching page must be
# nudged to keep paging with offset=next_offset until it finds a plausible pair
# (or has_more=false), instead of ending the turn early.
pg_artist = mk_artist("Paging Duplicate Artist")
pg_mb = mk_release("musicbrainz", "Harbor Lights", "Album", "2024-10-01", pg_artist)
pg_it = mk_release("itunes", "Harbor Lights (feat. Guest)", "Album", "2024-10-01", pg_artist)
real_execute_async = assistant_tools.execute_tool_async
paging_calls = []


async def paging_execute_async(name, arguments):
    if name == "find_dedup_candidates":
        args = json.loads(arguments or "{}")
        offset = int(args.get("offset") or 0)
        limit = int(args.get("limit") or 25)
        paging_calls.append(offset)
        if offset == 0:
            return {
                "artists_scanned": 1,
                "total_candidates": 30,
                "offset": 0,
                "returned": limit,
                "limit": limit,
                "has_more": True,
                "next_offset": limit,
                "truncated": True,
                "note": "page 0",
                "next_page_hint": "continue",
                "candidates": [{
                    "artist_id": pg_artist,
                    "artist": "Paging Duplicate Artist",
                    "a": {"release_id": 900001, "title": "A", "source": "itunes"},
                    "b": {"release_id": 900002, "title": "B", "source": "itunes"},
                    "protected_release_id": None,
                }],
            }
        return {
            "artists_scanned": 1,
            "total_candidates": 30,
            "offset": offset,
            "returned": 1,
            "limit": limit,
            "has_more": False,
            "next_offset": None,
            "truncated": False,
            "note": "last page",
            "next_page_hint": "done",
            "candidates": [{
                "artist_id": pg_artist,
                "artist": "Paging Duplicate Artist",
                "a": {"release_id": pg_it, "title": "Harbor Lights (feat. Guest)",
                      "source": "itunes"},
                "b": {"release_id": pg_mb, "title": "Harbor Lights",
                      "source": "musicbrainz"},
                "protected_release_id": None,
            }],
        }
    return await real_execute_async(name, arguments)


paging_prompts = []


async def paging_chat(messages, *, tools=None, config=None, **kwargs):
    paging_prompts.append([m.get("content") for m in messages])
    tool_msgs = [m for m in messages if m.get("role") == "tool"]
    user_msgs = [m.get("content") for m in messages if m.get("role") == "user"]
    if not tool_msgs:
        return {
            "content": "",
            "tool_calls": [{
                "id": "call_page_0",
                "type": "function",
                "function": {
                    "name": "find_dedup_candidates",
                    "arguments": json.dumps({"limit": 25, "offset": 0}),
                },
            }],
            "finish_reason": "tool_calls",
        }
    nudged = any(
        "produced no proposal and more pairs remain" in str(u)
        for u in user_msgs
    )
    if len(tool_msgs) == 1 and not nudged:
        return {
            "content": "None of the candidates are duplicates.",
            "finish_reason": "stop",
        }
    if len(tool_msgs) == 1 and nudged:
        return {
            "content": "",
            "tool_calls": [{
                "id": "call_page_next",
                "type": "function",
                "function": {
                    "name": "find_dedup_candidates",
                    "arguments": json.dumps({"limit": 25, "offset": 25}),
                },
            }],
            "finish_reason": "tool_calls",
        }
    if len(tool_msgs) == 2:
        return {
            "content": "",
            "tool_calls": [{
                "id": "call_page_prop",
                "type": "function",
                "function": {
                    "name": "propose_dedup_hide",
                    "arguments": json.dumps({
                        "release_a_id": pg_it,
                        "release_b_id": pg_mb,
                        "reason": "Same track, feature suffix only.",
                    }),
                },
            }],
            "finish_reason": "tool_calls",
        }
    return {
        "content": "Found a duplicate and prepared a confirmation card.",
        "finish_reason": "stop",
    }


assistant_tools.execute_tool_async = paging_execute_async
llm.chat = paging_chat
try:
    paging_res = asyncio.run(app._run_assistant_chat(
        [{"role": "user", "content": "Find duplicates and keep going until you find some."}],
        llm.get_config(),
    ))
finally:
    llm.chat = fake_chat
    assistant_tools.execute_tool_async = real_execute_async
paging_props = [e.get("proposal") for e in (paging_res.get("trace") or [])
                if isinstance(e.get("proposal"), dict)]
check("assistant turn: non-matching page auto-continues to next_offset",
      paging_res.get("status") == "ok"
      and paging_calls[:2] == [0, 25]
      and any(
          "produced no proposal and more pairs remain" in str(m)
          and "offset=25" in str(m)
          for call in paging_prompts for m in call
      )
      and any(
          p.get("kind") == "dedup_hide"
          and (p.get("hide") or {}).get("release_id") == pg_it
          for p in paging_props
      ),
      repr((paging_calls, paging_res)))

# After the tool-round budget is exhausted while reviewing candidates, the
# server gives the model a proposal-only rescue round so cards are still
# created from the pages already returned (and find_dedup_candidates is not
# offered again, so it cannot keep paging forever).
rs_artist = mk_artist("Rescue Card Artist")
rs_mb = mk_release("musicbrainz", "Afterglow", "Single", "2024-11-01", rs_artist)
rs_it = mk_release("itunes", "Afterglow (feat. Guest) - Single", "Single",
                   "2024-11-01", rs_artist)
rescue_find_results = []


async def rescue_execute_async(name, arguments):
    if name == "find_dedup_candidates":
        args = json.loads(arguments or "{}")
        offset = int(args.get("offset") or 0)
        rescue_find_results.append(offset)
        return {
            "artists_scanned": 1,
            "total_candidates": 999,
            "offset": offset,
            "returned": 1,
            "limit": 25,
            "has_more": True,
            "next_offset": offset + 25,
            "truncated": True,
            "note": "fake candidate page",
            "next_page_hint": "continue",
            "candidates": [{
                "artist_id": rs_artist,
                "artist": "Rescue Card Artist",
                "a": {"release_id": rs_it, "title": "Afterglow (feat. Guest)",
                      "source": "itunes"},
                "b": {"release_id": rs_mb, "title": "Afterglow",
                      "source": "musicbrainz"},
                "protected_release_id": None,
            }],
        }
    return await real_execute_async(name, arguments)


rescue_tool_sets = []
rescue_prompts = []


async def rescue_chat(messages, *, tools=None, config=None, **kwargs):
    names = [
        ((t.get("function") or {}).get("name") or "")
        for t in (tools or [])
    ]
    rescue_tool_sets.append(names)
    rescue_prompts.append(str(messages[-1].get("content") or ""))
    if "find_dedup_candidates" in names:
        count = sum(1 for m in messages if m.get("role") == "tool")
        return {
            "content": "",
            "tool_calls": [{
                "id": f"call_rescue_find_{count}",
                "type": "function",
                "function": {
                    "name": "find_dedup_candidates",
                    "arguments": json.dumps({"offset": count * 25}),
                },
            }],
            "finish_reason": "tool_calls",
        }
    if "propose_dedup_hide" in names:
        return {
            "content": "",
            "tool_calls": [{
                "id": "call_rescue_prop",
                "type": "function",
                "function": {
                    "name": "propose_dedup_hide",
                    "arguments": json.dumps({
                        "release_a_id": rs_it,
                        "release_b_id": rs_mb,
                        "reason": "Same track, feature suffix only.",
                    }),
                },
            }],
            "finish_reason": "tool_calls",
        }
    return {
        "content": "Prepared a confirmation card; more candidates remain.",
        "finish_reason": "stop",
    }


assistant_tools.execute_tool_async = rescue_execute_async
llm.chat = rescue_chat
try:
    rescue_res = asyncio.run(app._run_assistant_chat(
        [{"role": "user", "content": "Find duplicate candidates."}],
        llm.get_config(),
    ))
finally:
    llm.chat = fake_chat
    assistant_tools.execute_tool_async = real_execute_async
rescue_props = [e.get("proposal") for e in (rescue_res.get("trace") or [])
                if isinstance(e.get("proposal"), dict)]
check("assistant turn: max rounds rescue still creates proposal cards",
      rescue_res.get("status") == "ok"
      and len(rescue_find_results) == app._ASSISTANT_MAX_ROUNDS
      and any(
          names == ["propose_dedup_hide"]
          for names in rescue_tool_sets
      )
      and any(
          f"release_a_id={rs_it}" in prompt
          and f"release_b_id={rs_mb}" in prompt
          and "featured/with/prod. artist suffix" in prompt
          for prompt in rescue_prompts
      )
      and any(
          p.get("kind") == "dedup_hide"
          and (p.get("hide") or {}).get("release_id") == rs_it
          for p in rescue_props
      ),
      repr((rescue_find_results, rescue_tool_sets, rescue_prompts, rescue_res)))

# If even the rescue round only returns text claiming cards, the server must
# not pass the false claim through to the user.
rescue_claim_tool_sets = []


async def rescue_claim_chat(messages, *, tools=None, config=None, **kwargs):
    names = [
        ((t.get("function") or {}).get("name") or "")
        for t in (tools or [])
    ]
    rescue_claim_tool_sets.append(names)
    if "find_dedup_candidates" in names:
        count = sum(1 for m in messages if m.get("role") == "tool")
        return {
            "content": "",
            "tool_calls": [{
                "id": f"call_claim_find_{count}",
                "type": "function",
                "function": {
                    "name": "find_dedup_candidates",
                    "arguments": json.dumps({"offset": count * 25}),
                },
            }],
            "finish_reason": "tool_calls",
        }
    return {
        "content": "I've created confirmation cards for the plausible duplicates.",
        "finish_reason": "stop",
    }


assistant_tools.execute_tool_async = rescue_execute_async
llm.chat = rescue_claim_chat
try:
    claim_res = asyncio.run(app._run_assistant_chat(
        [{"role": "user", "content": "Find duplicate candidates."}],
        llm.get_config(),
    ))
finally:
    llm.chat = fake_chat
    assistant_tools.execute_tool_async = real_execute_async
check("assistant turn: false card claim after rescue is replaced",
      claim_res.get("status") == "ok"
      and not app._assistant_claims_cards(claim_res.get("reply") or "")
      and "did not create any new confirmation cards"
          in str(claim_res.get("reply") or ""),
      repr((rescue_claim_tool_sets, claim_res)))

# Reproduce the end of the exported chat: the model replies "cards are
# generated as interactive UI elements ... scroll up" without calling any
# tool. The server must treat that as an unsupported card claim, retry with a
# correction that forbids "scroll up" excuses, and get a real card created.
sc_artist = mk_artist("Show Cards Artist")
sc_mb = mk_release("musicbrainz", "Nightfall", "Single", "2024-12-01", sc_artist)
sc_it = mk_release("itunes", "Nightfall (feat. Guest) - Single", "Single",
                   "2024-12-01", sc_artist)
show_calls = []


async def show_cards_chat(messages, *, tools=None, config=None, **kwargs):
    tool_msgs = [m for m in messages if m.get("role") == "tool"]
    show_calls.append([
        m.get("content") for m in messages if m.get("role") == "user"
    ])
    if not tool_msgs:
        if any("scroll up" in str(m.get("content") or "")
               and "Never tell the user" in str(m.get("content") or "")
               for m in messages if m.get("role") == "user"):
            return {
                "content": "",
                "tool_calls": [{
                    "id": "call_show_prop",
                    "type": "function",
                    "function": {
                        "name": "propose_dedup_hide",
                        "arguments": json.dumps({
                            "release_a_id": sc_it,
                            "release_b_id": sc_mb,
                            "reason": "Same song with featured artist suffix.",
                        }),
                    },
                }],
                "finish_reason": "tool_calls",
            }
        return {
            "content": (
                "The confirmation cards are generated as interactive UI "
                "elements within the chat history rather than as plain text. "
                "If you don't see them immediately, please try scrolling up to "
                "view the previous messages."
            ),
            "finish_reason": "stop",
        }
    return {
        "content": "Prepared a confirmation card for Nightfall.",
        "finish_reason": "stop",
    }


llm.chat = show_cards_chat
try:
    show_res = asyncio.run(app._run_assistant_chat(
        [{"role": "user", "content": "you have not. show me the proposal cards"}],
        llm.get_config(),
    ))
finally:
    llm.chat = fake_chat
show_props = [e.get("proposal") for e in (show_res.get("trace") or [])
              if isinstance(e.get("proposal"), dict)]
check("assistant turn: export 'scroll up' card claim retried into real card",
      show_res.get("status") == "ok"
      and "scroll" not in str(show_res.get("reply") or "").lower()
      and len(show_calls) >= 3
      and any(
          "Never tell the user to scroll up" in str(content)
          for call in show_calls for content in call
      )
      and any(
          p.get("kind") == "dedup_hide"
          and (p.get("hide") or {}).get("release_id") == sc_it
          for p in show_props
      ),
      repr((show_calls, show_props, show_res)))

# =====================================================================
print("\n=== 13. configurable source priority + re-evaluation ===")
from starlette.requests import Request  # noqa: E402


async def _req_json(method, payload):
    payload_bytes = json.dumps(payload).encode()
    sent = [False]

    async def receive():
        if not sent[0]:
            sent[0] = True
            return {"type": "http.request", "body": payload_bytes,
                    "more_body": False}
        return {"type": "http.disconnect"}

    scope = {
        "type": "http", "method": method, "path": "/",
        "headers": [(b"content-type", b"application/json")],
    }
    return Request(scope, receive)


# ---- defaults, validation, persistence/cache ----
db.set_source_priority(db.DEFAULT_SOURCE_PRIORITY)
check("priority: default order",
      db.get_source_priority() == [
          "musicbrainz", "itunes", "bandcamp", "soundcloud", "deezer"])
check("priority: default ranks + unknown last",
      db.source_priority("musicbrainz") < db.source_priority("itunes")
      < db.source_priority("bandcamp") < db.source_priority("soundcloud")
      < db.source_priority("deezer")
      and db.source_priority("mystery") == len(db.KNOWN_SOURCES)
      and db.source_priority("MUSICBRAINZ") == 0)
for sp_label, sp_value in (
    ("non-list", {"musicbrainz": 0}),
    ("string", "musicbrainz"),
    ("unknown", ["musicbrainz", "spotify"]),
    ("duplicate", ["musicbrainz", "musicbrainz"]),
    ("non-string", ["musicbrainz", 3]),
):
    try:
        db.clean_source_priority(sp_value)
        sp_rejected = False
    except ValueError:
        sp_rejected = True
    check(f"priority validation rejects {sp_label}", sp_rejected)
check("priority validation normalizes + appends missing",
      db.clean_source_priority(["  Deezer ", "ITUNES"])
      == ["deezer", "itunes", "musicbrainz", "bandcamp", "soundcloud"])
sp_custom = db.set_source_priority(
    ["deezer", "soundcloud", "itunes", "bandcamp"])
check("priority persist appends missing + refreshes ranks",
      sp_custom == ["deezer", "soundcloud", "itunes", "bandcamp",
                    "musicbrainz"]
      and db.source_priority("deezer") < db.source_priority("soundcloud")
      < db.source_priority("itunes") < db.source_priority("bandcamp")
      < db.source_priority("musicbrainz"))
db.set_meta("setting_source_priority", "{bad json")
check("priority invalid stored JSON falls back to defaults",
      db.get_source_priority() == db.DEFAULT_SOURCE_PRIORITY)
db.set_meta("setting_source_priority", json.dumps(["deezer"]))
check("priority partial stored list appends defaults",
      db.get_source_priority() == [
          "deezer", "musicbrainz", "itunes", "bandcamp", "soundcloud"])
db.set_source_priority(db.DEFAULT_SOURCE_PRIORITY)

# ---- settings endpoints ----
sp_get = asyncio.run(app.get_source_priority())
check("priority GET returns order + defaults",
      sp_get["priority"] == db.DEFAULT_SOURCE_PRIORITY
      and sp_get["defaults"] == db.DEFAULT_SOURCE_PRIORITY, repr(sp_get))
sp_req = asyncio.run(_req_json("PUT", {"priority": ["bogus"]}))
sp_res = asyncio.run(app.put_source_priority(sp_req))
check("priority PUT rejects invalid without persisting",
      sp_res.get("status") == "error"
      and "unknown source" in sp_res.get("message", "")
      and db.get_source_priority() == db.DEFAULT_SOURCE_PRIORITY, repr(sp_res))
sp_req = asyncio.run(_req_json("PUT", {"priority": ["itunes", "musicbrainz"]}))
sp_res = asyncio.run(app.put_source_priority(sp_req))
check("priority PUT persists + runs global dedupe",
      sp_res.get("status") == "ok"
      and sp_res.get("priority") == [
          "itunes", "musicbrainz", "bandcamp", "soundcloud", "deezer"]
      and "hidden" in (sp_res.get("dedupe") or {})
      and db.get_meta("dedup_priority_applied")
      == json.dumps(db.get_source_priority()), repr(sp_res))
sp_res = asyncio.run(app.save_settings(asyncio.run(_req_json(
    "POST", {"source_priority": "garbage", "theme": "warm"}))))
check("priority skipped by generic settings POST",
      sp_res.get("status") == "ok"
      and db.get_source_priority() == [
          "itunes", "musicbrainz", "bandcamp", "soundcloud", "deezer"])
db.set_source_priority(db.DEFAULT_SOURCE_PRIORITY)
asyncio.run(app._dedupe_releases())

# ---- stale tracking ----
check("priority fresh after global pass", not app._dedup_priority_stale())
db.set_source_priority(["itunes", "musicbrainz", "bandcamp",
                        "soundcloud", "deezer"])
check("priority stale after direct change", app._dedup_priority_stale())
sp_scope_artist = mk_artist("Priority Scope Artist")
asyncio.run(app._dedupe_releases(artist_id=sp_scope_artist))
check("priority scoped pass does not mark applied globally",
      app._dedup_priority_stale())
asyncio.run(app._dedupe_releases())
check("priority global pass clears stale", not app._dedup_priority_stale())
db.get_db().execute(
    "DELETE FROM meta WHERE key = 'dedup_priority_applied'")
db.get_db().commit()
check("priority missing meta stale only when non-default",
      app._dedup_priority_stale())
db.set_source_priority(db.DEFAULT_SOURCE_PRIORITY)
check("priority missing meta + default not stale",
      not app._dedup_priority_stale())

# ---- title pass re-evaluation + protection ----
sp_t = mk_artist("Priority Title Artist")
sp_t_mb = mk_release("musicbrainz", "Amber Sky", "Album", "2024-06-01", sp_t)
sp_t_it = mk_release("itunes", "Amber Sky", "Album", "2024-06-01", sp_t)
asyncio.run(app._dedupe_releases())
check("priority title default hides itunes",
      rel_row(sp_t_mb)["is_visible"] == 1
      and rel_row(sp_t_it)["is_visible"] == 0
      and rel_row(sp_t_it)["hidden_reason"] == db.HIDE_REASON_DEDUP_TITLE
      and rel_row(sp_t_it)["duplicate_of"] == sp_t_mb,
      repr(rel_row(sp_t_it)))
db.set_source_priority(["itunes", "musicbrainz", "bandcamp",
                        "soundcloud", "deezer"])
sp_dres = asyncio.run(app._dedupe_releases())
check("priority title swap restores itunes + hides MB",
      rel_row(sp_t_it)["is_visible"] == 1
      and rel_row(sp_t_it)["hidden_reason"] == ""
      and rel_row(sp_t_mb)["is_visible"] == 0
      and rel_row(sp_t_mb)["hidden_reason"] == db.HIDE_REASON_DEDUP_TITLE
      and rel_row(sp_t_mb)["duplicate_of"] == sp_t_it
      and sp_dres["hidden"] >= 1 and sp_dres["restored"] >= 1,
      repr((sp_dres, rel_row(sp_t_mb), rel_row(sp_t_it))))

sp_m = mk_artist("Priority Manual Artist")
sp_m_mb = mk_release("musicbrainz", "Quiet Harbor", "Album",
                     "2024-06-01", sp_m)
sp_m_it = mk_release("itunes", "Quiet Harbor", "Album", "2024-06-01", sp_m)
db.set_release_visible(sp_m_it, False)
asyncio.run(app._dedupe_releases())
check("priority manual hidden row untouched",
      rel_row(sp_m_it)["is_visible"] == 0
      and rel_row(sp_m_it)["hidden_reason"] == db.HIDE_REASON_MANUAL
      and rel_row(sp_m_mb)["is_visible"] == 1)

sp_r = mk_artist("Priority Restored Title Artist")
sp_r_mb = mk_release("musicbrainz", "Silver Lining", "Album",
                     "2024-06-01", sp_r)
sp_r_it = mk_release("itunes", "Silver Lining", "Album",
                     "2024-06-01", sp_r)
db.hide_release_as_duplicate(sp_r_it, db.HIDE_REASON_DEDUP_TITLE, sp_r_mb)
db.set_release_visible(sp_r_it, True)
db.set_source_priority(db.DEFAULT_SOURCE_PRIORITY)
asyncio.run(app._dedupe_releases())
check("priority restored title copy stays visible",
      rel_row(sp_r_it)["is_visible"] == 1
      and rel_row(sp_r_it)["dedup_ignored"] == 1,
      repr(rel_row(sp_r_it)))

# ---- AI direction + confirmed re-evaluation ----
db.set_source_priority(["itunes", "musicbrainz", "bandcamp",
                        "soundcloud", "deezer"])
sp_ai = mk_artist("Priority AI Order Artist")
sp_ai_mb = mk_release("musicbrainz", "Orbit Sessions", "Album",
                      "2024-06-01", sp_ai)
sp_ai_it = mk_release("itunes", "Orbit", "Album", "2024-06-01", sp_ai)
sp_dir = dedup_ai.choose_direction(rel_row(sp_ai_mb), rel_row(sp_ai_it))
check("priority choose_direction follows custom order",
      sp_dir is not None and sp_dir[0]["id"] == sp_ai_mb
      and sp_dir[1]["id"] == sp_ai_it, repr(sp_dir))
sp_prop = assistant_tools.execute_tool("propose_dedup_hide", {
    "release_a_id": sp_ai_mb, "release_b_id": sp_ai_it,
})
check("priority proposal follows custom order",
      ((sp_prop.get("proposal") or {}).get("hide") or {}).get("release_id")
      == sp_ai_mb
      and ((sp_prop.get("proposal") or {}).get("keeper")
           or {}).get("release_id") == sp_ai_it, repr(sp_prop))

db.set_source_priority(db.DEFAULT_SOURCE_PRIORITY)
asyncio.run(app._dedupe_releases())
sp_c = mk_artist("Priority Confirmed AI Artist")
sp_c_mb = mk_release("musicbrainz", "Lantern Glow", "Album",
                     "2024-07-01", sp_c)
sp_c_it = mk_release("itunes", "Lantern", "Album", "2024-07-01", sp_c)
sp_cres = app._confirm_dedup_hide(None, sp_c_mb, sp_c_it)
check("priority confirmed AI default hides itunes",
      sp_cres.get("status") == "ok"
      and rel_row(sp_c_it)["is_visible"] == 0
      and rel_row(sp_c_it)["hidden_reason"] == db.HIDE_REASON_DEDUP_AI
      and rel_row(sp_c_it)["duplicate_of"] == sp_c_mb, repr(sp_cres))
db.set_source_priority(["itunes", "musicbrainz", "bandcamp",
                        "soundcloud", "deezer"])
sp_dres = asyncio.run(app._dedupe_releases())
check("priority confirmed AI pair swaps on change",
      rel_row(sp_c_it)["is_visible"] == 1
      and rel_row(sp_c_it)["hidden_reason"] == ""
      and rel_row(sp_c_it)["duplicate_of"] is None
      and rel_row(sp_c_mb)["is_visible"] == 0
      and rel_row(sp_c_mb)["hidden_reason"] == db.HIDE_REASON_DEDUP_AI
      and rel_row(sp_c_mb)["duplicate_of"] == sp_c_it
      and sp_dres["hidden"] >= 1 and sp_dres["restored"] >= 1,
      repr((sp_dres, rel_row(sp_c_mb), rel_row(sp_c_it))))

db.set_source_priority(db.DEFAULT_SOURCE_PRIORITY)
asyncio.run(app._dedupe_releases())
sp_s = mk_artist("Priority Confirmed Suggestion Artist")
sp_s_mb = mk_release("musicbrainz", "Velvet Tide", "Album",
                     "2024-07-01", sp_s)
sp_s_it = mk_release("itunes", "Velvet", "Album", "2024-07-01", sp_s)
sp_sid = db.create_dedup_suggestion(
    artist_id=sp_s, hide_release=sp_s_mb, keeper_release=sp_s_it,
    confidence=0.8, reason="Same release.")
sp_sres = app._confirm_dedup_hide(sp_sid, None, None)
check("priority confirm suggestion hides computed loser",
      sp_sres.get("status") == "ok"
      and rel_row(sp_s_it)["is_visible"] == 0
      and db.get_dedup_suggestion(sp_sid)["hide_release"] == sp_s_it
      and db.get_dedup_suggestion(sp_sid)["keeper_release"] == sp_s_mb,
      repr((sp_sres, db.get_dedup_suggestion(sp_sid))))
db.set_source_priority(["itunes", "musicbrainz", "bandcamp",
                        "soundcloud", "deezer"])
asyncio.run(app._dedupe_releases())
sp_srow = db.get_dedup_suggestion(sp_sid)
check("priority confirmed suggestion swaps + rewrites direction",
      rel_row(sp_s_mb)["is_visible"] == 0
      and rel_row(sp_s_mb)["hidden_reason"] == db.HIDE_REASON_DEDUP_AI
      and rel_row(sp_s_it)["is_visible"] == 1
      and sp_srow["status"] == db.DEDUP_SUGGESTION_CONFIRMED
      and sp_srow["hide_release"] == sp_s_mb
      and sp_srow["keeper_release"] == sp_s_it,
      repr((sp_srow, rel_row(sp_s_mb), rel_row(sp_s_it))))

# Reversed target slot already occupied -> direction update returns False
# without raising, hidden state still swaps correctly.
sp_u = mk_artist("Priority Unique Collision Artist")
sp_u_mb = mk_release("musicbrainz", "Frost Byte", "Album",
                     "2024-07-01", sp_u)
sp_u_it = mk_release("itunes", "Frost", "Album", "2024-07-01", sp_u)
db.create_dedup_suggestion(
    artist_id=sp_u, hide_release=sp_u_it, keeper_release=sp_u_mb,
    confidence=0.4, reason="blocker")
sp_conf = db.create_dedup_suggestion(
    artist_id=sp_u, hide_release=sp_u_mb, keeper_release=sp_u_it,
    confidence=0.6, reason="confirmed old")
db.set_dedup_suggestion_status(sp_conf, db.DEDUP_SUGGESTION_CONFIRMED)
db.set_dedup_pair_decision(sp_u, sp_u_mb, sp_u_it,
                           db.DEDUP_PAIR_DECISION_CONFIRMED, origin="ai")
db.hide_release_as_duplicate(sp_u_mb, db.HIDE_REASON_DEDUP_AI, sp_u_it)
db.set_source_priority(db.DEFAULT_SOURCE_PRIORITY)
asyncio.run(app._dedupe_releases())
check("priority UNIQUE collision tolerated while swapping state",
      rel_row(sp_u_mb)["is_visible"] == 1
      and rel_row(sp_u_it)["is_visible"] == 0
      and rel_row(sp_u_it)["hidden_reason"] == db.HIDE_REASON_DEDUP_AI
      and rel_row(sp_u_it)["duplicate_of"] == sp_u_mb,
      repr((rel_row(sp_u_mb), rel_row(sp_u_it))))

# Legacy row with no decision/suggestion (duplicate_of fallback)
sp_l = mk_artist("Priority Legacy AI Artist")
sp_l_mb = mk_release("musicbrainz", "Cinder Path", "Album",
                     "2024-07-01", sp_l)
sp_l_it = mk_release("itunes", "Cinder", "Album", "2024-07-01", sp_l)
db.hide_release_as_duplicate(sp_l_it, db.HIDE_REASON_DEDUP_AI, sp_l_mb)
db.set_source_priority(["deezer", "itunes", "musicbrainz",
                        "bandcamp", "soundcloud"])
asyncio.run(app._dedupe_releases())
db.set_source_priority(["itunes", "musicbrainz", "bandcamp",
                        "soundcloud", "deezer"])
asyncio.run(app._dedupe_releases())
check("priority legacy dedup_ai row re-evaluated",
      rel_row(sp_l_it)["is_visible"] == 1
      and rel_row(sp_l_mb)["is_visible"] == 0
      and rel_row(sp_l_mb)["hidden_reason"] == db.HIDE_REASON_DEDUP_AI
      and rel_row(sp_l_mb)["duplicate_of"] == sp_l_it,
      repr((rel_row(sp_l_mb), rel_row(sp_l_it))))

# Restored AI loser is protected; both restored stay visible
db.set_source_priority(db.DEFAULT_SOURCE_PRIORITY)
asyncio.run(app._dedupe_releases())
sp_p = mk_artist("Priority Protected AI Artist")
sp_p_mb = mk_release("musicbrainz", "Maple Drift", "Album",
                     "2024-07-01", sp_p)
sp_p_it = mk_release("itunes", "Maple", "Album", "2024-07-01", sp_p)
db.hide_release_as_duplicate(sp_p_it, db.HIDE_REASON_DEDUP_AI, sp_p_mb)
db.set_dedup_pair_decision(sp_p, sp_p_mb, sp_p_it,
                           db.DEDUP_PAIR_DECISION_CONFIRMED, origin="ai")
db.set_release_visible(sp_p_it, True)
db.set_source_priority(["itunes", "musicbrainz", "bandcamp",
                        "soundcloud", "deezer"])
asyncio.run(app._dedupe_releases())
check("priority restored AI copy protected",
      rel_row(sp_p_it)["is_visible"] == 1
      and rel_row(sp_p_it)["dedup_ignored"] == 1
      and rel_row(sp_p_mb)["is_visible"] == 0
      and rel_row(sp_p_mb)["hidden_reason"] == db.HIDE_REASON_DEDUP_AI,
      repr((rel_row(sp_p_it), rel_row(sp_p_mb))))
db.set_release_visible(sp_p_mb, True)
db.set_source_priority(["deezer", "musicbrainz", "itunes",
                        "bandcamp", "soundcloud"])
asyncio.run(app._dedupe_releases())
check("priority both restored AI copies visible",
      rel_row(sp_p_it)["is_visible"] == 1
      and rel_row(sp_p_mb)["is_visible"] == 1)

sp_skip = mk_artist("Priority Skip Manual AI Artist")
sp_skip_mb = mk_release("musicbrainz", "Umbra Lane", "Album",
                        "2024-07-01", sp_skip)
sp_skip_it = mk_release("itunes", "Umbra", "Album", "2024-07-01", sp_skip)
db.set_dedup_pair_decision(sp_skip, sp_skip_mb, sp_skip_it,
                           db.DEDUP_PAIR_DECISION_CONFIRMED, origin="ai")
db.set_release_visible(sp_skip_it, False)
db.set_source_priority(["itunes", "musicbrainz", "bandcamp",
                        "soundcloud", "deezer"])
asyncio.run(app._dedupe_releases())
check("priority manual hidden AI pair participant untouched",
      rel_row(sp_skip_it)["is_visible"] == 0
      and rel_row(sp_skip_it)["hidden_reason"] == db.HIDE_REASON_MANUAL
      and rel_row(sp_skip_mb)["is_visible"] == 1)

# Chained title + AI: old C hidden B by title, AI hid A under B; new order
# favors A above both -> A restored, B re-tagged under the AI pair.
db.set_source_priority(db.DEFAULT_SOURCE_PRIORITY)
asyncio.run(app._dedupe_releases())
sp_ch = mk_artist("Priority Chain Artist")
sp_ch_c = mk_release("musicbrainz", "Lantern", "Album",
                     "2024-09-01", sp_ch)
sp_ch_b = mk_release("itunes", "Lantern", "Album", "2024-09-01", sp_ch)
sp_ch_a = mk_release("bandcamp", "Lantern Glow", "Album",
                     "2024-09-01", sp_ch)
db.set_dedup_pair_decision(sp_ch, sp_ch_a, sp_ch_b,
                           db.DEDUP_PAIR_DECISION_CONFIRMED, origin="ai")
db.hide_release_as_duplicate(sp_ch_a, db.HIDE_REASON_DEDUP_AI, sp_ch_b)
asyncio.run(app._dedupe_releases())
check("priority chain baseline",
      rel_row(sp_ch_c)["is_visible"] == 1
      and rel_row(sp_ch_b)["hidden_reason"] == db.HIDE_REASON_DEDUP_TITLE
      and rel_row(sp_ch_a)["hidden_reason"] == db.HIDE_REASON_DEDUP_AI)
db.set_source_priority(["bandcamp", "musicbrainz", "itunes",
                        "soundcloud", "deezer"])
asyncio.run(app._dedupe_releases())
check("priority chain restores AI copy above title-hidden keeper",
      rel_row(sp_ch_a)["is_visible"] == 1
      and rel_row(sp_ch_c)["is_visible"] == 1
      and rel_row(sp_ch_b)["is_visible"] == 0
      and rel_row(sp_ch_b)["hidden_reason"] == db.HIDE_REASON_DEDUP_AI
      and rel_row(sp_ch_b)["duplicate_of"] == sp_ch_a,
      repr((rel_row(sp_ch_a), rel_row(sp_ch_b), rel_row(sp_ch_c))))

# Tracklist pass remains intact across priority changes; policy bumped.
db.set_source_priority(db.DEFAULT_SOURCE_PRIORITY)
asyncio.run(app._dedupe_releases())
sp_tr = mk_artist("Priority Tracklist Artist")
sp_tr_album = mk_release("musicbrainz", "Deep Current", "Album",
                         "2024-08-01", sp_tr,
                         track_titles=["Breakwater", "Second Wind"])
sp_tr_single = mk_release("soundcloud", "Breakwater", "Single",
                          "2024-08-01", sp_tr)
asyncio.run(app._dedupe_releases())
db.set_source_priority(["soundcloud", "musicbrainz", "itunes",
                        "bandcamp", "deezer"])
asyncio.run(app._dedupe_releases())
check("priority tracklist dedup still hides album track",
      rel_row(sp_tr_album)["is_visible"] == 1
      and rel_row(sp_tr_single)["is_visible"] == 0
      and rel_row(sp_tr_single)["hidden_reason"] == db.HIDE_REASON_DEDUP_TRACK,
      repr(rel_row(sp_tr_single)))
check("priority dedup policy version bumped", app.DEDUP_POLICY_VERSION == 6)
db.set_source_priority(db.DEFAULT_SOURCE_PRIORITY)
asyncio.run(app._dedupe_releases())

# =====================================================================
print("\n=== 14. visual collaboration grouping ===")
# =====================================================================
from fastapi import Response as FastAPIResponse  # noqa: E402


def call_list_releases(**overrides):
    params = dict(
        response=FastAPIResponse(),
        artist_id=None,
        type=None,
        unseen_only=False,
        include_hidden=False,
        hidden_only=False,
        hidden_reason="",
        q="",
        when="",
        source="",
        unseen_bucket="",
        sort="date",
        limit=60,
        cursor="",
        favorites=False,
    )
    params.update(overrides)
    response = params["response"]
    result = asyncio.run(app.list_releases(**params))
    return result, response


collab_a = mk_artist("Collab Alpha Artist")
collab_b = mk_artist("Collab Beta Artist")
collab_c = mk_artist("Collab Gamma Artist")
collab_mb = "11111111-2222-4333-8444-555555555555"
collab_a_mb = mk_release(
    "musicbrainz", "Verify Collab Moon", "Single", "2024-05-01", collab_a,
    mbid=collab_mb, credits='[{"name": "Collab Beta Artist"}]',
)
collab_b_mb = mk_release(
    "musicbrainz", "Verify Collab Moon", "Single", "2024-05-01", collab_b,
    mbid=collab_mb, credits='[{"name": "Collab Alpha Artist"}]',
)
rows, resp = call_list_releases(q="Verify Collab Moon")
check(
    "collab API folds same-MBID cross-artist copies",
    len(rows) == 1
    and len(rows[0].get("collab_members") or []) == 2
    and {m["artist_id"] for m in rows[0]["collab_members"]}
    == {collab_a, collab_b}
    and resp.headers["X-Total-Count"] == "1",
    repr(rows),
)
check(
    "collab folding leaves DB rows visible and untouched",
    all(
        rel_row(rid)["is_visible"] == 1
        and rel_row(rid)["duplicate_of"] is None
        and rel_row(rid)["hidden_reason"] == ""
        for rid in (collab_a_mb, collab_b_mb)
    ),
    repr((rel_row(collab_a_mb), rel_row(collab_b_mb))),
)

# A strong-key group absorbs an extra lower-priority platform copy (e.g.
# iTunes under one of the MB artists), but displays only its winning source.
collab_strong_mix_mbid = "11111111-2222-4333-8444-555555555550"
collab_mix_a_mb = mk_release(
    "musicbrainz", "Verify Collab Strong Mix", "Single", "2024-06-05",
    collab_a, mbid=collab_strong_mix_mbid,
)
collab_mix_b_mb = mk_release(
    "musicbrainz", "Verify Collab Strong Mix", "Single", "2024-06-05",
    collab_b, mbid=collab_strong_mix_mbid,
)
collab_mix_a_it = mk_release(
    "itunes", "Verify Collab Strong Mix - Single", "Single", "2024-06-05",
    collab_a, mbid="6849000001", itunes_collection_id="6849000001",
)
rows, resp = call_list_releases(q="Verify Collab Strong Mix")
grouped_rows = [r for r in rows if r.get("collab_members")]
mix_members = grouped_rows[0]["collab_members"] if grouped_rows else []
check(
    "collab group absorbs lower-priority platform copy but displays one source",
    len(rows) == 1
    and resp.headers["X-Total-Count"] == "1"
    and rows[0]["source"] == "musicbrainz"
    and rows[0]["id"] in (collab_mix_a_mb, collab_mix_b_mb)
    and {m["id"] for m in mix_members}
    == {collab_mix_a_mb, collab_mix_b_mb, collab_mix_a_it}
    and {m["id"] for m in mix_members if m["collab_suppressed"]}
    == {collab_mix_a_it}
    and all(
        rel_row(rid)["is_visible"] == 1 and rel_row(rid)["hidden_reason"] == ""
        for rid in (collab_mix_a_mb, collab_mix_b_mb, collab_mix_a_it)
    ),
    repr(rows),
)

# Changing source priority flips which copy represents the same group; the
# other source copies remain stored/visible but visually suppressed.
db.set_source_priority(
    ["itunes", "musicbrainz", "bandcamp", "soundcloud", "deezer"]
)
try:
    rows, resp = call_list_releases(q="Verify Collab Strong Mix")
    flip_members = rows[0]["collab_members"] if rows and rows[0].get("collab_members") else []
    check(
        "collab card representative follows source priority without DB changes",
        len(rows) == 1
        and resp.headers["X-Total-Count"] == "1"
        and rows[0]["source"] == "itunes"
        and rows[0]["id"] == collab_mix_a_it
        and {m["id"] for m in flip_members if m["collab_suppressed"]}
        == {collab_mix_a_mb, collab_mix_b_mb}
        and all(
            rel_row(rid)["is_visible"] == 1
            for rid in (collab_mix_a_mb, collab_mix_b_mb, collab_mix_a_it)
        ),
        repr(rows),
    )
finally:
    db.set_source_priority(db.DEFAULT_SOURCE_PRIORITY)

# Source credit order beats feed/first-seen order when three artists' credit
# rows provide pairwise constraints: source order Gamma -> Alpha -> Beta.
collab_order_mbid = "11111111-2222-4333-8444-555555555554"
mk_release(
    "musicbrainz", "Verify Collab Ordered", "Single", "2024-06-06",
    collab_a, mbid=collab_order_mbid,
    credits='[{"name": "Collab Gamma Artist"}, {"name": "Collab Beta Artist"}]',
)
mk_release(
    "musicbrainz", "Verify Collab Ordered", "Single", "2024-06-06",
    collab_b, mbid=collab_order_mbid,
    credits='[{"name": "Collab Gamma Artist"}, {"name": "Collab Alpha Artist"}]',
)
mk_release(
    "musicbrainz", "Verify Collab Ordered", "Single", "2024-06-06",
    collab_c, mbid=collab_order_mbid,
    credits='[{"name": "Collab Alpha Artist"}, {"name": "Collab Beta Artist"}]',
)
rows, resp = call_list_releases(q="Verify Collab Ordered")
ordered_names = []
if rows:
    for member in rows[0].get("collab_members") or []:
        if member["artist_name"] not in ordered_names:
            ordered_names.append(member["artist_name"])
check(
    "collab members follow source artist-credit order",
    len(rows) == 1
    and resp.headers["X-Total-Count"] == "1"
    and ordered_names
    == ["Collab Gamma Artist", "Collab Alpha Artist", "Collab Beta Artist"],
    repr((ordered_names, rows)),
)

# Cross-source copies: normalized title (trailing "- Single" ignored) + same
# date/type under different artists fold even without a shared platform ID.
collab_cross_dz = mk_release(
    "deezer", "Verify Cross Collab (Remix)", "Single", "2024-06-02", collab_a,
    deezer_album_id=880011,
)
collab_cross_mb = mk_release(
    "musicbrainz", "Verify Cross Collab (Remix) - Single", "Single",
    "2024-06-02", collab_b, mbid="11111111-2222-4333-8444-666666666666",
)
rows, resp = call_list_releases(q="Verify Cross Collab")
cross_members = rows[0].get("collab_members") or [] if rows else []
check(
    "collab API folds cross-source title/date/type copies",
    len(rows) == 1
    and len(cross_members) == 2
    and {m["source"] for m in cross_members} == {"deezer", "musicbrainz"}
    and rows[0]["source"] == "musicbrainz"
    and {m["id"] for m in cross_members if m["collab_suppressed"]}
    == {collab_cross_dz}
    and resp.headers["X-Total-Count"] == "1",
    repr(rows),
)

# Same source but different canonical IDs = two distinct releases, even when
# title/date/type match (e.g. two artists releasing same-named singles).
collab_split_a = mk_release(
    "musicbrainz", "Verify Collab Split", "Single", "2024-06-03", collab_a,
    mbid="11111111-2222-4333-8444-777777777777",
)
collab_split_b = mk_release(
    "musicbrainz", "Verify Collab Split", "Single", "2024-06-03", collab_b,
    mbid="11111111-2222-4333-8444-888888888888",
)
rows, resp = call_list_releases(q="Verify Collab Split")
check(
    "collab API keeps same-source distinct IDs separate",
    len(rows) == 2
    and all(not r.get("collab_members") for r in rows)
    and resp.headers["X-Total-Count"] == "2",
    repr(rows),
)

# A conflicting same-source pair blocks cross-source folding in that bucket,
# even when a third copy lives on another platform.
collab_conf_a = mk_release(
    "musicbrainz", "Verify Collab Conflict", "Single", "2024-06-04", collab_a,
    mbid="11111111-2222-4333-8444-999999999991",
)
collab_conf_b = mk_release(
    "musicbrainz", "Verify Collab Conflict", "Single", "2024-06-04", collab_b,
    mbid="11111111-2222-4333-8444-999999999992",
)
collab_conf_c = mk_release(
    "deezer", "Verify Collab Conflict", "Single", "2024-06-04", collab_c,
    deezer_album_id=880012,
)
rows, resp = call_list_releases(q="Verify Collab Conflict")
check(
    "collab API refuses soft merge when a source conflicts",
    len(rows) == 3
    and all(not r.get("collab_members") for r in rows)
    and resp.headers["X-Total-Count"] == "3",
    repr(rows),
)

# Filtering to one artist returns that artist's own row, ungrouped.
rows, resp = call_list_releases(q="Verify Collab Moon", artist_id=collab_a)
check(
    "collab artist filter returns only that artist's row ungrouped",
    len(rows) == 1
    and rows[0]["id"] == collab_a_mb
    and "collab_members" not in rows[0]
    and resp.headers["X-Total-Count"] == "1",
    repr(rows),
)

# Group-aware pagination: three combined groups paged two + one with cursors.
for label, rdate, mbid in (
    ("A", "2024-04-01", "21111111-2222-4333-8444-555555555551"),
    ("B", "2024-04-02", "21111111-2222-4333-8444-555555555552"),
    ("C", "2024-04-03", "21111111-2222-4333-8444-555555555553"),
):
    mk_release(
        "musicbrainz", f"Verify Collab Page {label}", "Single", rdate,
        collab_a, mbid=mbid,
    )
    mk_release(
        "musicbrainz", f"Verify Collab Page {label}", "Single", rdate,
        collab_b, mbid=mbid,
    )
page1, resp1 = call_list_releases(q="Verify Collab Page", limit=2)
cursor1 = resp1.headers["X-Next-Cursor"]
page2, resp2 = call_list_releases(
    q="Verify Collab Page", limit=2, cursor=cursor1
)
page1_titles = [r["title"] for r in page1]
page2_titles = [r["title"] for r in page2]
page_ids = {r["id"] for r in page1} | {r["id"] for r in page2}
check(
    "collab API paginates grouped cards without duplicates",
    resp1.headers["X-Total-Count"] == "3"
    and resp2.headers["X-Total-Count"] == "3"
    and len(page1) == 2
    and len(page2) == 1
    and bool(cursor1)
    and resp2.headers["X-Next-Cursor"] == ""
    and page2_titles == ["Verify Collab Page A"]
    and len(page_ids) == 3
    and all(len(r.get("collab_members") or []) == 2 for r in page1 + page2),
    repr((page1_titles, page2_titles, resp1.headers, resp2.headers)),
)
# Legacy untagged date cursor still accepted by the grouped path.
legacy_cursor = "|".join([
    page1[1].get("release_date") or "",
    page1[1].get("first_seen_at") or "",
    str(page1[1]["id"]),
])
legacy_page, _ = call_list_releases(
    q="Verify Collab Page", limit=2, cursor=legacy_cursor
)
check(
    "collab API accepts legacy untagged date cursor",
    [r["title"] for r in legacy_page] == ["Verify Collab Page A"],
    repr([r["title"] for r in legacy_page]),
)

# Recent and artist sorts keep grouped pagination + total counts consistent.
for sort_mode in ("recent", "artist"):
    seen_titles = []
    next_page_cursor = ""
    page_count = 0
    totals_ok = True
    while True:
        page, page_resp = call_list_releases(
            q="Verify Collab Page", sort=sort_mode, limit=2,
            cursor=next_page_cursor,
        )
        totals_ok = totals_ok and page_resp.headers["X-Total-Count"] == "3"
        seen_titles.extend(r["title"] for r in page)
        page_count += 1
        next_page_cursor = page_resp.headers["X-Next-Cursor"]
        if not next_page_cursor or page_count > 5:
            break
    check(
        f"collab API {sort_mode} sort paginates grouped cards",
        totals_ok
        and sorted(seen_titles)
        == ["Verify Collab Page A", "Verify Collab Page B", "Verify Collab Page C"]
        and len(seen_titles) == 3,
        repr((seen_titles, totals_ok, page_count)),
    )

# Hidden-only view stays flat: one row per hidden copy, no folding metadata.
collab_hid_title = "Verify Collab Hidden"
collab_hid_mb = "31111111-2222-4333-8444-555555555551"
collab_hid_a = mk_release(
    "musicbrainz", collab_hid_title, "Single", "2024-07-01", collab_a,
    mbid=collab_hid_mb,
)
collab_hid_b = mk_release(
    "musicbrainz", collab_hid_title, "Single", "2024-07-01", collab_b,
    mbid=collab_hid_mb,
)
db.set_release_visible(collab_hid_a, False)
rows, resp = call_list_releases(q=collab_hid_title, hidden_only=True)
check(
    "collab hidden view stays flat without folding",
    len(rows) == 1
    and rows[0]["id"] == collab_hid_a
    and "collab_members" not in rows[0]
    and resp.headers["X-Total-Count"] == "1",
    repr(rows),
)
rows, resp = call_list_releases(q=collab_hid_title)
check(
    "collab visible partner no longer folds after its copy is hidden",
    len(rows) == 1
    and rows[0]["id"] == collab_hid_b
    and "collab_members" not in rows[0],
    repr(rows),
)

# =====================================================================
print()
if FAILURES:
    print(f"{len(FAILURES)} check(s) FAILED: {FAILURES}")
    sys.exit(1)
print("All checks passed.")