# Music Release Tracker

Local-first web app that tracks new releases from MusicBrainz, iTunes, Bandcamp, SoundCloud and Deezer: no account needed.

![Theme](https://img.shields.io/badge/theme-dark-1a1a2e) ![Python](https://img.shields.io/badge/python-3.13%2B-bb86fc) ![License: MIT](https://img.shields.io/badge/license-MIT-03dac6)

## Features

- **Search and add artists:** Search by name, or paste an MBID or a MusicBrainz, Apple Music, Spotify, Deezer, Bandcamp or SoundCloud URL. Tidal, Qobuz, Amazon Music and YouTube links also resolve through MusicBrainz URL relationships. Preview before you add.
- **Release feed:** Timeline of albums, EPs, singles and other releases. Search, filter by artist, type, date, unseen or hidden, and sort by date, recently added or artist. Collaborations that appear under multiple tracked artists are folded into one visual card without changing stored rows.
- **Tracklists and streaming links:** Tracklists (with durations and featured credits) for albums, EPs and Singles with 2+ tracks (e.g. multi-song iTunes and Deezer Singles), plus streaming links from the MusicBrainz release page. Deezer album/single metadata and tracklists are included when Deezer is enabled. Singles appearing on an album/EP tracklist get a `SINGLE` badge.
- **Dedup:** Every enabled source is fetched, then duplicates are hidden instead of skipped. Your source priority decides which copy survives (default MusicBrainz > iTunes > Bandcamp > SoundCloud > Deezer); album/EP are treated as one family. Enable and reorder sources in Settings > General > Sources; changing priority re-checks old automatic duplicates. See [Hidden releases](#hidden-releases).
- **Submit to MusicBrainz:** Releases found on iTunes, Bandcamp, SoundCloud or Deezer can be submitted to MusicBrainz from their feed card. The app checks MusicBrainz first (exact source-URL matches, release-group and release searches, plus MusicBrainz copies already in the app) and shows any existing matches for review, then opens MusicBrainz's own prefilled Release Editor in a new tab. You sign in and submit there yourself — the app never stores MusicBrainz credentials or automates the login. After submitting, MusicBrainz redirects back and the card shows a Submitted link to the new release. See [Submit to MusicBrainz](#submit-to-musicbrainz).
- **New release checks:** "Check All Artists" scans tracked, non-archived artists and badges new finds `UNSEEN`. Checks can be paused, resumed, and logged to the Scan Logs panel.
- **Sources and themes:** Enable and reorder each source in Settings > General > Sources. Pick a built-in theme or edit colors in Custom.
- **Settings layout:** Collapsible General, AI Assistant, Dedup / Maintenance, Calendar and Integrations sections keep preferences and their actions together: dedup runs live in **Settings > Dedup / Maintenance**, assistant testing in **Settings > AI Assistant**, and webhook testing in **Settings > Integrations**.
- **Source links and MB confirmation:** Tracking an artist fills missing Apple Music, Bandcamp, SoundCloud and Deezer links from MusicBrainz artist URL relationships. Existing links are never overwritten, and identifiers already linked to another tracked artist are skipped. Search suggestions, link-source choices and AI confirmation cards show a `✓ MB` marker when a suggested link is confirmed by MusicBrainz, giving reassurance before adding or linking. Missing links are checked automatically for new or never-checked artists, and **Fill missing links** rechecks the rest on demand.
- **Artist notes:** Free-text notes per artist, with automatic backfill from MusicBrainz, Wikidata, Wikipedia and Bandcamp/SoundCloud data. Manual notes are never overwritten.
- **AI assistant (optional):** A chat panel that can answer questions about your library, run note backfill and checks, and propose notes, links, new artists and duplicate hides for your approval. Needs your own OpenAI-compatible server.
- **AI dedup suggestions (optional):** The model judges likely-duplicate pairs; the app picks the survivor by source priority and only proposes hiding the other. Nothing is auto-hidden.
- **Webhook notifications (optional):** POST JSON to your own endpoint when a scan finds new releases or on release day.
- **Backup:** Export artists as JSON, or stop the app and copy `music-release-tracker.db`. The app also writes automatic snapshots to `BACKUP/`.

## Quick Start

```
git clone https://github.com/Jawsled/music-release-tracker.git
cd music-release-tracker
python run.py
```

On Windows you can run `Music-Release-Tracker.bat` instead. For a Start Menu entry, shortcut the `.bat` file into `C:\ProgramData\Microsoft\Windows\Start Menu\Programs`.

First run creates a dedicated launcher environment, installs dependencies, and opens the web UI at `http://127.0.0.1:7070`.

### Port

The app prefers `7070`. If Windows reserves that range, it picks the next free port and prints the URL. To choose your own, use Settings > General > Advanced server settings > Port (restart required), or:

```
python run.py --port 8080
MUSIC_RELEASE_TRACKER_PORT=8080 python run.py   # Linux/macOS
set MUSIC_RELEASE_TRACKER_PORT=8080 && python run.py   # Windows
```

### Conda (optional)

`Music-Release-Tracker (conda).bat` runs the app under Anaconda instead. The environment name should be `music-release-tracker`. It must use Python 3.13 or newer, see [Requirements](#requirements).

## How it works

1. **Add artists:** Search by name, or paste a URL if search misses.
2. **Check for new releases:** Scans the artist selected in the feed dropdown, or all non-archived artists by default.
3. **Browse the feed:** Click `UNSEEN` badges to dismiss them, or use *Mark All as Seen*. Expand cards for tracklists and streaming links.

When you first add an artist, existing releases are imported as already seen: only later checks mark releases as new.

## Pages

### Artists

- Search queries the enabled sources. Names matching across platforms merge into one row.
- If search misses, paste an MBID or a full URL (MusicBrainz, Apple Music, Spotify, Deezer, Bandcamp, SoundCloud). Tidal, Qobuz, Amazon Music and YouTube links resolve via MusicBrainz URL relationships.
- Link or unlink sources for an already-tracked artist: unlinking removes that source's releases.
- **Fill missing links** fills empty Apple Music, Bandcamp, SoundCloud and Deezer fields from MusicBrainz artist URL relationships (from the artist's own MusicBrainz page). Existing links, including manually linked ones, are never overwritten; a link that already belongs to another tracked artist is skipped. Startup checks artists that have never been checked, adding or linking an artist checks that artist in the background, and the button rechecks every MusicBrainz-linked artist still missing a source. Search suggestions, link-source choices and AI confirmation cards mark MB-confirmed links with `✓ MB`; unlinking or replacing a source clears its stored confirmation until MusicBrainz confirms the new value.
- Archive inactive artists: archived artists stay in the library but are skipped by full scans.
- Import/export artists as JSON: exports cover artists only, not releases or settings. They include external source IDs, MusicBrainz link confirmations and the last link-check timestamp.

### Feed

- **Timeline:** Release dates sort newest-first within both sections: upcoming releases appear above the `Today` divider with the latest dates first, followed by today and past releases. Partial dates (`2026-11`, `2027`) sort by the start of their period.
- **Filters:** Artist dropdown, release-type chips, title/artist search, Upcoming and This month toggles, sort by date, recently added or artist. Filters persist in localStorage and the URL hash.
- **Check:** Checks the artists selected in the dropdown. Progress, failures and a summary appear in the popup.
- **Collaborations:** Visible copies of the same release under two or more tracked artists fold into a single card. Copies match by a shared platform ID (MusicBrainz release group, iTunes collection, Deezer album, Bandcamp item, or SoundCloud playlist/track) or, without a shared ID, by normalized title + exact release date + release type when no source conflicts. Within a combined card the configured source priority picks the displayed copy: copies from lower-priority sources are absorbed into the card — still included for artist labels, unseen state and card actions, but visually suppressed so they add neither a separate card nor a second source icon. The card lists every artist as a clickable filter in the source release's credit order (using stored MusicBrainz credit ordering; earliest-stored order when only two artists give no pairwise hint), combines credits and cover fallback, dedupes source links, and unions unseen state; hide and mark-seen actions apply to all grouped rows only when clicked. This is display-only: no rows are merged or hidden in the database (each tracked artist keeps its own stored entry), and Hidden only stays one row per copy.
- **Unseen / hidden:** `UNSEEN` means newly added to the database, regardless of release date. The Hidden only filter lists manual hides and dedup hides, with the reason and an Unhide action; it is not folded into collaboration cards.
- **Tracklist and cover art:** Tracklists for everything but one-track Singles, with a copy button. Multi-song Singles (including iTunes and Deezer Singles with unknown track counts, learned on first expansion) show the same Tracklist expander as albums/EPs. Click a cover to download it at 500, 1000, 1500 or 2000 px (1000 preselected).
- **Submit to MusicBrainz:** Non-MusicBrainz cards show a **Submit to MB** action (hidden when any grouped copy already came from MusicBrainz). The review dialog first checks for existing MusicBrainz releases/release groups — by exact source URL, by artist + title search, and against MusicBrainz copies already in the app — and lists matches with links before anything is opened. If the duplicate check cannot finish, or matches exist, a confirmation checkbox is required. The dialog lets you tweak everything that will be prefilled before opening (title, type, status, packaging, date, artist credit with MusicBrainz IDs when known, source URL relationship when a direct release page URL exists — search/profile fallback URLs are never seeded, tracklist with lengths, release-group MBID, and the edit note) and opens MusicBrainz's prefilled Release Editor in a new tab on your click. When the duplicate check finds an existing release group for the same artist/title, the dialog pre-fills its MBID so the new release joins that group instead of creating a new one; leave it blank to create a new release group from the type. Sign in there yourself, review and fix anything, then submit on MusicBrainz; the app records only that the editor was opened (the card button becomes **MB editor**) and, when MusicBrainz redirects back, the new release MBID. Cards show a **Submitted** link once a submission is confirmed, plus a **Cover art** button that opens MusicBrainz's add-cover-art form for the new release pre-seeded with the source artwork (cover art can't be seeded into the release editor itself — it lives in the Cover Art Archive, attached to the release after it exists). Grouped collaboration cards submit all their rows together.
- **Calendar export:** The Calendar (.ics) link downloads upcoming visible releases matching the current filters. Only full `YYYY-MM-DD` dates become events.
- **Keyboard:** `/` focuses search, `c` toggles the check popup, `1`/`2` switch to Feed/Artists, `?` lists shortcuts, `Esc` closes panels.

### Hidden releases

Hidden rows are never deleted. Each row records a `hidden_reason`:

| `hidden_reason` | Meaning | Next dedup pass |
| --- | --- | --- |
| `manual` | You hid it from the feed. | Left alone. |
| `dedup_title` | Another copy of the same title and type family survived under the configured source priority (default MusicBrainz > iTunes > Bandcamp > SoundCloud > Deezer). | Restored if the duplicate disappears or priority now favors this copy. |
| `dedup_track` | The single's title appears on an album/EP tracklist. MusicBrainz always matches; SoundCloud only within the configured date window (default ±1 day). | Restored if the tracklist entry or album disappears. |
| `dedup_ai` | You confirmed an AI or assistant-card duplicate hide. | Stays hidden until you unhide it; re-evaluated when source priority changes. |
| `''` (empty) | Hidden by an older version, before reasons existed. | Left alone. |

**Source priority:** Settings > General > Sources lets you enable and reorder sources (highest priority first). The order controls which copy survives title dedup and the hide direction of AI/assistant duplicate suggestions; unknown sources rank after all known sources, and sources omitted from a saved list are appended in default order. Saving a new order immediately re-runs global dedup: previously auto-hidden duplicates that now win are restored, the old copies are hidden under the same automatic reason, and manual hides as well as copies you restored (`dedup_ignored`) are never overridden.

Unhiding any release marks it user-preferred (`dedup_ignored = 1`), so later dedup passes keep it visible. Hidden rows are excluded from the unseen count and `SINGLE` badge matching.

### Submit to MusicBrainz

Releases that only exist on iTunes, Bandcamp, SoundCloud or Deezer can be submitted to MusicBrainz from their feed card. The card action is hidden when a grouped copy already comes from MusicBrainz or the database already holds a MusicBrainz duplicate (including hidden or role-reversed copies).

1. **Review duplicates first.** Clicking **Submit to MB** opens a dialog that checks MusicBrainz for existing matches by exact source URL, by artist + title release-group and release searches, and against MusicBrainz copies already in your library. Matches appear with links; when matches exist, or when the MusicBrainz search could not finish, a confirmation checkbox is required before the editor can be opened. If the local checks find an existing MusicBrainz entry, the dialog stops with an explanation instead of offering a duplicate.
2. **Tweak the prefill.** Everything handed to the MusicBrainz Release Editor is editable before opening: title, release type, status, packaging, release date, artist credit (with MusicBrainz artist MBIDs when known), source URL relationship, tracklist with per-track titles and lengths, release-group MBID, and the edit note. Duplicate matches that reference an existing release group include a **Use this release group** button to copy its MBID into the prefill; when the duplicate check finds a release group for the same artist/title it is pre-filled automatically. Tracks can be reordered with the ↑/↓ buttons, added or removed, and validation errors are shown inline before the editor can open.
3. **Submit on MusicBrainz.** **Open prefilled editor** posts the seed to MusicBrainz's own Release Editor in a new tab. Music Release Tracker never stores MusicBrainz credentials or scripts a login: sign in there yourself, review anything that looks off, and save the release. The app records only that the editor was opened (the card button changes to **MB editor**).
4. **Confirm the return.** MusicBrainz redirects back with a one-time token; the app consumes it server-side, records the new release MBID on every grouped row, and updates the card to a **Submitted** link. If the redirect is cancelled or the MBID is invalid, nothing is marked as submitted. The Submitted card also offers **Cover art**, which opens MusicBrainz's add-cover-art form pre-seeded with the source artwork (cover art lives in the Cover Art Archive and cannot be added by the release editor itself). The button disappears once front cover art exists on MusicBrainz.

Submission state is stored on `releases` (`mb_submission_opened_at`, `mb_submission_submitted_at`, `mb_submission_release_mbid`); pending redirect tokens live in `meta` under `mb_submit:` keys for 48 hours. Grouped collaboration cards submit all their rows together.

### Assistant

Click **Assistant** in the header: it opens a side panel like Logs and Settings.

- **Read tools:** library overview, artist list and details, release lists and summaries, paged duplicate candidates, stored AI dedup suggestions. Heuristic candidates are pre-filtered deterministically: pairs whose titles describe distinct versions (different remixers, remix vs original, mismatched part/volume numbers, or differing version cuts such as extended or radio edit) are never suggested.
- **Actions:** run regular rule-based dedup immediately (same pass as **Run Dedup**), start note backfill, release checks and AI dedup jobs, then report results. Manual notes are never overwritten.
- **Confirm cards:** artist notes, artist links, artist adds and duplicate hides appear as cards. Nothing is saved, linked or hidden until you click the card's confirm button. Note cards are editable before saving, and confirmed notes are written as manual notes, so automatic backfill never overwrites them; the assistant cannot edit notes, individual duplicate hides or delete artists directly. Dismissing a duplicate card labels it **Not a duplicate**, leaves both rows visible, and persists the decision so candidate and AI runs do not suggest that pair again.
- **Weak-note review:** ask the assistant to find or improve weak artist notes (for example only a country/nationality or genre) and it can filter with `list_artists(weak_note_only=true)`, research candidates, and propose concise replacement cards. Notes follow the library's compact style: usually 20-60 characters (max 80), such as `UK drum and bass producer` or `Electronic side project by artist A & artist B`.
- **History:** chat turns live in browser `localStorage`, not the database. The server keeps no conversation state.
- **Web search (optional):** DuckDuckGo (default), a SearXNG instance, or Off. Results are cached 10 minutes and treated as untrusted text.

Setup: in Settings > AI Assistant, set a Base URL, Model and optional API key. Use **Test connection** there to test the connection. The app calls `<base>/v1/chat/completions`:

- Ollama: `http://127.0.0.1:11434` (or `/v1`), e.g. `llama3.1:8b`
- LM Studio: `http://127.0.0.1:1234/v1`
- llama.cpp server: `http://127.0.0.1:8080/v1`

Use a model that supports OpenAI-style tool calling. Without tool support it can chat but cannot inspect your library. Timeout defaults to 180 seconds (10 to 600); max output tokens is directly typeable, defaults to 4096 (256 to 32768), and can be raised for reasoning models that spend tokens thinking before answering. Uncheck **Send max_tokens parameter** to omit the field entirely and use the server's default budget. The panel footer shows the same meter schema for every server: last turn's rounds, tool steps and tok/s; the session token total with a cache-hit rate (prompt-cache when the server reports it, otherwise tool-result cache hits); and a ring showing the last request's prompt tokens against the configured context window (display only, default 32768).

Chat messages and the tool results needed to answer them are sent to your configured Base URL. With a local server they stay on your computer. The API key is stored in plain text in the local settings table and sent only as a Bearer token to that Base URL.

## AI assistant and local models

All AI features are off until configured. No new dependencies are needed; the app uses the existing `httpx` client. You also don't need a big model. In fact, for relatively small volume text-based task like this benefits from faster smaller model. For testing I used Genma4 12B and 31B, as well as smaller Qwen models. All yieleded similar results.

- **Chat:** Suggested prompts cover recent-release summaries, possible duplicates, note backfill, weak-note review and new release checks. Tool activity shows live as the model works, then collapses into an Activity block.
- **Note backfill:** With "Use AI to fill missing artist notes" on, the model is the last provider, after MusicBrainz, Wikidata, Wikipedia and Bandcamp/SoundCloud data. It receives compact identity facts (including more public search snippets when structured data is thin) and must drop promo and contact text. Generated notes follow the library's compact 20-60 character style (hard max 80). Only blank notes are filled. Results are cached by prompt version, Base URL, model and fact hash; each remaining missing artist reports a reason such as `llm_skip`, `llm_truncated`, `llm_rejected`, `no_facts` or `llm_disabled`.
- **AI dedup:** Enable suggestions in Settings > Dedup / Maintenance, then use **Run AI Dedup** there. Local heuristics pick candidate pairs (title similarity, dates within 7 days of each other - partial `YYYY`/`YYYY-MM` dates count as their whole period, so a few days of imprecision is allowed but never years apart - and album/EP family; max 10 per artist, 50 per run). The model judges each pair; the app picks the survivor by your configured source priority (default MusicBrainz > Apple Music > Bandcamp > SoundCloud > Deezer). Suggestions can be reviewed as chat cards in the Assistant, with Confirm hide / Not a duplicate; when the Assistant runs AI dedup or lists pending suggestions, it immediately proposes every pending suggestion as a card without asking for permission first. Confirming re-validates the pair first; if you change source priority later, confirmed hides are re-evaluated and keep the copy your current order favors (restored copies stay visible). Dismissing (on an AI suggestion or a heuristic candidate card) records the pair as **Not a duplicate** so neither candidate nor AI runs suggest it again, and the model's own "not a duplicate" verdicts are remembered the same way. Nothing is auto-hidden.

## Webhook notifications

Configure in Settings > Integrations > Webhook: without a URL, nothing is sent. Use **Test webhook** there to send a test webhook.

- **URL:** Where events are delivered.
- **Secret (optional):** Sent as the `X-Webhook-Secret` header. Stored locally, never logged.
- **After scans:** A `new_releases` event carries releases the scan newly surfaced. Delivery is fire-and-forget, so a broken endpoint never stalls a scan.
- **Release day:** A `release_day` event carries every visible release dated today (UTC). Checked at startup, after scans, and every 24 hours. A release is flagged only after a successful 2xx response, so failures retry on the next trigger.
- **Test:** Posts a `test` event with a sample release.

All events share one envelope:

```json
{
  "event": "new_releases",
  "app": "music-release-tracker",
  "timestamp": "YYYY-MM-DDThh:mm:ss.123456+00:00",
  "total": 1,
  "releases": [
    {
      "release_id": 42,
      "artist": "artist-name",
      "title": "release-name",
      "release_type": "Album",
      "release_date": "YYYY-MM-DD",
      "source": "musicbrainz",
      "url": "https://musicbrainz.org/release-group/..."
    }
  ]
}
```

`url` is the stored release URL, or the MusicBrainz release-group page for MusicBrainz releases, or empty. Delivery retries up to 3 attempts with a 10 second timeout each, only on 5xx responses and network errors (backoff 1s, then 3s). Outcomes are written to the Scan Logs.

## Database

SQLite (`music-release-tracker.db`) with six active tables: `artists`, `releases`, `meta` (settings and internal state), `api_cache` (upstream response cache), `dedup_suggestions` (AI dedup proposals) and `dedup_pair_decisions` (persisted "Not a duplicate"/confirmed pair decisions). Older databases may also have an unused legacy `release_artists` table.

`init_db()` upgrades existing files in place on startup: missing tables, columns and indexes are added automatically, and schema changes are additive, so old databases keep working. See [Hidden releases](#hidden-releases) for `hidden_reason` values in `releases`. MusicBrainz submission state lives on `releases` as `mb_submission_opened_at`, `mb_submission_submitted_at` and `mb_submission_release_mbid`; one-time redirect tokens are kept in `meta` under `mb_submit:` keys for 48 hours.

Artist snapshots are written to `BACKUP/` before migrations run and every 24 hours (latest 30 kept). Cover art for MusicBrainz releases is proxied through `/api/covers/{mbid}` and cached in `.cache/covers/` (regenerable, safe to delete). Tracklists, streaming links and artist links are cached in `api_cache` (TTLs in `cache.py`; entries untouched for 90 days are pruned at startup).

## Known Issues

- **MusicBrainz slowness:** Scans are slow due to global MusicBrainz rate limiting.
- **iTunes quirks:** No release type (everything is `collectionType=Album`), so the app classifies by title suffixes. The free Search/Lookup API caps lookups at 200 collections and about 20 calls/min, so very large catalogs may be incomplete. iTunes has no follower counts, so search rows show album counts instead.
- **Bandcamp quirks:** No official search API; the app uses the autocomplete endpoint behind its site search, capped at about 50 bands. Custom-domain stores cannot be resolved automatically; paste an `artist.bandcamp.com` URL or use a MusicBrainz URL relationship. Bandcamp has no EP type; albums are classified as albums unless the title says EP, and track items are singles.
- **Deezer quirks:** Deezer is an opt-in keyless public API source. Catalogue pagination and release dates can include reissues and live recordings, so its scan results can differ from other sources.
- **Near-duplicate titles:** Dedup can miss titles no rule covers. Fully censored words (`****`) are never mapped, by design.
- **MusicBrainz credits:** Scans work at release-group level, so credited artists only appear when individual releases are fetched on demand for tracklists or streaming links.

Telegram support was dropped in a rewrite: use the built-in [webhook notifications](#webhook-notifications) instead.

## Tech Stack

| Layer | Tech |
| --- | --- |
| Backend | Python, FastAPI, SQLite |
| Frontend | Vanilla HTML/CSS/JS (built-in and custom themes) |
| Data sources | MusicBrainz, iTunes Search, Bandcamp, SoundCloud and Deezer APIs. No API keys required. |

## Requirements

- Python 3.13+
- Internet connection (for MusicBrainz / iTunes / Bandcamp / SoundCloud / Deezer APIs)
- Optional: a local (or hosted) OpenAI-compatible chat-completions server for the AI assistant, AI artist-note backfill and AI dedup suggestions

> **Python 3.13 is the new minimum:** Bump any existing venv or conda environment to 3.13+ before running the app. An environment built with an older Python (e.g. 3.10 or 3.11) may install and appear to work, but it is not supported, and the launchers refuse to run on it. `run.py` and `run.pyw` detect a `.venv-run/` built with an older Python and rebuild it automatically. A conda environment must be upgraded by hand:
>
> ```
> conda create -n music-release-tracker python=3.13   # fresh env, or:
> conda install -n music-release-tracker python=3.13  # upgrade an existing env
> ```
>
> For the uv path, make sure a 3.13+ interpreter is available (`uv python install 3.13`), then run `uv sync`.

```
uv sync
uv run music-release-tracker
```

Do not point `run.py` at uv's `.venv`. The two launch methods intentionally use separate environments.

## Acknowledgements

Icons by [thesvg.org](https://thesvg.org), [simpleicons.org](https://simpleicons.org), [tabler.io](https://tabler.io) and [iconmind](https://iconmind.dev/)

Interface sounds use [ruido](https://github.com/AnaArsonist/ruido) by AnaArsonist, MIT licensed. Its [license](static/vendor/ruido/LICENSE) is included with the local copy.

## Disclosure on LLM Use

- The original release by Katemptiness was co-authored with Claude.
- This fork contains bugfixes and feature additions assisted by Qwen3.6, Qwen3.8 and Muse Glimmer 1.5.

## Disclaimer
> - This project is not affiliated with, or endorsed by any of the database providers, streaming platforms, or other entities.
> - This project does NOT offer ability to download soundtracks in any shape or form. The sole aim of this project is to make it easy for its users to track and manage a their own database of releases.