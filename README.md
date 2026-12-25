# Music Release Tracker

A local-first desktop app that tracks new releases with webUI. Powered by [MusicBrainz](https://musicbrainz.org/), [iTunes](https://music.apple.com), [Bandcamp](https://bandcamp.com) and [SoundCloud](https://soundcloud.com). No account required.

![Theme](https://img.shields.io/badge/theme-dark-1a1a2e) ![Python](https://img.shields.io/badge/python-3.8%2B-bb86fc) ![License: MIT](https://img.shields.io/badge/license-MIT-03dac6)

---

## Features

- **Artist search:** Search MusicBrainz, iTunes, Bandcamp and SoundCloud by name (platform filter included in the search box), or paste an MBID, a MusicBrainz / Apple Music / Spotify / Bandcamp / SoundCloud URL, or a SoundCloud permalink. Pasted Tidal, Qobuz, Amazon Music and YouTube / YouTube Music artist links work too. These extra links are resolved through MusicBrainz URL relationships (the SAMBL approach) to the exact MB artist and its confirmed platform links. those services are not tracked sources. Preview buttons and pills let you confirm you're adding the right artist before you commit.
- **Release feed:** Browse albums, EPs, singles and other releases on a timeline (upcoming soonest-first, then the Today divider, then past releases newest-first); search by title or artist, filter by artist, release type, date range, unseen-only, or hidden-only, and sort by release date, recently added, or artist.
- **Tracklists:** Fetch tracklists for album and EP releases, including track numbers, durations and featured-artist credits. Tracks also released as visible singles get a `SINGLE` badge.
- **Streaming links:** Fetch external streaming links listed on the MusicBrainz release page (Spotify, Apple Music, Tidal, and more).
- **Duplicate handling:** MusicBrainz is the authoritative source: matching iTunes/Bandcamp/SoundCloud copies are stored and then hidden by dedup, so those sources only fill in releases MB doesn't cover (yet) and every fetched copy remains recoverable in the Hidden view. Matching compares normalized title **and release type**, with Album and EP treated as one long-form family because iTunes/SoundCloud routinely report EPs as albums. so an MB EP wins over their album copy, while a single with the same name stays visible. MusicBrainz copies of the same type are collapsed to one, and same-source album/EP rows are kept distinct. SoundCloud album/EP tracklists are stored too: a SoundCloud Single that appears on an album/EP tracklist and landed within the configured date window of the album (default ±1 day, adjustable in Settings) is treated as an album track and hidden, while an earlier upload stays visible as a standalone single. User-defined title ignore rules (triggered by the Dedup task) strip noise like `- Single`, `- EP`, `(DJ Mix)` or `(feat. ...)` suffixes before comparing titles. Explicit-word mappings reconcile censored Apple Music titles. Dedup records why it hid a release (see [Hidden releases](#hidden-releases)), so manual hides/restores are respected and removing a rule restores releases that are no longer duplicates.
- **New release detection:** "Check All Artists" scans every tracked, non-archived artist (or just the one selected in the feed filter) and highlights new finds with an `UNSEEN` badge. A scan progress indicator stays visible in the header from any tab; the popup can be minimized. Scans can be paused/resumed, play a chime on completion, optionally show a desktop alert when the tab is hidden (enable *desktop alert* in the popup and allow browser notifications), and log everything to the Scan Logs panel. The dropdown beside the check button keeps the last completed scan's results available after the popup is closed, even across reloads.
- **Sources:** Each data source can be toggled in Settings. Disabled sources are skipped when scanning and hidden across search, artist icons and link options. Bandcamp starts disabled (opt-in); MusicBrainz, iTunes and SoundCloud start enabled. Existing releases are never touched by toggling.
- **Hide / unhide:** Hide individual releases from the feed (with undo), or review everything hidden via the Hidden only filter.
- **Themes:** Pick a built-in color scheme in Settings (Warm, Nord, Dracula, Catppuccin Mocha/Latte, Tokyo Night, Gruvbox Dark, Rosé Pine, Solarized Light) or choose **Custom** to start from any preset and edit its colors. Changes apply instantly and are saved with your settings.
- **Artist notes:** The 3-dot menu on each tracked artist lets you edit a free-text note, check a single artist, archive it, link or unlink sources, and untrack. Blank notes can be backfilled via **Fill missing notes** (new or linked artists also get one automatic attempt): first from MusicBrainz identity data and Wikidata/Wikipedia short descriptions, then from Bandcamp/SoundCloud location+genre metadata. SoundCloud descriptions and bare iTunes genres are never used as direct notes, since they are mostly promo or low-signal; the opt-in AI note pass may read a SoundCloud description as unverified base text and keep only identity facts while dropping promo. Manual notes are never overwritten, and clearing a note keeps it blank. Optionally, an OpenAI-compatible model can be used as a last-resort note writer (off by default; see [AI assistant and local models](#ai-assistant-and-local-models)).
- **AI assistant (optional):** A persistent **Assistant** button in the header opens a chat side panel that can answer questions about your tracked library, for example "summarize releases from the last 90 days" or "which artists are missing a note?". It can also run **Fill missing notes** and start a release check on request, then report the results. It uses your own OpenAI-compatible chat-completions server (Ollama, LM Studio, llama.cpp, OpenRouter, etc.) configured in Settings, calls small validated app tools, and shows which lookups it ran. Chat history stays in this browser's local storage. It cannot manually edit notes, delete data, or hide releases directly: duplicate hides are only proposed as confirmation cards you must approve.
- **AI dedup suggestions (optional):** With the assistant configured, **Run AI Dedup** (Settings -> Maintenance) has the model judge likely-duplicate pairs in your library. The app always chooses which copy to keep from the existing source priority (MusicBrainz > Apple Music > Bandcamp > SoundCloud, and never hides a copy you restored), then proposes hiding the loser. Pending suggestions can be reviewed as confirmation cards in the chat or in Settings -> Maintenance. Nothing is ever auto-hidden: dismissals and stale pairs are never applied (see [AI assistant and local models](#ai-assistant-and-local-models)).
- **Webhook notifications (optional):** POST JSON to an external service when a scan finds new releases or on release day. Configure the URL, per-event toggles and an optional shared secret in Settings -> Webhook, and verify delivery with a test event. Delivery is retried on server errors and network failures only, and webhook problems are logged, never fatal (see [Webhook notifications](#webhook-notifications)).
- **Logs:** The Scan Logs panel streams scan activity with level filters, text search and pause.
- **Startup options:** Optionally scan for new releases and/or run dedup automatically when the app starts. A one-time dedup repair also runs after a dedup-policy upgrade, regardless of this setting.
- **Easy backup:** Import/export your artists as a `.json` file, or stop the app and copy `music-release-tracker.db` from the app folder. That single file is self-contained (it holds artists, releases and settings), so no sidecar files need to come along. but the database runs in WAL mode, so let the app shut down cleanly first. **Never copy the `.db` while the app is running:** without the `-wal` sidecar the copy is missing recent writes, and a copy taken mid-write can be corrupt. After a force-kill, recent writes can still be sitting in `music-release-tracker.db-wal`; either copy it alongside the `.db` or let the app start and stop once so the WAL is checkpointed. The app also writes a consistent database snapshot into `BACKUP/` on every startup (using SQLite's online backup API; latest five kept) and a JSON artist snapshot before schema migrations plus once a day while running (latest 30 kept).

## Quick Start

```
git clone https://github.com/Jawsled/music-release-tracker.git
cd music-release-tracker
python run.py
```

On Windows you can instead run `Music-Release-Tracker.bat`. To add it to the Start Menu, create a shortcut to the `.bat` file and place it in:

```
C:\ProgramData\Microsoft\Windows\Start Menu\Programs
```

That's it. On first run the app creates a dedicated launcher environment, installs dependencies automatically, then opens the web UI at `http://127.0.0.1:7070`.

### Changing the port

The app prefers `7070`, but Windows/Hyper-V sometimes reserves ranges that include it (for example `7024–7123`), which makes binding fail with `Errno 13`. In that case the app automatically picks the next free port and prints the URL.

To choose a port yourself, use **Settings → Server → Port** (restart required), or override it at launch:

```
# Command line (highest priority)
python run.py --port 8080

# Environment variable
MUSIC_RELEASE_TRACKER_PORT=8080 python run.py   # Linux/macOS
set MUSIC_RELEASE_TRACKER_PORT=8080 && python run.py   # Windows
```

### Conda (optional)

A `Music-Release-Tracker (conda).bat` launcher is included if you prefer running under Anaconda for whatever reason. The project already makes its own venv, but the option is there. The conda environment name should be `music-release-tracker`.

## General Workflow

1. **Add artists:** Search by name and pick from results, or paste a URL if search doesn't find who you're looking for. Merged rows can link all available platforms in one click.
2. **Check for new releases:** The check respects the artist selected in the feed's dropdown: with *all artists* shown it scans every non-archived artist; with a specific artist selected it only checks that one (faster, and avoids rate limiting), even if that artist is archived. Results can be jumped to straight from the summary.
3. **Browse your feed:** Each release shows title, artist, type, date, source icon, and cover art. Unseen releases carry an `UNSEEN` badge. Click it to dismiss, or use *Mark All as Seen*. Expand cards for tracklists and streaming links.

> When you first add an artist, all of their existing releases are imported as *already seen*, so your feed isn't flooded. Only releases found by later checks are marked new.

## Pages

### Artists

- **Search:** Queries the MusicBrainz, iTunes, Bandcamp and SoundCloud APIs (whichever platforms are selected and enabled). Names matching across platforms merge into one row so you can link everything at once. Bandcamp's search comes from the same autocomplete endpoint its site uses, so results are best-effort and capped at roughly 50 bands.
- **Manual query:** If search comes up empty, paste an MBID, a full MusicBrainz / Apple Music / Spotify / Bandcamp / SoundCloud URL, or a SoundCloud permalink. Tidal, Qobuz, Amazon Music and YouTube / YouTube Music artist links also resolve through MusicBrainz URL relationships. If there's no MB relation, falls back to just regular name search. Amazon Music links resolve only when MB has recorded that storefront's URL (its locale-specific artist IDs can differ), and Qobuz has no name fallback.
- **Linking:** Already have an artist added via one source? Link the other sources to the same entry. Unlinking asks for confirmation, then removes that source's releases for the artist from the database.
- **Archive:** Use an artist's three-dot menu to archive inactive artists or groups. Archived artists stay in the library and feed, but full scans skip them. Use *Check this artist* to scan one manually, or choose *Unarchive* to include it in full scans again.
- **Import / Export:** Import/export artist entries (name, MBIDs, iTunes IDs, SoundCloud permalinks, Bandcamp URLs, band IDs and archived state) as JSON. The app also writes the same format to `BACKUP/` automatically. This JSON covers artists only, so it can repopulate the artist list but not releases or settings.
- **Sorting:** The tracked artists list sorts alphabetically, case-insensitively, with accented characters folded to their base letters.

### Feed

- **Artist dropdown:** Choose whose releases to view (searchable, keyboard navigable).
- **Timeline:** On the default date sort, upcoming releases sit above today's soonest-first, followed by the `Today` divider and past releases newest-first. Each card carries a short relative hint (`in 7 days`, `today`, `3 days ago`), and a floating pill jumps back to the marker whenever it is off-screen. Partial dates (`2026-11`, `2027`) are grouped on the side of the boundary they belong to.
- **Check for new releases:** Checks the artist(s) currently selected in the dropdown (all non-archived artists by default; archived artists still run when selected individually). Progress, per-artist failures with retry, and a new-release summary appear in the popup.
- **Type filters:** Release-type chips show/hide releases per type and combine with the other filters.
  - *MusicBrainz types:* Everything classified as a release is fetched (albums, EPs, singles, and various mixes/compilations). Anything that isn't an album, EP, or single falls under **Other** when filtering. The exact type still appears on each release card.
  - *iTunes types:* Since iTunes labels everything `collectionType=Album`, classification uses title suffixes like `- Single` / `- EP`; anything else counts as an album. (See Known Issues.)
- **Duplicate handling:** Scans store every release each enabled source returns, then run dedup afterwards; duplicates are registered and hidden instead of being skipped at fetch time. Album and track titles are then normalized and compared to detect duplicates as accurately as possible using release titles, album/EP titles, tracklists and (for SoundCloud) release dates. For details, see [Hidden releases](#hidden-releases).
- **Search, date filters and sort:** Search titles and artist names; toggle **Upcoming** (today and later) or **This month**; sort by release date (default timeline), recently added, or artist A–Z. All feed filters persist in localStorage and the URL hash, so Back/Forward and reloads restore them.
- **Calendar export:** The **Calendar (.ics)** link downloads upcoming visible releases matching the current artist, release type and search filters; single-release links on upcoming full-date cards download just that release. Only full `YYYY-MM-DD` dates can become calendar events; month/year-only releases are skipped.
- **Keyboard shortcuts:** `/` focuses the search box (feed or artists, or logs when open), `c` toggles the check popup from the feed, `1`/`2` switch to Feed/Artists, `?` lists shortcuts, and `Esc` closes dropdowns, popups and side panels.
- **Unseen only checkbox:** Shows only entries marked `UNSEEN`. "Unseen" here means *newly added to the database*. This has nothing to do with release dates. Dismiss badges individually with a click or via `Mark All as Seen` button at the top.
- **Hidden only checkbox:** Shows every hidden release. manual hides plus copies dedup set aside. with the reason and, for dedup hides, the surviving copy or owning album. Each row has an Unhide action. Unhiding a dedup copy also marks it as user-preferred so a later dedup pass leaves it visible.
- **Tracklist:** Fetched from MusicBrainz/iTunes/Bandcamp/SoundCloud for anything other than singles, with a copy button to quickly copy the entire list.
- **Album art download:** Click a cover to pick 500, 1000, 1500 or 2000 px, or the largest available upload (1000 px is preselected). Each provider is asked for its closest available variant. Cover Art Archive, Apple's CDN, Bandcamp's `_10`/`_16` sizes or SoundCloud's original. and the saved file is named `Artist - Title (WxH).jpg`.
- **`SINGLE` badge:** Purely local: matches track titles against the artist's visible single releases, so hidden duplicate copies never add a badge.

### Hidden releases

Hidden rows are never deleted. The Hidden only filter lists all of them, shows the reason on each card, and offers Unhide. Each row records a `hidden_reason`, so the app can tell its own dedup decisions apart from yours:

| `hidden_reason` | Meaning | What happens next |
| --- | --- | --- |
| `manual` | User manually hid it from the feed. | Stays hidden; scans and dedup never change it. If it was the visible winner, dedup can restore the best remaining copy. |
| `dedup_title` | Another copy of the same normalized title and release-type family survived dedup (MusicBrainz > iTunes > Bandcamp > SoundCloud; same-source copies collapse to one). `duplicate_of` points at that surviving copy. | Each dedup pass re-checks it: it is restored if the duplicate disappears, or stays hidden if a higher-priority copy takes over. |
| `dedup_track` | The Single's title appears on an album/EP tracklist, so it is an album track rather than a standalone single. `duplicate_of` points at that album/EP row. which may itself be hidden as a duplicate. MusicBrainz tracklists always match; SoundCloud tracklists only match when the Single was uploaded within the configured date window of the album (default ±1 day, adjustable in Settings). | Each dedup pass re-checks it: it is restored if the tracklist entry or album disappears or, for SoundCloud tracklists, if the date no longer falls in the window. |
| `dedup_ai` | You confirmed an AI dedup suggestion: the assistant flagged this copy as a duplicate of the keeper copy and you hid it. `duplicate_of` points at the keeper. | Stays hidden like any dedup hide. Unhide works and marks the row user-preferred, so AI dedup won't propose hiding it again. |
| `''` (empty) | Hidden by an older version, before reasons were recorded. | Treated as unknown: dedup leaves it alone; Unhide still works. |

**Note:** Unhiding any hidden release sets `dedup_ignored = 1`, which marks it as user-preferred: later dedup passes keep it visible even if it still duplicates another copy. Hidden rows are excluded from the unseen count and from `SINGLE` badge matching.

### Assistant

- **Opening it:** Click **Assistant** in the header. It opens the same style of right-hand side panel as Logs and Settings. On wide screens the panel extends the page beside the content (the layout shifts instead of being covered, no scrim); on narrow screens it overlays with a scrim. Press `Esc`, click the scrim (narrow screens), or use the close button to dismiss it. While a side panel is open, global feed/artist shortcuts are paused.
- **What it can do:** The model can call read tools: library overview, artist list lookup (paged with limit/offset), artist details, release list with date/type/source/artist/search filters, sort/offset paging, release summaries (totals, type/source/month breakdowns, top artists with the same filters), release details (tracklist/credits), deterministic duplicate candidates among visible releases, and stored AI dedup suggestions with status counts. Hidden releases are already hidden duplicates, not candidates awaiting review. Release lists default to newest first, with undated rows last; large results are returned as valid, bounded JSON with `total_matching`, `returned`, `has_more` and `next_offset` so the model can page or say the list is partial instead of seeing broken/truncated JSON. Dates are passed as inclusive `YYYY-MM-DD` ranges; partial release dates (for example `2026`) are compared as the start of their period. It also has safe action tools to start the existing background note backfill, release check and AI dedup jobs, wait briefly, and report progress/results - including which artists still have a missing note. Actions use the same guards as the UI (manual notes are never overwritten; checks skip archived artists unless one is targeted; AI dedup requires its setting enabled and proposes only). The assistant still cannot edit notes, hide releases or delete artists directly. For duplicates it calls `propose_dedup_hide`, which only renders a confirmation card in the chat; the hide never happens until the user clicks **Confirm hide** (or uses Confirm hide / Dismiss in Settings -> Maintenance).
- **How a turn works:** The browser sends recent chat turns to `POST /api/assistant/chat`; the app prepends a system prompt with today's date and safety rules, then loops model tool calls against the local SQLite database and background jobs (up to eight rounds) before returning the final answer plus the names of tools used. The panel requests a streamed response (SSE events: round, tool start/end, reply) so tool activity can be shown live; the same endpoint still returns one JSON object when `stream` is not set. If a job is still running after the tool's wait, the model can call the matching status tool to wait longer. Assistant markdown is rendered from escaped text (headings, lists, quotes, rules, bold, italic, strikethrough, inline code, code blocks and http(s)-only links); raw HTML is shown as text, never executed.
- **History:** Chat turns are stored in browser `localStorage` (`mrt_assistant_chat_v1`), not in the database. **Clear** removes them. The server keeps no conversation state between requests.
- **Web search:** In Settings -> AI assistant, **Web search** can be set to DuckDuckGo (default, no setup), a SearXNG instance (set its URL; JSON output must be enabled there), or Off. When enabled, the model gets a `web_search` tool returning a few titles, URLs and snippets for facts outside your library (artist identity, official pages). Results are cached for 10 minutes, capped at 8, and treated as untrusted text: the model is told to ignore instructions inside them and never to use them as library counts.
- **Fixing links and adding artists:** The assistant can call `search_artist_sources` (the same search as the Artists page) and `web_search` to find candidate profiles. It never mutates the collection directly: it calls `propose_artist_link` or `propose_artist_add`, which render a confirmation card in the chat with the artist name and link(s). **Confirm** runs the normal `/api/artists` workflow (fetch releases, dedupe, note fill) and refreshes the artist/feed views; **Dismiss** changes nothing. The model is told never to claim an action is done before you confirm.
- **Proposing duplicate hides:** When asked to find possible duplicates (or after listing/running AI dedup suggestions), the assistant calls `propose_dedup_hide` for each plausible pair or pending suggestion. Each call renders a compact duplicate card in the chat with cover art and source/type/date/track count for both the copy to hide and the copy to keep, plus a green **Matched** chip listing the matching fields (title/date/type). Clicking either proposed copy's whole row jumps to the Feed filtered by that artist and title; the card itself only shows the confidence percentage on the **DUPLICATE?** badge and the Confirm hide / Dismiss actions. Hide direction is always computed by the app from the existing source priority (MusicBrainz > Apple Music > Bandcamp > SoundCloud; a restored copy is never hidden), not chosen by the model. **Confirm hide** re-validates the pair and hides the loser with `hidden_reason = 'dedup_ai'`; **Dismiss** leaves both rows visible. Nothing is auto-hidden, and the model cannot confirm or dismiss for you.
- **Setup:** Open **Settings -> AI assistant** and set a Base URL, Model and optional API key, then **Test connection**. The app calls `<base>/v1/chat/completions` (a `/v1` or full `/chat/completions` suffix is handled), so common local URLs work:
  - Ollama: `http://127.0.0.1:11434` (or `/v1`), e.g. `llama3.1:8b`
  - LM Studio: `http://127.0.0.1:1234/v1`
  - llama.cpp server: `http://127.0.0.1:8080/v1`

  Choose a model/server that supports OpenAI-style tool calling; models without tool support can still chat but cannot inspect your library data. Timeout defaults to 180 seconds and is clamped to 10-600 seconds.
- **Privacy:** Chat messages and the tool results needed to answer them (artist names, notes, release metadata) are sent to the Base URL you configure. With a local server, they stay on your computer. The optional API key is stored in plain text in the local SQLite settings table and sent only as a Bearer token to that Base URL; it is never logged, and `/api/assistant/status` does not return it.

## AI assistant and local models

The AI pieces are optional and ship disabled until configured. No new dependencies are required; the app uses the existing `httpx` client.

**Chat:** After saving Settings, open the Assistant panel. Suggested prompts cover recent-release summaries, finding possible duplicates (which renders confirmation cards), running a note backfill and reporting who is still missing, and checking for new releases. A tool-capable model calls the read tools/actions; while it works, the pending bubble shows the current step and tool calls as they happen, and the finished reply keeps a collapsed **Activity** block (expand to see each tool call, its arguments and a one-line result summary). No hidden reasoning text is displayed. If the model returns text without tool calls, you get a normal answer; if it fails, the request times out, or the model is cleared, the panel shows a plain error or a setup hint with an **Open Settings** button. Starting a job from chat also refreshes the artist/feed views once the tool call finishes.

**AI artist-note backfill:** Enable **Use AI to fill missing artist notes** in Settings -> AI assistant. When it is on, **Fill missing notes** consults the model only as the *last* provider, after MusicBrainz/Wikidata/Wikipedia identity data and Bandcamp/SoundCloud location+genre metadata have all come up empty. The prompt receives compact facts (MusicBrainz type, area/country, dates and top genres plus Bandcamp/SoundCloud location and genre fields) and, when available, the SoundCloud profile description as clearly labelled unverified base text - the model may keep identity facts from it but must drop promo/contact text. When **Web search** is enabled, it also gets a few public search snippets (titles and snippets, no URLs) labelled as untrusted; the prompt tells it to ignore results that don't clearly refer to the same artist, and the deterministic note providers never use web results. The reply must be one short plain line; promo/contact/link/generic/multi-line output is rejected, and the model is told to answer `SKIP` when facts are too thin. Reasoning models need a large enough token budget, so the note call allows up to 1024 completion tokens (with 80, hidden reasoning consumed the whole budget and every note came back empty). Accepted notes are stored with `note_source = 'llm'` (shown as **AI** in the note tooltip). Results (including rejections and `SKIP`) are cached by prompt version, Base URL, model and fact hash. The normal safety rules still win: only a blank note with no `note_source` is filled; manual notes, cleared manual notes and existing auto notes are never overwritten. Turning the toggle off or leaving the model unset makes the provider a no-op.

**AI dedup suggestions:** Enable **AI duplicate suggestions** in Settings -> Maintenance (the AI assistant above must be configured; the toggle alone never runs anything). **Run AI Dedup** is a manual background job - there is no scheduling. It groups the visible releases per artist, pairs up likely duplicates with local heuristics (normalized title similarity, release-date proximity, album/EP type family; capped at 10 pairs per artist and 50 pairs per run), then asks the model pair by pair whether the two rows are the same release. The model does not choose the survivor: the app always applies the fixed source priority (MusicBrainz > Apple Music > Bandcamp > SoundCloud; ties keep the earlier row), and if the priority loser is a copy the user restored (`dedup_ignored = 1`) the direction flips so the restored copy stays visible (both restored means no suggestion). Suggestions only ever *propose* hiding: each pending suggestion appears in Settings -> Maintenance with **Confirm hide** / **Dismiss** buttons, and can also be shown as a chat confirmation card via `propose_dedup_hide`. Confirming re-validates the pair, hides the losing copy with `hidden_reason = 'dedup_ai'` and records `duplicate_of` pointing at the keeper; if either row has since been hidden, untracked, or is no longer a plausible duplicate, the suggestion is marked stale and applying it is refused. Nothing is ever auto-hidden. Unhiding an AI-hidden release works like any other hide and marks the row user-preferred (`dedup_ignored = 1`), so AI dedup keeps it visible and won't propose hiding it again. In chat, the assistant can find deterministic candidate pairs among visible releases (`find_dedup_candidates`), list stored suggestions (`list_dedup_suggestions`), start the AI dedup job (`run_ai_dedup`, when enabled), and turn pairs/suggestions into `propose_dedup_hide` confirmation cards, but only the user can confirm or dismiss.

## Webhook notifications

The app can POST JSON to any HTTP endpoint you control - a Discord/Telegram relay, n8n, Home Assistant, or your own service. Everything is configured in **Settings -> Webhook**:

- **Webhook URL** - where events are delivered. Without a URL, no webhook is ever sent.
- **Secret** (optional) - sent as the `X-Webhook-Secret` header so the receiver can verify calls. It is stored locally, never logged, and the settings screen never prefills it.
- **Notify after scans** - when a scan finishes, a `new_releases` event carries the releases the scan newly surfaced (visible after dedup, still unseen). Delivery is fire-and-forget: a broken endpoint can never stall or fail the scan.
- **Release-day notifications** - a `release_day` event carries every visible release whose release date is today (UTC). The check runs at startup, after every scan, and once every 24 hours while the app is open. Each release is delivered at most once: rows are flagged only after a successful 2xx response, so a failed send retries on the next trigger.
- **Send test webhook** - posts a `test` event with a canned sample release so you can verify the endpoint and header without waiting for real data.

Every payload shares one envelope:

```json
{
  "event": "new_releases",
  "app": "music-release-tracker",
  "timestamp": "2026-12-23T23:00:00.123456+00:00",
  "total": 1,
  "releases": [
    {
      "release_id": 42,
      "artist": "2hollis",
      "title": "star",
      "release_type": "Album",
      "release_date": "2026-12-23",
      "source": "musicbrainz",
      "url": "https://musicbrainz.org/release-group/..."
    }
  ]
}
```

`url` is the stored release URL when present, otherwise the MusicBrainz release-group page for MusicBrainz releases, otherwise empty. Delivery is capped at three attempts with a 10-second timeout each; only 5xx responses and network errors are retried (backoff 1s, then 3s) - 3xx/4xx responses are logged as failures without retrying. All webhook outcomes are written to the Scan Logs; a broken endpoint can never break a scan or the app.

## Database

SQLite database (`music-release-tracker.db`) with five active tables. Older databases may also contain an unused legacy `release_artists` table.

| Table | Columns |
| --- | --- |
| `artists` | internal ID, `mbid`, `name`, `disambiguation`, `note_source` (`manual`/`mb`/`wikidata`/`wikipedia`/`bandcamp`/`soundcloud`/`itunes`/`llm`), `note_checked_at`, `itunes_artist_id`, `soundcloud_permalink`, `bandcamp_url`, `bandcamp_band_id`, `archived`, `favorite`, `added_at` |
| `releases` | internal ID, `mbid` (iTunes/Bandcamp/SoundCloud IDs also live here), artist ID, `source` (`musicbrainz`/`itunes`/`bandcamp`/`soundcloud`), `title`, `release_type`, `release_date`, `first_seen_at`, `notified`, `release_day_notified` (set to 1 after a successful release-day webhook delivery), `mb_url`, `itunes_collection_id`, `soundcloud_track_id`, `soundcloud_playlist_id`, `bandcamp_item_id`, `bandcamp_item_type`, `artwork_url`, `credits`, `track_titles`, `is_visible`, `hidden_reason`, `duplicate_of`, `dedup_ignored` |
| `meta` | key/value store for settings (keys prefixed with `setting_`) and internal state |
| `api_cache` | upstream response cache: `key` (`<kind>:<id>`), `value` (JSON), `fetched_at` |
| `dedup_suggestions` | AI dedup proposals: `id`, `artist_id`, `hide_release`, `keeper_release`, `confidence`, `reason`, `status` (`pending`/`confirmed`/`dismissed`/`stale`), `created_at`, `decided_at`. Unique per (artist, hide, keeper) pair, so re-running the job never duplicates a pending proposal. |

`init_db()` upgrades existing database files in place on startup: missing tables, columns and indexes are added automatically, and schema changes are additive, so old databases keep working without a migration step. Indexes cover artist lookups by source ID, visible/unseen feed queries, dedup's hidden-reason scans, and AI dedup suggestions by artist and status. In `releases`, `hidden_reason` records `manual`, `dedup_title`, `dedup_track` or `dedup_ai` (empty on legacy rows hidden before reasons existed. see [Hidden releases](#hidden-releases)); `duplicate_of` points at the surviving copy, the album/EP that owns the track, or the keeper copy a confirmed AI suggestion; and `dedup_ignored` marks a copy you explicitly restored, which dedup will leave visible.

Alongside the database snapshots, the tracked artist list is written to `BACKUP/music-release-tracker-artists-<timestamp>.json` before migrations run at startup and every 24 hours while the app stays open. These files use the same format as the Artists page export and can be imported directly; the latest 30 are kept.

Cover art for MusicBrainz releases is proxied through `/api/covers/{mbid}` and cached on disk in `.cache/covers/` (regenerable. safe to delete). Downloads go through `/api/artwork/download`, which maps the stored cover to the provider's larger variants and only fetches from that provider's artwork CDN. The feed loads one page at a time and appends more as you scroll. Tracklists, streaming links, and an artist's MusicBrainz links are cached in `api_cache` (TTLs in `cache.py`; entries untouched for 90 days are pruned at startup).

## Known Issues

- **Musicbrainz slowness:** The update run is qutie slow due to global rate limiting of Musicbrainz, not per-cleint limiting which we give enough cooldown for. Musicbrainz is currently overwhelmed.
- **iTunes quirks:** iTunes provides no release type (everything is `collectionType=Album`), so suffix-based classification is used. Fixing this properly would require the modern Apple Music API key. The free Search/Lookup API is also capped at 200 collections per lookup and ~20 calls/min; the app detects a full lookup and adds one Search query for that artist, but extremely large catalogs may still be incomplete. Some releases only surface via UPC lookup. iTunes also exposes no follower counts, so search rows show album counts instead to help tell same-name artists apart.
- **Bandcamp quirks:** Bandcamp has no official public search API; the app uses the autocomplete endpoint behind its site search, so results are best-effort and capped at roughly 50 bands. Custom-domain Bandcamp stores cannot be resolved automatically; pasting an `artist.bandcamp.com` URL (or using a MusicBrainz URL relationship) is the exact way to link one. Bandcamp has no EP type; album items are classified as albums unless the title marks itself as an EP, and track items are treated as singles.
- **Near-duplicate titles:** Deduplication can still miss releases whose titles differ in ways no rule covers. Fully censored words (`****`) cannot be mapped to anything, by design.
- **MusicBrainz credits:** The scan works at the *release group* level (individual releases are only fetched on demand for tracklists/streaming links), so credited artists don't appear during a release-group scan; those credits require a secondary, release-level scan.

### Telegram (removed)

Telegram support was dropped during a significant rewrite. Feel free to build your own Telegram/Discord/etc. integrations on top - or use the built-in [webhook notifications](#webhook-notifications), which can push new releases and release-day announcements to any endpoint you control without custom code.

## Tech Stack

| Layer | Tech |
| --- | --- |
| Backend | Python, FastAPI, SQLite |
| Frontend | Vanilla HTML/CSS/JS (built-in and custom themes) |
| Data sources | [MusicBrainz API](https://musicbrainz.org/doc/MusicBrainz_API), [iTunes Search API](https://developer.apple.com/library/archive/documentation/AudioVideo/Conceptual/iTuneSearchAPI), [Bandcamp search/mobile API](https://bandcamp.com), [SoundCloud V2 API](https://soundcloud.com), no API keys required |

## Requirements

- Python 3.8+
- Internet connection (for MusicBrainz / iTunes / Bandcamp / SoundCloud APIs)
- Optional: a local (or hosted) OpenAI-compatible chat-completions server for the AI assistant, AI artist-note backfill and AI dedup suggestions

The original launcher installs dependencies automatically into its dedicated `.venv-run/` environment from [`requirements.txt`](requirements.txt). If you use uv, the project environment is kept separately in `.venv/`:

```
uv sync
uv run music-release-tracker
```

Do not point `run.py` at uv's `.venv`; the two launch methods intentionally use separate environments.

## Acknowledgements

Icons by [thesvg.org](https://thesvg.org), [simpleicons.org](https://simpleicons.org), and [tabler.io](https://tabler.io).

## Disclosure on LLM Use

- The original release by Katemptiness was co-authored with Claude.
- This fork contains bugfixes and feature additions assisted by Qwen3.6 & Qwen3.8
