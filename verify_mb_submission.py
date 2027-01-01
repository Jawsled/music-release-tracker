"""Verification script for MusicBrainz release submission (Phase 1).

Run from the repo root:
    & .venv-run\\Scripts\\python.exe verify_mb_submission.py

Exercises mb_submission.py, the preview/opened endpoints and the redirect
return handler in app.py, plus the submission-state helpers in db.py,
against an isolated SQLite database with stubbed MusicBrainz/search/track
fetchers. No live MusicBrainz requests are made. Exits non-zero on failure.
"""
import asyncio
import json
import os
import shutil
import sys
import types
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.getcwd())

# --- Isolate the DB BEFORE importing db/app consumers ---
_tmpdir = os.path.join(os.getcwd(), ".tmp-verify-mb")
shutil.rmtree(_tmpdir, ignore_errors=True)
os.makedirs(_tmpdir, exist_ok=True)
import db  # noqa: E402

db.DB_PATH = os.path.join(_tmpdir, "verify.db")
db._conn = None
db.init_db()

import app  # noqa: E402
import cache  # noqa: E402
import mb_submission  # noqa: E402
import musicbrainz  # noqa: E402
from fastapi import HTTPException  # noqa: E402
import httpx  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILURES.append(name)


# ---------- stubs ----------

MB_ARTIST = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
MB_ARTIST_2 = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
RG_MID = "11111111-2222-4333-8444-555555555555"
REL_MID = "22222222-3333-4444-8555-666666666666"
REL_MID_2 = "33333333-4444-4555-8666-777777777777"

# Mutable stub state for the MusicBrainz search/url lookups.
MB_STUB = {
    "url": [],            # get_releases_by_url result
    "release_groups": [], # search_release_groups result
    "releases": [],       # search_releases result
    "fail": False,        # raise from every search/url stub
    "queries": [],        # recorded queries
}


async def _stub_url(url):
    MB_STUB["queries"].append(("url", url))
    if MB_STUB["fail"]:
        raise RuntimeError("stubbed MB url failure")
    return list(MB_STUB["url"])


async def _stub_rg(query, limit=10):
    MB_STUB["queries"].append(("release-group", query))
    if MB_STUB["fail"]:
        raise RuntimeError("stubbed MB release-group failure")
    return list(MB_STUB["release_groups"])


async def _stub_rel(query, limit=10):
    MB_STUB["queries"].append(("release", query))
    if MB_STUB["fail"]:
        raise RuntimeError("stubbed MB release failure")
    return list(MB_STUB["releases"])


_orig_get_releases_by_url = musicbrainz.get_releases_by_url
musicbrainz.get_releases_by_url = _stub_url
musicbrainz.search_release_groups = _stub_rg
musicbrainz.search_releases = _stub_rel

# Track fetcher used by _mb_submission_tracks (via cache).
TRACK_MODE = ["ok"]  # ok | raise
TRACK_RESULT = [
    {"number": 1, "title": "Track One", "length": 60000},
    {"number": 2, "title": "Track Two", "length": 90000},
]


async def _stub_tracks(row, fallback_id):
    if TRACK_MODE[0] == "raise":
        raise RuntimeError("stubbed track fetch failure")
    return [dict(t) for t in TRACK_RESULT]


app._fetch_source_tracks = _stub_tracks
# Modular app: the submission preview resolves its track fetcher through
# this hook so the stub is picked up without changing the verification logic.
app.mrt_app.releases._fetch_source_tracks = _stub_tracks
app.mrt_app.services._fetch_source_tracks = _stub_tracks


def clear_caches():
    conn = db.get_db()
    conn.execute("DELETE FROM api_cache")
    conn.commit()


def rel_row(rid):
    return dict(db.get_db().execute(
        "SELECT * FROM releases WHERE id = ?", (rid,)).fetchone())


def mk_artist(mbid, name):
    return db.add_artist(mbid=mbid, name=name)


def mk_release(source, title, rtype, rdate, artist_id, **kw):
    mbid = kw.pop("mbid", f"vfy-{source}-{title}-{artist_id}")
    return db.add_release(
        mbid=mbid, artist_id=artist_id, title=title,
        release_type=rtype, release_date=rdate, notified=1,
        source=source, return_id=True, **kw,
    )


def fake_request(base_url="http://127.0.0.1:7070/"):
    return types.SimpleNamespace(base_url=base_url)


async def call_preview(rid, ids=""):
    return await app.preview_musicbrainz_submission(
        fake_request(), rid, ids=ids)


async def call_index(query_params):
    return await app.index(types.SimpleNamespace(query_params=query_params))


# =====================================================================
print("\n=== 1. seed building ===")
# =====================================================================

anchor = {
    "id": 1, "source": "itunes", "title": "Test Single",
    "release_type": "Single", "release_date": "2026-12-01",
    "itunes_collection_id": "123456789", "mb_url": "",
    "artist_name": "Test Artist", "artist_mbid": MB_ARTIST,
    "credits": json.dumps([
        {"name": "Guest", "mbid": "not-a-uuid"},
        {"name": "Valid Guest", "mbid": MB_ARTIST_2},
    ]),
}
seed, summary, warnings = mb_submission.build_release_seed(
    anchor, [anchor],
    [{"number": 1, "title": "Track One", "length": "1:30"},
     {"number": 2, "title": "Track Two", "length": 90000}],
    redirect_uri="http://127.0.0.1:7070/?mb_submit=tok",
)
check("seed name/type/status/packaging",
      seed["name"] == "Test Single" and seed["type"] == "single"
      and seed["status"] == "official" and seed["packaging"] == "None",
      repr(seed))
check("seed date parts split",
      seed.get("events.0.date.year") == "2026"
      and seed.get("events.0.date.month") == "12"
      and seed.get("events.0.date.day") == "1", repr(seed))
check("seed apple url + link_type 980",
      seed.get("urls.0.url") == "https://music.apple.com/us/album/testsingle/123456789"
      and seed.get("urls.0.link_type") == "980", repr(seed))
check("seed artist credits with join phrases",
      seed.get("artist_credit.names.0.name") == "Test Artist"
      and seed.get("artist_credit.names.0.mbid") == MB_ARTIST
      and seed.get("artist_credit.names.0.join_phrase") == " & "
      and seed.get("artist_credit.names.1.name") == "Guest"
      and "artist_credit.names.1.mbid" not in seed
      and seed.get("artist_credit.names.2.name") == "Valid Guest"
      and seed.get("artist_credit.names.2.mbid") == MB_ARTIST_2
      and "artist_credit.names.2.join_phrase" not in seed, repr(seed))
check("seed tracks: MM:SS and ms both become integer ms",
      seed.get("mediums.0.format") == "digital media"
      and seed.get("mediums.0.track.0.length") == "90000"
      and seed.get("mediums.0.track.1.length") == "90000"
      and seed.get("mediums.0.track.0.number") == "1", repr(seed))
check("seed has no release_group / recording fields",
      not any(k.startswith("release_group") or "recording" in k for k in seed),
      repr(list(seed)))
check("seed edit note uses requested wording with source + url",
      seed.get("edit_note") == (
          "Tracklist and Metadata was provided by Music Release Tracker "
          "based on information from Apple Music "
          "(https://music.apple.com/us/album/testsingle/123456789)."),
      seed.get("edit_note"))
check("seed without release group creates a new group via type",
      summary.get("release_group") == "" and "release_group" not in seed)
check("summary carries source artwork",
      mb_submission.build_release_seed(
          {**anchor, "artwork_url": "https://is1-ssl.mzstatic.com/image/test.jpg"},
          [anchor], [])[1].get("artwork_url")
      == "https://is1-ssl.mzstatic.com/image/test.jpg")
check("cover art URL seeds x_seed image + origin",
      mb_submission.cover_art_add_url(
          MB_ARTIST, "https://is1-ssl.mzstatic.com/image/test.jpg",
          "https://music.apple.com/us/album/x/1")
      == "https://musicbrainz.org/release/" + MB_ARTIST
      + "/add-cover-art?x_seed.image.0.url=https%3A%2F%2Fis1-ssl.mzstatic.com%2Fimage%2Ftest.jpg"
      + "&x_seed.image.0.types=%5B1%5D"
      + "&x_seed.origin=https%3A%2F%2Fmusic.apple.com%2Fus%2Falbum%2Fx%2F1")
check("cover art URL without artwork is the plain form",
      mb_submission.cover_art_add_url(MB_ARTIST)
      == f"https://musicbrainz.org/release/{MB_ARTIST}/add-cover-art")
check("seed redirect_uri carried through",
      seed.get("redirect_uri") == "http://127.0.0.1:7070/?mb_submit=tok")
check("summary carries artists/tracks/link type",
      summary["artists"][0]["name"] == "Test Artist"
      and summary["track_count"] == 2 and summary["link_type"] == 980
      and summary["type_label"] == "Single", repr(summary))

# Partial / invalid dates and type mapping.
check("partial date keeps year+month only",
      mb_submission.parse_date_parts("2026-12") == (2026, 12, None))
check("invalid day dropped, month kept",
      mb_submission.parse_date_parts("2026-02-31") == (2026, 2, None))
check("garbage date -> all None",
      mb_submission.parse_date_parts("soon") == (None, None, None))
check("type mapping Album/EP/Broadcast/unknown",
      mb_submission.mb_primary_type("Album") == "album"
      and mb_submission.mb_primary_type("EP") == "ep"
      and mb_submission.mb_primary_type("Broadcast") == "other"
      and mb_submission.mb_primary_type("Weird") == "other")

# Release-group reuse: a valid existing MBID seeds release_group and omits
# type; an invalid one falls back to creating a new group from the type.
rg_seed, rg_summary, _ = mb_submission.build_release_seed(
    anchor, [anchor], [], release_group_mbid=MB_ARTIST,
)
check("valid release group seeds release_group, no type",
      rg_seed.get("release_group") == MB_ARTIST and "type" not in rg_seed
      and rg_summary.get("release_group") == MB_ARTIST, repr(rg_seed))
bad_seed, _, _ = mb_submission.build_release_seed(
    anchor, [anchor], [], release_group_mbid="not-a-uuid",
)
check("invalid release group falls back to type",
      bad_seed.get("type") == "single" and "release_group" not in bad_seed,
      repr(bad_seed))
check("pick_release_group prefers release_group matches",
      mb_submission.pick_release_group_mbid([
          {"kind": "release", "mbid": MB_ARTIST_2, "release_group_mbid": MB_ARTIST_2},
          {"kind": "release_group", "mbid": MB_ARTIST, "release_group_mbid": MB_ARTIST},
      ]) == MB_ARTIST)
check("pick_release_group falls back to release match's group",
      mb_submission.pick_release_group_mbid([
          {"kind": "release", "mbid": MB_ARTIST_2, "release_group_mbid": MB_ARTIST},
      ]) == MB_ARTIST)
check("pick_release_group empty when no valid candidate",
      mb_submission.pick_release_group_mbid([
          {"kind": "release_group", "mbid": "junk", "release_group_mbid": ""},
      ]) == "")

# =====================================================================
print("\n=== 2. direct source URLs ===")
# =====================================================================
check("soundcloud search fallback is not direct",
      mb_submission.direct_source_url(
          {"source": "soundcloud", "mb_url": "https://soundcloud.com/search?q=x"}) == "")
check("soundcloud direct permalink is direct",
      mb_submission.direct_source_url(
          {"source": "soundcloud", "mb_url": "https://soundcloud.com/artist/track"}) ==
      "https://soundcloud.com/artist/track")
check("bandcamp profile/search is not direct",
      mb_submission.direct_source_url(
          {"source": "bandcamp", "mb_url": "https://artist.bandcamp.com/"}) == ""
      and mb_submission.direct_source_url(
          {"source": "bandcamp", "mb_url": "https://bandcamp.com/search?q=x"}) == "")
check("bandcamp album page is direct",
      mb_submission.direct_source_url(
          {"source": "bandcamp", "mb_url": "https://artist.bandcamp.com/album/foo"}) ==
      "https://artist.bandcamp.com/album/foo")
check("deezer album id constructs direct url",
      mb_submission.direct_source_url(
          {"source": "deezer", "deezer_album_id": 4242, "mb_url": ""}) ==
      "https://www.deezer.com/album/4242")
check("deezer search url is not direct",
      mb_submission.direct_source_url(
          {"source": "deezer", "mb_url": "https://www.deezer.com/search/album/foo"}) == "")
check("itunes collection id constructs direct url",
      mb_submission.direct_source_url(
          {"source": "itunes", "itunes_collection_id": "99",
           "title": "Test", "mb_url": ""}) ==
      "https://music.apple.com/us/album/test/99")

# =====================================================================
print("\n=== 3. duplicate queries + merging ===")
# =====================================================================
q = mb_submission.build_release_group_query('A "quoted" \\ Title', MB_ARTIST, "Name")
check("release-group query escapes + uses arid",
      q.startswith('releasegroup:"A \\"quoted\\" \\\\ Title"')
      and f"arid:{MB_ARTIST}" in q, q)
q2 = mb_submission.build_release_query("Plain", "not-a-uuid", "Fallback Name")
check("release query falls back to artist name filter",
      q2 == 'release:"Plain" AND artist:"Fallback Name"', q2)

merged = mb_submission.merge_duplicate_matches(
    [{"mbid": RG_MID, "title": "Test Single", "artist": "Test Artist",
      "date": "2026-12-01", "type": "Single", "hidden": False}],
    [{"mbid": REL_MID, "title": "Test Single", "artist": "Test Artist",
      "date": "2026-12-01", "status": "Official", "type": "Single",
      "release_group_mbid": RG_MID}],
    [{"mbid": RG_MID, "title": "Test Single", "artist": "Test Artist",
      "date": "2026-12-01", "type": "Single"}],
    [{"mbid": REL_MID_2, "title": "Test Single", "artist": "Test Artist",
      "date": "2026-12-01", "status": "Official", "type": "Single",
      "release_group_mbid": RG_MID}],
)
by_key = {(m["kind"], m["mbid"]): m for m in merged}
check("merge keeps release and release-group MBIDs separate",
      ("release_group", RG_MID) in by_key and ("release", REL_MID) in by_key
      and ("release", REL_MID_2) in by_key, repr(merged))
check("merge flags exact-source and in-app",
      by_key[("release", REL_MID)]["exact_source_url"] is True
      and by_key[("release_group", RG_MID)]["in_app"] is True)
check("merge folds duplicate entries for same kind+MBID",
      len(merged) == 3, repr(merged))
check("release match keeps release_group_mbid link target",
      by_key[("release", REL_MID)]["release_group_mbid"] == RG_MID
      and by_key[("release", REL_MID)]["url"] ==
      f"https://musicbrainz.org/release/{REL_MID}")

# =====================================================================
print("\n=== 4. find_duplicates (stubbed MusicBrainz) ===")
# =====================================================================
artist_a = mk_artist(MB_ARTIST, "Test Artist")
artist_b = mk_artist(MB_ARTIST_2, "Second Artist")
# A MusicBrainz-sourced row with the same title: a local duplicate.
mb_row_id = mk_release(
    "musicbrainz", "Dup Album", "Album", "2026-01-01", artist_a["id"],
    mbid=RG_MID)
dup_anchor = db.get_release_with_artist(
    mk_release("itunes", "Dup Album", "Album", "2026-01-01", artist_a["id"],
               itunes_collection_id="777", track_titles=["One", "Two"]))

MB_STUB.update(url=[], release_groups=[], releases=[], fail=False)
MB_STUB["queries"].clear()
clear_caches()
result = asyncio.run(mb_submission.find_duplicates(dup_anchor, [dup_anchor]))
check("local MB row is a duplicate",
      any(m["mbid"] == RG_MID and m["in_app"] for m in result["matches"])
      and result["checked"] is True, repr(result))
check("queries use arid filter",
      any(kind == "release-group" and f"arid:{MB_ARTIST}" in query
          for kind, query in MB_STUB["queries"])
      and any(kind == "release" and f"arid:{MB_ARTIST}" in query
              for kind, query in MB_STUB["queries"]), repr(MB_STUB["queries"]))

# Remote matches, filtered by normalized title.
MB_STUB.update(
    url=[{"mbid": REL_MID, "title": "Dup Album", "artist": "Test Artist",
          "date": "2026-01-01", "status": "Official", "type": "Album",
          "release_group_mbid": RG_MID}],
    release_groups=[{"mbid": RG_MID, "title": "Dup Album",
                     "artist": "Test Artist", "date": "2026-01-01",
                     "type": "Album"},
                    {"mbid": REL_MID_2, "title": "Unrelated", "artist": "X",
                     "date": "", "type": ""}],
    releases=[],
    fail=False,
)
clear_caches()
result = asyncio.run(mb_submission.find_duplicates(dup_anchor, [dup_anchor]))
check("remote exact-url match flagged",
      any(m["mbid"] == REL_MID and m["exact_source_url"] and m["kind"] == "release"
          for m in result["matches"]), repr(result))
check("non-matching titles filtered out",
      all(m["mbid"] != REL_MID_2 for m in result["matches"]), repr(result))

# Remote failure: checked=False, warnings present, local matches retained.
MB_STUB["fail"] = True
clear_caches()
result = asyncio.run(mb_submission.find_duplicates(dup_anchor, [dup_anchor]))
check("remote failure -> checked False + warning",
      result["checked"] is False and bool(result["warnings"]), repr(result))
check("remote failure keeps local matches",
      any(m["mbid"] == RG_MID and m["in_app"] for m in result["matches"]),
      repr(result))
MB_STUB["fail"] = False

# =====================================================================
print("\n=== 5. submission state helpers ===")
# =====================================================================
state = mb_submission.submission_state([
    {"mb_submission_opened_at": "", "mb_submission_submitted_at": "",
     "mb_submission_release_mbid": ""},
    {"mb_submission_opened_at": "2026-01-01T00:00:00+00:00",
     "mb_submission_submitted_at": "", "mb_submission_release_mbid": ""},
])
check("state: opened from any group member",
      state["opened"] is True and state["submitted"] is False
      and state["opened_at"] == "2026-01-01T00:00:00+00:00", repr(state))
state = mb_submission.submission_state([
    {"mb_submission_opened_at": "2026-01-01T00:00:00+00:00",
     "mb_submission_submitted_at": "2026-01-02T00:00:00+00:00",
     "mb_submission_release_mbid": REL_MID},
])
check("state: submitted carries release url",
      state["submitted"] is True
      and state["release_url"] == f"https://musicbrainz.org/release/{REL_MID}",
      repr(state))

opened_id = mk_release("deezer", "State Album", "Album", "2026-03-01",
                       artist_a["id"], deezer_album_id=4242)
first_opened = db.mark_mb_submission_opened([opened_id])
db.mark_mb_submission_opened([opened_id])
check("mark opened keeps first timestamp",
      rel_row(opened_id)["mb_submission_opened_at"] == first_opened)
db.mark_mb_submission_submitted([opened_id], REL_MID)
row = rel_row(opened_id)
check("mark submitted sets submitted_at + mbid",
      row["mb_submission_submitted_at"] and row["mb_submission_release_mbid"] == REL_MID,
      repr(row))
check("get_releases_by_submission_mbid finds row",
      [r["id"] for r in db.get_releases_by_submission_mbid(REL_MID)] == [opened_id])

token = db.create_mb_submission_pending([opened_id])
check("pending token round-trips once",
      db.pop_mb_submission_pending(token) == [opened_id]
      and db.pop_mb_submission_pending(token) == [])
# Expired token is rejected.
conn = db.get_db()
conn.execute(
    "INSERT INTO meta (key, value) VALUES (?, ?) "
    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
    ("mb_submit:expired-test",
     json.dumps({"ids": [opened_id],
                 "created_at": (datetime.now(timezone.utc)
                                - timedelta(days=2)).isoformat()})),
)
conn.commit()
check("expired pending token returns []",
      db.pop_mb_submission_pending("expired-test") == [])

# =====================================================================
print("\n=== 6. preview / opened endpoints ===")
# =====================================================================
TRACK_MODE[0] = "ok"
MB_STUB.update(url=[], release_groups=[], releases=[], fail=False)
clear_caches()
# Two artists, two iTunes copies of one release (grouped card).
r1 = mk_release("itunes", "Group Single", "Single", "2026-05-01",
                artist_a["id"], itunes_collection_id="101",
                credits=json.dumps([{"name": "Guest", "mbid": MB_ARTIST_2}]))
r2 = mk_release("itunes", "Group Single", "Single", "2026-05-01",
                artist_b["id"], itunes_collection_id="101",
                credits=json.dumps([{"name": "Guest", "mbid": MB_ARTIST_2}]))

preview = asyncio.run(call_preview(r1, ids=f"{r1},{r2}"))
check("preview can_submit + token + redirect_uri",
      preview["can_submit"] is True and bool(preview.get("token"))
      and preview["seed"].get("redirect_uri", "").startswith(
          "http://127.0.0.1:7070/?mb_submit="), repr(preview.get("seed")))
check("preview ids/group cover both rows",
      preview["ids"] == [r1, r2] and len(preview["group"]) == 2,
      repr(preview.get("ids")))
check("preview artist credit includes both artists",
      [a["name"] for a in preview["summary"]["artists"]] ==
      ["Test Artist", "Second Artist"], repr(preview["summary"].get("artists")))
check("preview seed has tracks + no duplicates -> no ack",
      preview["summary"]["track_count"] == 2
      and preview["duplicates"]["checked"] is True
      and preview["requires_ack"] is False, repr(preview))
check("preview action_url is MB release/add",
      preview["action_url"] == "https://musicbrainz.org/release/add")

opened = asyncio.run(app.mark_musicbrainz_submission_opened(
    r1, app.MbSubmissionOpenedRequest(ids=[r1, r2])))
check("opened marks all group rows",
      opened["ids"] == [r1, r2]
      and rel_row(r1)["mb_submission_opened_at"]
      and rel_row(r2)["mb_submission_opened_at"], repr(opened))

# Track fetch failure falls back to stored titles without failing preview.
TRACK_MODE[0] = "raise"
fallback_id = mk_release("itunes", "Fallback Album", "Album", "2026-06-01",
                        artist_a["id"], itunes_collection_id="202",
                        track_titles=["Alpha", "Beta"])
clear_caches()
preview = asyncio.run(call_preview(fallback_id))
check("preview survives track fetch failure",
      preview["can_submit"] is True
      and [t["title"] for t in preview["summary"]["tracks"]] == ["Alpha", "Beta"]
      and any("live tracklist" in w for w in preview["warnings"]),
      repr(preview.get("summary", {}).get("tracks")) + repr(preview.get("warnings")))
TRACK_MODE[0] = "ok"

# A MusicBrainz-sourced member blocks preview and opened.
mb_member = mk_release("musicbrainz", "Group Single", "Single", "2026-05-01",
                       artist_a["id"], mbid=RG_MID)
try:
    asyncio.run(call_preview(r1, ids=f"{r1},{mb_member}"))
    check("preview 409 when a group member is MusicBrainz", False)
except HTTPException as e:
    check("preview 409 when a group member is MusicBrainz",
          e.status_code == 409, str(e))
try:
    asyncio.run(app.mark_musicbrainz_submission_opened(
        r1, app.MbSubmissionOpenedRequest(ids=[r1, mb_member])))
    check("opened 409 when a group member is MusicBrainz", False)
except HTTPException as e:
    check("opened 409 when a group member is MusicBrainz",
          e.status_code == 409, str(e))

# Submitted state: preview reports submitted and does not mint a token.
db.mark_mb_submission_submitted([r1, r2], REL_MID_2)
clear_caches()
preview = asyncio.run(call_preview(r1, ids=f"{r1},{r2}"))
check("preview after submission: no token, can_submit False",
      preview["state"]["submitted"] is True
      and preview["state"]["release_mbid"] == REL_MID_2
      and preview["can_submit"] is False and not preview.get("token"),
      repr(preview.get("state")))

# Cover-art presence: invalid MBIDs report no art without a network call,
# and unknown releases 404.
check("cover-art-added: invalid mbid -> no art",
      asyncio.run(app.cover_art_added(r1, "not-a-uuid")) == {"has_cover_art": False})
try:
    asyncio.run(app.cover_art_added(999999, REL_MID_2))
    check("cover-art-added: unknown release 404", False)
except HTTPException as e:
    check("cover-art-added: unknown release 404", e.status_code == 404, str(e))

# Local candidacy: an MB duplicate (same artist/title/type) blocks even
# when the MB row is not part of the preview's group ids.
dup_it = mk_release("itunes", "Local Dup Album", "Album", "2026-08-01",
                    artist_a["id"], itunes_collection_id=777)
dup_mb = mk_release("musicbrainz", "Local Dup Album", "Album", "2026-08-01",
                    artist_a["id"], mbid=MB_ARTIST)
check("local dup: annotate flags itunes row",
      db.annotate_musicbrainz_duplicates(
          [db.get_release_with_artist(dup_it)])[0]
          .get("has_musicbrainz_duplicate") is True)
check("local dup: has_local_musicbrainz_duplicate",
      db.has_local_musicbrainz_duplicate([db.get_release_with_artist(dup_it)]))
try:
    asyncio.run(call_preview(dup_it))
    check("local dup: preview 409 without MB row in ids", False)
except HTTPException as e:
    check("local dup: preview 409 without MB row in ids",
          e.status_code == 409 and "local" in e.detail.lower(), str(e))

# Role reversal: the MB copy is the hidden duplicate of the visible row.
rev_it = mk_release("itunes", "Role Reversal Song", "Single", "2026-08-02",
                    artist_a["id"], itunes_collection_id=778)
rev_mb = mk_release("musicbrainz", "Role Reversal Song", "Single",
                    "2026-08-02", artist_a["id"], mbid=MB_ARTIST_2)
db.hide_release_as_duplicate(rev_mb, db.HIDE_REASON_DEDUP_TITLE, rev_it)
check("role reversal: hidden MB duplicate blocks",
      db.has_local_musicbrainz_duplicate([db.get_release_with_artist(rev_it)]))

# Forward link: the visible row is hidden as a duplicate of the MB copy.
fwd_it = mk_release("itunes", "Forward Dup Song", "Single", "2026-08-03",
                    artist_a["id"], itunes_collection_id=779)
fwd_mb = mk_release("musicbrainz", "Forward Dup Song", "Single",
                    "2026-08-03", artist_a["id"], mbid=MB_ARTIST_2)
db.hide_release_as_duplicate(fwd_it, db.HIDE_REASON_DEDUP_TITLE, fwd_mb)
check("forward link: row duplicate_of MB blocks",
      db.has_local_musicbrainz_duplicate([db.get_release_with_artist(fwd_it)]))

# No MB duplicate: a unique release stays a candidate.
solo = mk_release("itunes", "Solo Unique Release", "Single", "2026-08-04",
                  artist_a["id"], itunes_collection_id=780)
check("no MB duplicate: candidate stays open",
      not db.has_local_musicbrainz_duplicate([db.get_release_with_artist(solo)]))

# Chain: visible row -> hidden copy -> hidden MB copy (duplicate of a
# duplicate of MB), and the reverse: hidden MB copy -> hidden copy ->
# visible row.
chain_it = mk_release("itunes", "Chain Song", "Single", "2026-08-05",
                      artist_a["id"], itunes_collection_id=781)
chain_mid = mk_release("soundcloud", "Chain Song", "Single", "2026-08-05",
                       artist_a["id"], mbid="chain-mid")
chain_mb = mk_release("musicbrainz", "Chain Song", "Single", "2026-08-05",
                      artist_a["id"], mbid=MB_ARTIST_2)
db.hide_release_as_duplicate(chain_mid, db.HIDE_REASON_DEDUP_TITLE, chain_it)
db.hide_release_as_duplicate(chain_mb, db.HIDE_REASON_DEDUP_TITLE, chain_mid)
check("chain: duplicate of duplicate of MB blocks",
      db.has_local_musicbrainz_duplicate([db.get_release_with_artist(chain_it)]))
revchain_it = mk_release("itunes", "Reverse Chain Song", "Single", "2026-08-06",
                         artist_a["id"], itunes_collection_id=782)
revchain_mid = mk_release("deezer", "Reverse Chain Song", "Single", "2026-08-06",
                          artist_a["id"], mbid="revchain-mid")
revchain_mb = mk_release("musicbrainz", "Reverse Chain Song", "Single",
                         "2026-08-06", artist_a["id"], mbid=MB_ARTIST_2)
db.hide_release_as_duplicate(revchain_mid, db.HIDE_REASON_DEDUP_TITLE, revchain_it)
db.hide_release_as_duplicate(revchain_mb, db.HIDE_REASON_DEDUP_TITLE, revchain_mid)
check("chain: hidden MB copy chained to visible row blocks",
      db.has_local_musicbrainz_duplicate(
          [db.get_release_with_artist(revchain_it)]))

# Equivalence without duplicate_of links: MB = iTunes = SoundCloud purely
# by same artist/title/type, so the SoundCloud copy is blocked too.
equiv_mb = mk_release("musicbrainz", "Equivalence Song", "Single", "2026-08-07",
                      artist_a["id"], mbid="equiv-mb")
equiv_it = mk_release("itunes", "Equivalence Song", "Single", "2026-08-07",
                      artist_a["id"], itunes_collection_id=783)
equiv_sc = mk_release("soundcloud", "Equivalence Song", "Single", "2026-08-07",
                      artist_a["id"], mbid="equiv-sc")
check("equivalence: SoundCloud copy blocked via iTunes title match",
      db.has_local_musicbrainz_duplicate([db.get_release_with_artist(equiv_sc)]))
check("equivalence: iTunes copy blocked via title match",
      db.has_local_musicbrainz_duplicate([db.get_release_with_artist(equiv_it)]))

# =====================================================================
print("\n=== 7. redirect return handler ===")
# =====================================================================
return_id = mk_release("deezer", "Return Album", "Album", "2026-07-01",
                       artist_a["id"], deezer_album_id=3131)
MB_STUB.update(url=[], release_groups=[], releases=[], fail=False)
clear_caches()
preview = asyncio.run(call_preview(return_id))
token = preview["token"]
resp = asyncio.run(call_index(
    {"mb_submit": token, "release_mbid": REL_MID_2}))
check("return marks submitted",
      resp.context["mb_submit_return"]["status"] == "submitted"
      and rel_row(return_id)["mb_submission_release_mbid"] == REL_MID_2,
      repr(resp.context.get("mb_submit_return")))
resp = asyncio.run(call_index(
    {"mb_submit": token, "release_mbid": REL_MID_2}))
check("replayed token does not re-mark",
      resp.context["mb_submit_return"]["status"] == "error")

preview2 = asyncio.run(call_preview(
    mk_release("deezer", "Return Two", "Album", "2026-07-02",
               artist_a["id"], deezer_album_id=3132)))
resp = asyncio.run(call_index({"mb_submit": preview2["token"]}))
check("return without release_mbid pops token, marks nothing",
      resp.context["mb_submit_return"]["status"] == "cancelled"
      and db.pop_mb_submission_pending(preview2["token"]) == [])

preview3 = asyncio.run(call_preview(
    mk_release("deezer", "Return Three", "Album", "2026-07-03",
               artist_a["id"], deezer_album_id=3133)))
resp = asyncio.run(call_index(
    {"mb_submit": preview3["token"], "release_mbid": "not-a-uuid"}))
check("invalid release_mbid rejected and token popped",
      resp.context["mb_submit_return"]["status"] == "error"
      and db.pop_mb_submission_pending(preview3["token"]) == [])

resp = asyncio.run(call_index({"release_mbid": REL_MID}))
check("release_mbid without token is an error",
      resp.context["mb_submit_return"]["status"] == "error")

# =====================================================================
print("\n=== 8. get_releases_by_url 404 handling ===")
# =====================================================================
class _FakeResp:
    def __init__(self, status_code):
        self.status_code = status_code


async def _fake_rate_limited_404(url, params=None, **kwargs):
    raise httpx.HTTPStatusError(
        "404 Not Found", request=httpx.Request("GET", url),
        response=_FakeResp(404))


async def _fake_rate_limited_503(url, params=None, **kwargs):
    raise httpx.HTTPStatusError(
        "503 Service Unavailable", request=httpx.Request("GET", url),
        response=_FakeResp(503))


musicbrainz.get_releases_by_url = _orig_get_releases_by_url
orig_rate_limited = musicbrainz._rate_limited_get
musicbrainz._rate_limited_get = _fake_rate_limited_404
check("url lookup 404 -> no matches",
      asyncio.run(musicbrainz.get_releases_by_url("https://example.com/x")) == [])
musicbrainz._rate_limited_get = _fake_rate_limited_503
try:
    asyncio.run(musicbrainz.get_releases_by_url("https://example.com/x"))
    check("url lookup 503 propagates", False)
except httpx.HTTPStatusError as e:
    check("url lookup 503 propagates", e.response.status_code == 503)
musicbrainz._rate_limited_get = orig_rate_limited

print()
if FAILURES:
    print(f"FAILED: {len(FAILURES)} check(s): {', '.join(FAILURES)}")
    sys.exit(1)
print("All checks passed.")
