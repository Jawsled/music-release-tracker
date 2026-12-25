# Music Release Tracker

Local-first web app that tracks new releases from MusicBrainz, iTunes, Bandcamp and SoundCloud: no account needed.

![Theme](https://img.shields.io/badge/theme-dark-1a1a2e) ![Python](https://img.shields.io/badge/python-3.13%2B-bb86fc) ![License: MIT](https://img.shields.io/badge/license-MIT-03dac6)

## Features

- **Search and add artists:** Search by name, or paste an MBID or a MusicBrainz, Apple Music, Spotify, Bandcamp or SoundCloud URL. Tidal, Qobuz, Amazon Music and YouTube links also resolve through MusicBrainz URL relationships. Preview before you add.
- **Release feed:** Timeline of albums, EPs, singles and other releases. Search, filter by artist, type, date, unseen or hidden, and sort by date, recently added or artist.
- **Tracklists and streaming links:** Tracklists (with durations and featured credits) for albums and EPs, plus streaming links from the MusicBrainz release page. Singles appearing on an album/EP tracklist get a `SINGLE` badge.
- **Dedup:** Every enabled source is fetched, then duplicates are hidden instead of skipped. MusicBrainz wins over iTunes, Bandcamp and SoundCloud copies; album/EP are treated as one family. See [Hidden releases](#hidden-releases).
- **New release checks:** "Check All Artists" scans tracked, non-archived artists and badges new finds `UNSEEN`. Checks can be paused, resumed, and logged to the Scan Logs panel.
- **Sources and themes:** Toggle each source in Settings. Pick a built-in theme or edit colors in Custom.
- **Settings layout:** Collapsible General, AI Assistant, Dedup / Maintenance, Calendar and Integrations sections keep preferences separate from the run/test controls in **Logs > Maintenance**.
- **Artist notes:** Free-text notes per artist, with automatic backfill from MusicBrainz, Wikidata, Wikipedia and Bandcamp/SoundCloud data. Manual notes are never overwritten.
- **AI assistant (optional):** A chat panel that can answer questions about your library, run note backfill and checks, and propose duplicate hides for your approval. Needs your own OpenAI-compatible server.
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
- If search misses, paste an MBID or a full URL (MusicBrainz, Apple Music, Spotify, Bandcamp, SoundCloud). Tidal, Qobuz, Amazon Music and YouTube links resolve via MusicBrainz URL relationships.
- Link or unlink sources for an already-tracked artist: unlinking removes that source's releases.
- Archive inactive artists: archived artists stay in the library but are skipped by full scans.
- Import/export artists as JSON: exports cover artists only, not releases or settings.

### Feed

- **Timeline:** Release dates sort newest-first within both sections: upcoming releases appear above the `Today` divider with the latest dates first, followed by today and past releases. Partial dates (`2026-11`, `2027`) sort by the start of their period.
- **Filters:** Artist dropdown, release-type chips, title/artist search, Upcoming and This month toggles, sort by date, recently added or artist. Filters persist in localStorage and the URL hash.
- **Check:** Checks the artists selected in the dropdown. Progress, failures and a summary appear in the popup.
- **Unseen / hidden:** `UNSEEN` means newly added to the database, regardless of release date. The Hidden only filter lists manual hides and dedup hides, with the reason and an Unhide action.
- **Tracklist and cover art:** Tracklists for anything but singles, with a copy button. Click a cover to download it at 500, 1000, 1500 or 2000 px (1000 preselected).
- **Calendar export:** The Calendar (.ics) link downloads upcoming visible releases matching the current filters. Only full `YYYY-MM-DD` dates become events.
- **Keyboard:** `/` focuses search, `c` toggles the check popup, `1`/`2` switch to Feed/Artists, `?` lists shortcuts, `Esc` closes panels.

### Hidden releases

Hidden rows are never deleted. Each row records a `hidden_reason`:

| `hidden_reason` | Meaning | Next dedup pass |
| --- | --- | --- |
| `manual` | You hid it from the feed. | Left alone. |
| `dedup_title` | Another copy of the same title and type family survived (MusicBrainz > iTunes > Bandcamp > SoundCloud). | Restored if the duplicate disappears. |
| `dedup_track` | The single's title appears on an album/EP tracklist. MusicBrainz always matches; SoundCloud only within the configured date window (default ±1 day). | Restored if the tracklist entry or album disappears. |
| `dedup_ai` | You confirmed an AI dedup suggestion. | Stays hidden until you unhide it. |
| `''` (empty) | Hidden by an older version, before reasons existed. | Left alone. |

Unhiding any release marks it user-preferred (`dedup_ignored = 1`), so later dedup passes keep it visible. Hidden rows are excluded from the unseen count and `SINGLE` badge matching.

### Assistant

Click **Assistant** in the header: it opens a side panel like Logs and Settings.

- **Read tools:** library overview, artist list and details, release lists and summaries, duplicate candidates, stored AI dedup suggestions.
- **Actions:** start note backfill, release checks and AI dedup jobs, then report results. Manual notes are never overwritten.
- **Confirm cards:** duplicate hides, artist links and artist adds appear as cards. Nothing happens until you click Confirm. The assistant cannot edit notes, hide releases or delete artists directly.
- **History:** chat turns live in browser `localStorage`, not the database. The server keeps no conversation state.
- **Web search (optional):** DuckDuckGo (default), a SearXNG instance, or Off. Results are cached 10 minutes and treated as untrusted text.

Setup: in Settings > AI Assistant, set a Base URL, Model and optional API key. Use **Logs > Maintenance** to test the connection. The app calls `<base>/v1/chat/completions`:

- Ollama: `http://127.0.0.1:11434` (or `/v1`), e.g. `llama3.1:8b`
- LM Studio: `http://127.0.0.1:1234/v1`
- llama.cpp server: `http://127.0.0.1:8080/v1`

Use a model that supports OpenAI-style tool calling. Without tool support it can chat but cannot inspect your library. Timeout defaults to 180 seconds (10 to 600).

Chat messages and the tool results needed to answer them are sent to your configured Base URL. With a local server they stay on your computer. The API key is stored in plain text in the local settings table and sent only as a Bearer token to that Base URL.

## AI assistant and local models

All AI features are off until configured. No new dependencies are needed; the app uses the existing `httpx` client.

- **Chat:** Suggested prompts cover recent-release summaries, possible duplicates, note backfill and new release checks. Tool activity shows live as the model works, then collapses into an Activity block.
- **Note backfill:** With "Use AI to fill missing artist notes" on, the model is the last provider, after MusicBrainz, Wikidata, Wikipedia and Bandcamp/SoundCloud data. It receives compact identity facts and must drop promo and contact text. Only blank notes are filled. Results are cached by prompt version, Base URL, model and fact hash.
- **AI dedup:** Enable suggestions in Settings > Dedup / Maintenance, then use **Logs > Maintenance > Run AI Dedup**. Local heuristics pick candidate pairs (title similarity, date proximity, album/EP family; max 10 per artist, 50 per run). The model judges each pair; the app picks the survivor by source priority (MusicBrainz > Apple Music > Bandcamp > SoundCloud). Suggestions can be reviewed as chat cards in the Assistant, with Confirm hide / Dismiss. Confirming re-validates the pair first. Nothing is auto-hidden.

## Webhook notifications

Configure in Settings > Integrations > Webhook: without a URL, nothing is sent. Use **Logs > Maintenance** to send a test webhook.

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

SQLite (`music-release-tracker.db`) with five active tables: `artists`, `releases`, `meta` (settings and internal state), `api_cache` (upstream response cache) and `dedup_suggestions` (AI dedup proposals). Older databases may also have an unused legacy `release_artists` table.

`init_db()` upgrades existing files in place on startup: missing tables, columns and indexes are added automatically, and schema changes are additive, so old databases keep working. See [Hidden releases](#hidden-releases) for `hidden_reason` values in `releases`.

Artist snapshots are written to `BACKUP/` before migrations run and every 24 hours (latest 30 kept). Cover art for MusicBrainz releases is proxied through `/api/covers/{mbid}` and cached in `.cache/covers/` (regenerable, safe to delete). Tracklists, streaming links and artist links are cached in `api_cache` (TTLs in `cache.py`; entries untouched for 90 days are pruned at startup).

## Known Issues

- **MusicBrainz slowness:** Scans are slow due to global MusicBrainz rate limiting.
- **iTunes quirks:** No release type (everything is `collectionType=Album`), so the app classifies by title suffixes. The free Search/Lookup API caps lookups at 200 collections and about 20 calls/min, so very large catalogs may be incomplete. iTunes has no follower counts, so search rows show album counts instead.
- **Bandcamp quirks:** No official search API; the app uses the autocomplete endpoint behind its site search, capped at about 50 bands. Custom-domain stores cannot be resolved automatically; paste an `artist.bandcamp.com` URL or use a MusicBrainz URL relationship. Bandcamp has no EP type; albums are classified as albums unless the title says EP, and track items are singles.
- **Near-duplicate titles:** Dedup can miss titles no rule covers. Fully censored words (`****`) are never mapped, by design.
- **MusicBrainz credits:** Scans work at release-group level, so credited artists only appear when individual releases are fetched on demand for tracklists or streaming links.

Telegram support was dropped in a rewrite: use the built-in [webhook notifications](#webhook-notifications) instead.

## Tech Stack

| Layer | Tech |
| --- | --- |
| Backend | Python, FastAPI, SQLite |
| Frontend | Vanilla HTML/CSS/JS (built-in and custom themes) |
| Data sources | MusicBrainz, iTunes Search, Bandcamp and SoundCloud APIs. No API keys required. |

## Requirements

- Python 3.13+
- Internet connection (for MusicBrainz / iTunes / Bandcamp / SoundCloud APIs)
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

## Disclosure on LLM Use

- The original release by Katemptiness was co-authored with Claude.
- This fork contains bugfixes and feature additions assisted by Qwen3.6, Qwen3.8 and Muse Glimmer 1.5.
