"""Music Release Tracker — entry point and compatibility exports.

Application implementation lives in ``mrt_app/``:
  core.py       — FastAPI app, lifespan, port discovery, templates
  services.py   — scans, dedup, backfills, shared helpers
  artists.py    — artist/search/submission endpoints
  releases.py   — feed, calendar, artwork, check endpoints
  settings.py   — settings, webhook, dedup endpoints
  assistant.py  — AI assistant chat endpoints

Public names are re-exported here so ``import app`` (used by the verification
scripts and tests) keeps working unchanged.
"""
from __future__ import annotations

import inspect
import sys
import types

import uvicorn

from mrt_app import core as _core, services as _services
from mrt_app import artists, releases, settings, assistant  # noqa: F401
import mrt_app

_core._svc = _services
_fetch_source_tracks = _services._fetch_source_tracks_compat

# Python's module-object __setattr__ does not consult a module-level
# __setattr__ function; install a ModuleType subclass so scripts that patch
# ``app._fetch_source_tracks`` etc. also update the router proxies.
class _CompatModule(types.ModuleType):
    def __setattr__(self, name, value):
        _apply_patch(name, value)

sys.modules[__name__].__class__ = _CompatModule

def _apply_patch(name, value):
    _proxies = []
    _seen = set()
    if name == "_fetch_source_tracks":
        value = _services._fetch_source_tracks_compat
    for _mod in (_artists, _releases, _settings, _assistant, _services, _core):
        _rp = vars(_mod).get(name)
        if _rp is not None and hasattr(_rp, "_mrt_set") and id(_rp) not in _seen:
            _seen.add(id(_rp))
            _proxies.append(_rp)
    _current = globals().get(name)
    if _current is not None and hasattr(_current, "_mrt_set") and id(_current) not in _seen:
        _seen.add(id(_current))
        _proxies.append(_current)
    if _proxies:
        for _rp in _proxies:
            _rp._mrt_set(value)
        globals()[name] = next(
            (vars(m).get(name) for m in (_artists, _releases, _settings, _assistant)
             if hasattr(vars(m).get(name), "_mrt_set")),
            _proxies[0],
        )
        return
    for _mod in (_artists, _releases, _settings, _assistant, _services, _core):
        if hasattr(_mod, name):
            setattr(_mod, name, value)
            globals()[name] = value
            return
    globals()[name] = value

from mrt_app.core import *  # noqa: F401,F403
from mrt_app.services import *  # noqa: F401,F403
from mrt_app.artists import *  # noqa: F401,F403
from mrt_app.releases import *  # noqa: F401,F403
from mrt_app.settings import *  # noqa: F401,F403
from mrt_app.assistant import *  # noqa: F401,F403
from mrt_app.core import (
    HOST, PORT, _find_free_port, _notify_release_day, _preferred_port,
    _release_day_webhook_running,
)
from mrt_app.services import (
    _ai_dedup_state, _release_check_state, _release_check_task, _scan_activity,
)
from mrt_app import artists as _artists, releases as _releases, settings as _settings, assistant as _assistant
for _mod in (_artists, _releases, _settings, _assistant):
    for _name in dir(_mod):
        if (_name.startswith("_") and not _name.startswith("__")) or _name[0].isupper():
            if _name not in globals():
                globals()[_name] = getattr(_mod, _name)

# Verification scripts monkeypatch these module attributes; keep live binding
# to the owning module so patches affect the real implementation.
def __getattr__(name):
    for _mod in (_core, _services, _artists, _releases, _settings, _assistant):
        if hasattr(_mod, name):
            return getattr(_mod, name)
    if name == "mrt_app":
        return mrt_app
    raise AttributeError(f"module 'app' has no attribute {name!r}")

# Backwards compatibility for verification scripts that patch helper names on
# ``app`` after the routers have imported them by value: resolve helper calls
# through this module's globals so those patches take effect.
for _mod in (_artists, _releases, _settings, _assistant):
    for _name, _val in list(vars(_mod).items()):
        _original = vars(_services).get(_name, _val)
        if (inspect.iscoroutinefunction(_original)
                and getattr(_original, "__name__", "") == _name
                and _name in globals()):
            def _make_proxy(_orig):
                _holder = [_orig]
                def _proxy(*args, **kwargs):
                    result = _holder[0](*args, **kwargs)
                    if inspect.iscoroutine(result):
                        async def _await():
                            return await result
                        return _await()
                    return result
                _proxy.__name__ = _orig.__name__
                _proxy._mrt_set = lambda fn: _holder.__setitem__(0, fn)
                _proxy._mrt_get = lambda: _holder[0]
                return _proxy
            _proxy = _make_proxy(_original)
            setattr(_mod, _name, _proxy)
            globals()[_name] = _proxy
__all__ = [
    "ARTIST_BACKUP_INTERVAL_SECONDS",
    "ArtistAddRequest",
    "ArtistSearchRequest",
    "CATALOG_PROBE_REUSE",
    "DEDUP_POLICY_VERSION",
    "DEFAULT_DEDUP_DATE_WINDOW",
    "DEFAULT_PORT",
    "HOST",
    "MAX_DEDUP_DATE_WINDOW",
    "MAX_PORT",
    "MB_CATALOG_CACHE_VERSION",
    "MB_LINKS_CACHE_PREFIX",
    "MIN_PORT",
    "MbSubmissionOpenedRequest",
    "PORT",
    "SCAN_CONCURRENCY",
    "_ASSISTANT_ASK_PROPOSE_RE",
    "_ASSISTANT_CARD_CLAIM_NEGATION_RE",
    "_ASSISTANT_CARD_CLAIM_RE",
    "_ASSISTANT_CONTROL_RE",
    "_ASSISTANT_MAX_CONTEXT_CHARS",
    "_ASSISTANT_MAX_HISTORY",
    "_ASSISTANT_MAX_HISTORY_CHARS",
    "_ASSISTANT_MAX_MESSAGE_CHARS",
    "_ASSISTANT_MAX_ROUNDS",
    "_ASSISTANT_NON_CACHEABLE_TOOLS",
    "_ASSISTANT_REASONING_CHARS",
    "_ASSISTANT_TRACE_RESULT_CHARS",
    "_ASSISTANT_WS_RE",
    "_CURSOR_SEP",
    "_SelectiveGZipMiddleware",
    "_TRACKLIST_CONCURRENCY",
    "_add_log",
    "_ai_dedup_snapshot",
    "_ai_dedup_state",
    "_ai_dedup_tool_payload",
    "_artist_link_confirmation_flags",
    "_artist_missing_source_links",
    "_artist_sources",
    "_assistant_ai_dedup_status",
    "_assistant_asks_to_propose",
    "_assistant_chat_events",
    "_assistant_claims_cards",
    "_assistant_llm_sem",
    "_assistant_note_backfill_status",
    "_assistant_release_check_status",
    "_assistant_run_ai_dedup",
    "_assistant_run_note_backfill",
    "_assistant_run_regular_dedup",
    "_assistant_run_release_check",
    "_assistant_search_artist_sources",
    "_assistant_system_prompt",
    "_assistant_tool_summary",
    "_assistant_trace_arguments",
    "_backfill_artist_source_links",
    "_backfill_sc_tracklists",
    "_backfill_sc_urls",
    "_backfill_tracklists",
    "_begin_release_check_state",
    "_calendar_reminders",
    "_calendar_upcoming_releases",
    "_check_one_artist",
    "_clean_assistant_context",
    "_clean_assistant_history",
    "_confirm_dedup_hide",
    "_decode_cursor",
    "_dedup_date_window",
    "_dedup_priority_stale",
    "_dedupe_releases",
    "_deezer_release_fields",
    "_dismiss_dedup_pair",
    "_duplicate_superset_tracks",
    "_enabled_sources",
    "_encode_cursor",
    "_enrich_mb_row",
    "_enrich_search_result",
    "_error_message",
    "_exclude_source",
    "_fetch_artist_mb_links",
    "_fetch_artist_new_titles",
    "_fetch_source_tracks",
    "_fetch_tracklists_parallel",
    "_fill_tracks_from_stored_titles",
    "_find_free_port",
    "_get_artist_catalog",
    "_iter_check_events",
    "_mark_bc_tracked",
    "_mark_dz_tracked",
    "_mark_mb_tracked",
    "_mark_sc_tracked",
    "_mb_row_from_artist",
    "_mb_submission_group_rows",
    "_mb_submission_tracks",
    "_merge_search_results",
    "_missing_note_payload",
    "_normalize_group_cursor",
    "_normalize_name",
    "_normalize_source_filter",
    "_note_backfill_snapshot",
    "_note_backfill_state",
    "_note_source_for_add",
    "_notify_release_day",
    "_periodic_artist_backup",
    "_periodic_release_day_webhook",
    "_port_candidates",
    "_preferred_port",
    "_prepare_artist_search",
    "_reapply_dedup_ai_direction",
    "_record_release_check_event",
    "_refresh_artist_source_links",
    "_release_check_seq",
    "_release_check_snapshot",
    "_release_check_state",
    "_release_check_task",
    "_release_check_tool_payload",
    "_release_day_webhook_running",
    "_release_filter_args",
    "_release_row_after_cursor",
    "_resolve_bandcamp_band_id",
    "_resolve_external_artist",
    "_resolve_link_artist",
    "_resolve_spotify_artist",
    "_restore_dedup_hidden",
    "_run_ai_dedup",
    "_run_assistant_chat",
    "_run_note_backfill",
    "_run_release_check_background",
    "_run_source_backfill",
    "_scan_activity",
    "_schedule_note_fill",
    "_schedule_source_backfill",
    "_source_backfill_snapshot",
    "_source_backfill_state",
    "_sse",
    "_start_ai_dedup",
    "_start_background_release_check",
    "_start_note_backfill",
    "_start_source_backfill",
    "_startup_refresh",
    "_startup_refresh_impl",
    "_store_deezer_releases",
    "_stored_port",
    "_stored_track_titles",
    "_titles_match",
    "_track_length",
    "_tracklist_is_complete",
    "_tracks_from_stored_titles",
    "_undo_dedup_hide",
    "_upstream_error_status",
    "_valid_http_url",
    "_valid_port",
    "_wait_ai_dedup",
    "_wait_for_scan_idle",
    "_wait_note_backfill",
    "_wait_release_check",
    "app",
    "artists",
    "assistant",
    "iTunesArtistSearchRequest",
    "lifespan",
    "logger",
    "releases",
    "settings",
    "templates",
]

if __name__ == "__main__":
    _core.run()
