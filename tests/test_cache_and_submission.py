"""Tests for tracklist cache TTLs and MusicBrainz submission seed building."""
from __future__ import annotations

from datetime import date, timedelta

import cache
import mb_submission


def test_tracks_ttl_by_release_date():
    today = date.today()
    fresh = cache.tracks_ttl("")
    month = cache.tracks_ttl((today - timedelta(days=45)).isoformat())
    assert fresh < month
    for value in (
        "", "not-a-date", "2026-11",
        today.isoformat(),
        (today + timedelta(days=5)).isoformat(),
        (today - timedelta(days=10)).isoformat(),
    ):
        assert cache.tracks_ttl(value) == fresh, value
    assert cache.tracks_ttl((today - timedelta(days=45)).isoformat()) == month


def test_parse_date_parts():
    assert mb_submission.parse_date_parts("2026-12-01") == (2026, 12, 1)
    assert mb_submission.parse_date_parts("2026-12") == (2026, 12, None)
    assert mb_submission.parse_date_parts("2026-02-31") == (2026, 2, None)
    assert mb_submission.parse_date_parts("soon") == (None, None, None)


def test_mb_primary_type():
    assert mb_submission.mb_primary_type("Album") == "album"
    assert mb_submission.mb_primary_type("EP") == "ep"
    assert mb_submission.mb_primary_type("Single") == "single"
    assert mb_submission.mb_primary_type("Broadcast") == "other"
    assert mb_submission.mb_primary_type("Weird") == "other"


def test_build_release_seed_full():
    mb_artist = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    mb_guest = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
    anchor = {
        "id": 1, "source": "itunes", "title": "Test Single",
        "release_type": "Single", "release_date": "2026-12-01",
        "itunes_collection_id": "123456789", "mb_url": "",
        "artist_name": "Test Artist", "artist_mbid": mb_artist,
        "artwork_url": "https://is1-ssl.mzstatic.com/image/test.jpg",
        "credits": ('[{"name": "Guest", "mbid": "not-a-uuid"}, '
                    '{"name": "Valid Guest", "mbid": "' + mb_guest + '"}]'),
    }
    seed, summary, warnings = mb_submission.build_release_seed(
        anchor, [anchor],
        [{"number": 1, "title": "Track One", "length": "1:30"},
         {"number": 2, "title": "Track Two", "length": 90000}],
        redirect_uri="http://127.0.0.1:7070/?mb_submit=tok",
    )
    assert seed["name"] == "Test Single"
    assert seed["type"] == "single"
    assert seed["status"] == "official"
    assert seed["packaging"] == "None"
    assert (seed["events.0.date.year"], seed["events.0.date.month"],
            seed["events.0.date.day"]) == ("2026", "12", "1")
    assert seed["urls.0.url"] == "https://music.apple.com/us/album/testsingle/123456789"
    assert seed["urls.0.link_type"] == "980"
    assert seed["artist_credit.names.0.name"] == "Test Artist"
    assert seed["artist_credit.names.0.mbid"] == mb_artist
    assert seed["artist_credit.names.0.join_phrase"] == " & "
    assert seed["artist_credit.names.1.name"] == "Guest"
    assert "artist_credit.names.1.mbid" not in seed
    assert seed["artist_credit.names.2.mbid"] == mb_guest
    assert seed["mediums.0.track.0.length"] == "90000"
    assert seed["mediums.0.track.1.length"] == "90000"
    assert seed["mediums.0.format"] == "digital media"
    assert not any(k.startswith("release_group") or "recording" in k for k in seed)
    assert "Apple Music" in seed["edit_note"]
    assert "https://music.apple.com/us/album/testsingle/123456789" in seed["edit_note"]
    assert seed["redirect_uri"] == "http://127.0.0.1:7070/?mb_submit=tok"
    assert summary["release_group"] == ""
    assert summary["artists"][0]["name"] == "Test Artist"
    assert summary["track_count"] == 2
    assert summary["link_type"] == 980
    assert summary["type_label"] == "Single"
    assert summary["artwork_url"] == anchor["artwork_url"]
    assert warnings is not None


def test_cover_art_add_url():
    mbid = "11111111-2222-4333-8444-555555555555"
    assert mb_submission.cover_art_add_url(mbid) == (
        f"https://musicbrainz.org/release/{mbid}/add-cover-art"
    )
    url = mb_submission.cover_art_add_url(
        mbid, "https://is1-ssl.mzstatic.com/image/test.jpg",
        "https://music.apple.com/us/album/x/1",
    )
    assert "x_seed.image.0.url=" in url
    assert "x_seed.origin=" in url
