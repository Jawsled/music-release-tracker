// --- Feed Tab ---
const ALL_RELEASE_TYPES = ["Album", "EP", "Single", "Other"];
// Calendar (.ics subscribe / per-release download / reminders) is parked:
// the backend and UI code are kept but every entry point is hidden while this
// is false. Flip to true to restore the feature without code changes.
const CALENDAR_ENABLED = false;
let activeArtistFilterId = "";   // selected artist ID (empty = all)
let activeTypeFilters = [...ALL_RELEASE_TYPES];  // multi-select release types (empty = all)
let activeFeedQuery = "";        // free-text search (title or artist)
let activeWhenFilter = "";       // "" | "upcoming" | "month"
let activeSort = "date";         // "date" | "recent" | "artist"
let activeSourceFilter = "";     // "" | "musicbrainz" | "itunes" | "bandcamp" | "soundcloud" | "deezer"
const ALL_SOURCES = ["musicbrainz", "itunes", "bandcamp", "soundcloud", "deezer"];
const filterUnseen = document.getElementById("filter-unseen");
const releaseList = document.getElementById("release-list");
const unseenBadge = document.getElementById("unseen-badge");
const artistDropdownMenu = document.getElementById("artist-dropdown-menu");
const artistDropdownList = document.getElementById("artist-dropdown-list");
const artistFilterSearch = document.getElementById("artist-filter-search");
const filterArtistBtn = document.getElementById("filter-artist-btn");
const feedSearchInput = document.getElementById("feed-search-input");
const feedSearchClear = document.getElementById("feed-search-clear");
const feedSortSelect = document.getElementById("feed-sort");
const feedSourceSelect = document.getElementById("feed-source-filter");

filterUnseen.addEventListener("change", () => {
  updateResetFiltersBtn();
  applyFeedFilterChange();
});

let _feedSearchDebounce = null;
if (feedSearchInput) {
  feedSearchInput.addEventListener("input", () => {
    activeFeedQuery = feedSearchInput.value.trim();
    if (feedSearchClear) feedSearchClear.classList.toggle("hidden", !feedSearchInput.value);
    updateResetFiltersBtn();
    clearTimeout(_feedSearchDebounce);
    _feedSearchDebounce = setTimeout(() => applyFeedFilterChange(), 250);
  });
  feedSearchInput.addEventListener("keydown", e => {
    if (e.key === "Enter") {
      e.preventDefault();
      clearTimeout(_feedSearchDebounce);
      applyFeedFilterChange();
    }
  });
}
if (feedSortSelect) {
  feedSortSelect.addEventListener("change", () => {
    activeSort = ["date", "recent", "artist"].includes(feedSortSelect.value)
      ? feedSortSelect.value
      : "date";
    updateResetFiltersBtn();
    applyFeedFilterChange();
  });
}
if (feedSourceSelect) {
  feedSourceSelect.addEventListener("change", () => {
    activeSourceFilter = ALL_SOURCES.includes(feedSourceSelect.value)
      ? feedSourceSelect.value
      : "";
    updateResetFiltersBtn();
    applyFeedFilterChange();
  });
}

// --- Feed filter persistence ---
// Filters survive a reload (same localStorage pattern as the search-source and
// chime preferences). State is written from loadReleases(), the single funnel
// every filter change goes through, and restored once before the first load.
// The URL is the live source of truth (see applyFeedFiltersFromParams); it is
// synced on every filter change so browser Back/Forward walks the history.
const FEED_FILTERS_KEY = "mrt_feed_filters";

function saveFeedFilters() {
  try {
    let artistName = "";
    if (activeArtistFilterId === "favorites") {
      artistName = "Favourites";
    } else if (activeArtistFilterId) {
      artistName = _getArtistName(activeArtistFilterId) || "";
      if (!artistName) {
        const prev = JSON.parse(localStorage.getItem(FEED_FILTERS_KEY) || "null");
        if (prev && String(prev.artistId) === String(activeArtistFilterId)) {
          artistName = prev.artistName || "";
        }
      }
    }
    const hiddenEl = document.getElementById("filter-hidden");
    localStorage.setItem(FEED_FILTERS_KEY, JSON.stringify({
      artistId: activeArtistFilterId || "",
      artistName,
      types: activeTypeFilters,
      unseen: !!filterUnseen.checked,
      hidden: !!(hiddenEl && hiddenEl.checked),
      q: activeFeedQuery,
      when: activeWhenFilter,
      source: activeSourceFilter,
      sort: activeSort,
    }));
  } catch { /* storage unavailable - filters just won't persist */ }
  _syncFeedNavLink();
  _updateCalendarLink();
}

function restoreFeedFilters() {
  let saved;
  try { saved = JSON.parse(localStorage.getItem(FEED_FILTERS_KEY) || "null"); }
  catch { return; }
  if (!saved || typeof saved !== "object") return;

  if (Array.isArray(saved.types)) {
    activeTypeFilters = [...new Set(saved.types.filter(t => ALL_RELEASE_TYPES.includes(t)))];
  }
  const hiddenEl = document.getElementById("filter-hidden");
  if (hiddenEl) hiddenEl.checked = !!saved.hidden;
  filterUnseen.checked = !!saved.unseen;
  activeSourceFilter = ALL_SOURCES.includes(saved.source) ? saved.source : "";
  activeFeedQuery = typeof saved.q === "string" ? saved.q.slice(0, 120) : "";
  activeWhenFilter = saved.when === "upcoming" || saved.when === "month" ? saved.when : "";
  activeSort = ["date", "recent", "artist"].includes(saved.sort) ? saved.sort : "date";

  if (saved.artistId) {
    activeArtistFilterId = String(saved.artistId);
    filterArtistBtn.textContent = saved.artistName || "All Artists";
    filterArtistBtn.title = saved.artistName || "";
    filterArtistBtn.dataset.artistId = activeArtistFilterId;
  }

  document.querySelectorAll(".type-chips .chip").forEach(c => {
    const on = activeTypeFilters.includes(c.dataset.type);
    c.classList.toggle("active", on);
    c.setAttribute("aria-pressed", on ? "true" : "false");
  });
  _syncFeedControls(true);
  _syncFeedNavLink();
}

// Startup landing preference: when the setting is "favorites" and neither a
// saved filter nor a URL artist param picked one, start on Favourites.
async function applyStartupArtistFilter() {
  if (activeArtistFilterId) return;
  if (/[?&]artist=/.test(window.location.hash || "")) return;
  try {
    const settings = await api("/api/settings");
    if (settings.startup_artist_filter === "favorites") {
      activeArtistFilterId = "favorites";
      filterArtistBtn.textContent = "Favourites";
      filterArtistBtn.title = "Favourites";
      filterArtistBtn.dataset.artistId = "favorites";
      _updateCheckBtn();
      updateResetFiltersBtn();
    }
  } catch { /* settings unavailable — start on All Artists */ }
}

// --- Feed filters <-> URL ---
// The current filter state as a hash, e.g. "#/feed?artist=5&type=Album&unseen=1".
// Default values are omitted so the plain feed stays at "#/feed".
function feedFilterHash() {
  const params = new URLSearchParams();
  if (activeArtistFilterId) params.set("artist", activeArtistFilterId);
  if (activeTypeFilters.length > 0 && activeTypeFilters.length < ALL_RELEASE_TYPES.length) {
    params.set("type", activeTypeFilters.join(","));
  }
  if (filterUnseen.checked) params.set("unseen", "1");
  const hiddenEl = document.getElementById("filter-hidden");
  if (hiddenEl && hiddenEl.checked) params.set("hidden", "1");
  if (activeSourceFilter) params.set("source", activeSourceFilter);
  if (activeFeedQuery) params.set("q", activeFeedQuery);
  if (activeWhenFilter) params.set("when", activeWhenFilter);
  if (activeSort !== "date") params.set("sort", activeSort);
  const qs = params.toString();
  return `#/feed${qs ? `?${qs}` : ""}`;
}

// Keep the Feed tab link pointing at the active filter state, so switching tabs
// and coming back does not silently drop the filters.
function _syncFeedNavLink() {
  const link = document.querySelector('.nav-link[data-route="feed"]');
  if (link) link.setAttribute("href", feedFilterHash());
}

// Apply filter state carried by the URL. Called by the router on load and on
// every hashchange, so browser Back/Forward restores the same filters.
function applyFeedFiltersFromParams(params) {
  const nextArtistId = params.get("artist") || "";
  if (nextArtistId !== activeArtistFilterId) {
    filterArtistBtn.dataset.artistId = "";
  }
  activeArtistFilterId = nextArtistId;

  const typeParam = params.get("type");
  activeTypeFilters = typeParam
    ? [...new Set(typeParam.split(",").filter(t => ALL_RELEASE_TYPES.includes(t)))]
    : [...ALL_RELEASE_TYPES];

  filterUnseen.checked = params.get("unseen") === "1";
  const hiddenEl = document.getElementById("filter-hidden");
  const hiddenOn = params.get("hidden") === "1";
  if (hiddenEl) hiddenEl.checked = hiddenOn;
  const sourceParam = (params.get("source") || "").toLowerCase();
  activeSourceFilter = ALL_SOURCES.includes(sourceParam) ? sourceParam : "";
  activeFeedQuery = (params.get("q") || "").trim().slice(0, 120);
  const whenParam = params.get("when");
  activeWhenFilter = whenParam === "upcoming" || whenParam === "month" ? whenParam : "";
  const sortParam = params.get("sort");
  activeSort = ["date", "recent", "artist"].includes(sortParam) ? sortParam : "date";
  _syncFeedControls(false);

  document.querySelectorAll(".type-chips .chip").forEach(c => {
    const on = activeTypeFilters.includes(c.dataset.type);
    c.classList.toggle("active", on);
    c.setAttribute("aria-pressed", on ? "true" : "false");
  });

  if (!activeArtistFilterId) {
    filterArtistBtn.textContent = "All Artists";
    filterArtistBtn.title = "";
  } else if (activeArtistFilterId === "favorites") {
    filterArtistBtn.textContent = "Favourites";
    filterArtistBtn.title = "Favourites";
  } else {
    const name = _getArtistName(activeArtistFilterId);
    if (name) {
      filterArtistBtn.textContent = name;
      filterArtistBtn.title = name;
    } else if (filterArtistBtn.dataset.artistId !== activeArtistFilterId) {
      // Name unknown yet (cache still loading); _refreshArtistsCache fixes it.
      filterArtistBtn.textContent = "All Artists";
      filterArtistBtn.title = "";
    }
  }
  filterArtistBtn.dataset.artistId = activeArtistFilterId;

  _updateCheckBtn();
  updateResetFiltersBtn();
}

// Keep the search input, chips, sort select and calendar link in sync with
// filter state (whether it came from the URL, saved filters or a reset).
function _syncFeedControls(forceSearch = false) {
  if (feedSearchInput && (forceSearch || document.activeElement !== feedSearchInput || feedSearchInput.value.trim() !== activeFeedQuery)) {
    feedSearchInput.value = activeFeedQuery;
  }
  if (feedSearchClear) {
    feedSearchClear.classList.toggle("hidden", !(feedSearchInput && feedSearchInput.value));
  }
  if (feedSortSelect) feedSortSelect.value = activeSort;
  if (feedSourceSelect) feedSourceSelect.value = activeSourceFilter;
  document.querySelectorAll(".date-chips .chip").forEach(c => {
    const on = c.dataset.when === activeWhenFilter;
    c.classList.toggle("active", on);
    c.setAttribute("aria-pressed", on ? "true" : "false");
  });
  _updateCalendarLink();
  _renderActiveFilterChips();
}

// Push the current filter state to the URL after a user action. When the feed
// is visible this adds a history entry; the resulting hashchange re-applies the
// filters and reloads. Called by every control that changes a filter.
function applyFeedFilterChange({ navigate = true } = {}) {
  // Any immediate control change supersedes a pending debounced search.
  if (_feedSearchDebounce) {
    clearTimeout(_feedSearchDebounce);
    _feedSearchDebounce = null;
  }
  if (!ALL_SOURCES.includes(activeSourceFilter)) activeSourceFilter = "";
  updateResetFiltersBtn();
  const hash = feedFilterHash();
  const onFeed = parseHash().route === "feed";
  _syncFeedNavLink();
  if (!onFeed && !navigate) return;
  if (location.hash !== hash) {
    location.hash = hash;
  } else if (onFeed) {
    loadReleases();
  }
}

// Jump from an assistant duplicate proposal (or any other surface) to the
// Feed filtered to one artist and title. Other filters are reset so the
// matching copies cannot be hidden by an active source/type/hidden filter.
function jumpToFeedReleases({ artistId = "", title = "", artistName = "" } = {}) {
  const id = String(artistId || "").trim();
  const query = String(title || "").replace(/\s+/g, " ").trim().slice(0, 120);
  activeArtistFilterId = id;
  activeFeedQuery = query;
  activeTypeFilters = [...ALL_RELEASE_TYPES];
  filterUnseen.checked = false;
  const hiddenEl = document.getElementById("filter-hidden");
  if (hiddenEl) hiddenEl.checked = false;
  activeSourceFilter = "";
  activeWhenFilter = "";
  activeSort = "date";
  if (id && artistName) {
    filterArtistBtn.textContent = artistName;
    filterArtistBtn.title = artistName;
  }
  filterArtistBtn.dataset.artistId = id;
  applyFeedFiltersFromParams(new URLSearchParams(
    Object.entries({ artist: id, q: query }).filter(([, v]) => v)
  ));
  applyFeedFilterChange();
  const feedTop = document.getElementById("tab-feed");
  if (feedTop && typeof feedTop.scrollIntoView === "function") {
    feedTop.scrollIntoView({ block: "start" });
  }
}

// --- Artist Dropdown Logic ---
// Synchronous cache of artists for button text updates
let _artistsCache = [];

function _getArtistName(id) {
  const a = _artistsCache.find(x => String(x.id) === String(id));
  return a ? a.name : null;
}

function _artistFilterLabel(id) {
  if (!id) return "All Artists";
  if (id === "favorites") return "Favourites";
  return _getArtistName(id) || "All Artists";
}

function _updateCheckBtn() {
  if (!scanRunning) {
    if (activeArtistFilterId === "favorites") {
      checkBtn.textContent = "Check Favourites";
    } else if (activeArtistFilterId) {
      const name = _getArtistName(activeArtistFilterId);
      checkBtn.textContent = name ? `Check ${name}` : "Check All Artists";
    } else {
      checkBtn.textContent = "Check All Artists";
    }
  }
}

// Refresh the artists cache
async function _refreshArtistsCache() {
  try {
    _artistsCache = await api("/api/artists");
    // A restored/selected artist filter must point at a real artist. Refresh
    // its label once names are known, and drop it if that artist was untracked
    // in another tab or a previous session.
    if (activeArtistFilterId && activeArtistFilterId !== "favorites") {
      const match = _artistsCache.find(a => String(a.id) === String(activeArtistFilterId));
      if (match) {
        filterArtistBtn.textContent = match.name;
        filterArtistBtn.title = match.name;
        filterArtistBtn.dataset.artistId = activeArtistFilterId;
        _renderActiveFilterChips();
      } else if (_artistsCache.length) {
        activeArtistFilterId = "";
        filterArtistBtn.dataset.artistId = "";
        filterArtistBtn.textContent = "All Artists";
        filterArtistBtn.title = "";
        updateResetFiltersBtn();
        saveFeedFilters();
        // The stale filter was hiding the real feed; sync the URL without
        // yanking the user off the Artists tab if that is where they are.
        applyFeedFilterChange({ navigate: false });
      }
    }
    _updateCheckBtn();
  } catch {
    // silent fail
  }
}

// Refresh cache periodically and after mutations (skip when tab hidden)
_refreshArtistsCache();
setInterval(() => { if (!document.hidden) _refreshArtistsCache(); }, 15000);

// --- Delegated event handling ---
// Generated markup used to embed JavaScript — and sometimes whole JSON
// snapshots — inside inline onclick="..." attributes. That is fragile (a quote
// or newline in a title/name could break out of the attribute) and pushes
// strings through the HTML parser. Instead, dynamic controls now declare what
// they do with data-action + data-* params, and a single document-level
// listener dispatches to the matching handler. Row objects that don't fit in
// attributes (search results) live in _rowData and are referenced by a key.
function dataAttrs(attrs) {
  let out = "";
  for (const key of Object.keys(attrs)) {
    const value = attrs[key];
    if (value === undefined || value === null) continue;
    out += ` data-${key}="${esc(value)}"`;
  }
  return out;
}

const _rowData = new Map();
let _rowDataSeq = 0;
// Objects already registered keep their key across re-renders (e.g. "Show
// more"), so the map can no longer grow once per render. Each new search
// starts from a clean slate.
let _rowKeys = new WeakMap();
function registerRow(obj) {
  let key = _rowKeys.get(obj);
  if (key) return key;
  key = `r${++_rowDataSeq}`;
  _rowKeys.set(obj, key);
  _rowData.set(key, obj);
  return key;
}
function resetRowData() {
  _rowData.clear();
  _rowKeys = new WeakMap();
}

const ACTIONS = {
  "select-artist": el => selectArtist(el.dataset.id, el.dataset.name),
  "select-tracked-artist": el => selectTrackedArtist(el.dataset.id),
  "goto-artists": () => { location.hash = "#/artists"; },
  "show-all-releases": () => {
    filterUnseen.checked = false;
    updateResetFiltersBtn();
    applyFeedFilterChange();
  },
  "jump-to-today": () => _jumpToToday(),
  "reset-filters": () => resetFilters(),
  "toggle-when": el => toggleWhen(el),
  "clear-feed-search": () => clearFeedSearch(),
  "remove-filter": el => removeActiveFilter(el.dataset.filter || ""),
  "toggle-feed-filters": () => toggleFeedFilters(),
  "close-feed-filters": () => closeFeedFilters({ restoreFocus: true }),
  "open-calendar-modal": el => { if (CALENDAR_ENABLED && typeof openCalendarModal === "function") openCalendarModal(el); },
  "close-calendar-modal": () => { if (typeof closeCalendarModal === "function") closeCalendarModal(); },
  "retry-load-releases": () => loadReleases(),
  "show-scan-progress": () => showScanProgress(),
  "toggle-tracklist": el => toggleTracklist(el),
  "toggle-streaming": el => toggleStreaming(el),
  "open-artwork-download": el => openArtworkDownload(el),
  "open-mb-submit": el => openMusicBrainzSubmit(el),
  "hide-release": el => hideRelease(Number(el.dataset.id), el),
  "unhide-release": el => unhideRelease(Number(el.dataset.id), el),
  "mark-seen": el => markSeen(Number(el.dataset.id), el),
  "retry-tracklist": el => {
    const item = el.closest(".release-item");
    if (!item) return;
    delete tracklistCache[releaseCacheKey(item)];
    delete tracklistSourceCache[releaseCacheKey(item)];
    const section = item.querySelector(".tracklist-section");
    if (section) {
      section.classList.remove("expanded");
      setCardExpanded(item, "track", false);
    }
    toggleTracklist(item.querySelector(".release-card"));
  },
  "copy-tracklist": el => copyTracklist(el.dataset.mbid, el),
  "toggle-mb-links": el => toggleMbArtistLinks(el.dataset.mbid, el),
  "check-artist": el => checkSingleArtist(Number(el.dataset.id)),
  "edit-disambiguation": el => editDisambiguation(Number(el.dataset.id), el),
  "confirm-remove": el => confirmRemoveArtist(Number(el.dataset.id), el),
  "toggle-archive": el => requestArchiveArtist(Number(el.dataset.id), el.dataset.archived === "1", el),
  "toggle-favorite": el => requestFavoriteArtist(Number(el.dataset.id), el.dataset.favorite === "1", el),
  "confirm-unlink": el => confirmUnlinkArtist(Number(el.dataset.id), el.dataset.source, el),
  "do-remove-artist": el => doRemoveArtist(Number(el.dataset.id)),
  "do-unlink-artist": el => doUnlinkArtist(Number(el.dataset.id), el.dataset.source),
  "load-artists": () => loadArtists(),
  "save-disambiguation": el => saveDisambiguation(Number(el.dataset.id)),
  "toggle-artist-menu": el => toggleArtistMenu(el),
  "open-link-source": el => openLinkSourceModal(Number(el.dataset.id), el.dataset.name, el.dataset.source),
  "add-artist": el => addArtist(_rowData.get(el.dataset.key), el),
  "link-source": el => linkSource(_rowData.get(el.dataset.key), el),
  "jump-to-artist": el => jumpToArtistFromSummary(el.dataset.artist),
  "remove-dedup-rule": el => removeDedupRule(Number(el.dataset.index)),
  "remove-explicit-map": el => removeExplicitMapRule(Number(el.dataset.index)),
  "move-source-priority": el => moveSourcePriority(Number(el.dataset.index), Number(el.dataset.dir)),
  "reset-source-priority": () => resetSourcePriority(),
  "search-link-source": () => searchLinkSource(),

  // Static UI from templates/index.html
  "close-side-panels": () => closeSidePanels(),
  "clear-logs": () => clearLogs(),
  "toggle-logs-panel": () => toggleLogsPanel(),
  "set-log-level": el => setLogLevel(el),
  "toggle-settings-panel": () => toggleSettingsPanel(),
  "toggle-assistant-panel": () => toggleAssistantPanel(),
  "clear-assistant-chat": () => clearAssistantChat(),
  "assistant-open-settings": () => openAssistantSettings(),
  "assistant-suggestion": el => useAssistantSuggestion(el.dataset.prompt || ""),
  "test-assistant-connection": () => testAssistantConnection(),
  "run-dedup": () => runDedup(),
  "run-ai-dedup": () => runAiDedup(),
  "test-webhook": () => testWebhook(),
  "add-dedup-rule": () => addDedupRule(),
  "add-explicit-map-rule": () => addExplicitMapRule(),
  "toggle-artist-dropdown": () => toggleArtistDropdown(),
  "toggle-type": el => toggleType(el),
  "close-check-popup": () => closeCheckPopup(),
  "toggle-check-history": () => toggleCheckHistory(),
  "close-check-history": () => closeCheckHistory(),
  "toggle-pause-check": () => togglePauseCheck(),
  "retry-failed": () => retryFailed(),
  "view-new-results": () => viewNewResults(),
  "toggle-search-source-menu": () => toggleSearchSourceMenu(),
  "toggle-tracked-dropdown": () => toggleTrackedDropdown(),
  "backfill-artist-sources": () => backfillArtistSources(),
  "backfill-artist-notes": () => backfillArtistNotes(),
  "export-artists": () => exportArtists(),
  "close-link-source-modal": () => closeLinkSourceModal(),
};

// Change/input handlers for static controls (checkboxes, text inputs).
const CHANGE_ACTIONS = {
  "save-settings": () => saveSettings(true),
  "load-releases": () => applyFeedFilterChange(),
  "update-search-sources": () => updateSearchSources(),
};
const INPUT_ACTIONS = {
  "load-logs": () => loadLogs(),
  "filter-artist-list": () => filterArtistList(),
  "filter-tracked-list": () => filterTrackedList(),
};

document.addEventListener("click", e => {
  // Plain navigation links (artist / source / view URLs) keep their default
  // behaviour and must not also trigger a surrounding card action.
  const link = e.target.closest("a[href]");
  if (link && !link.hasAttribute("data-action")) return;
  // Only the innermost action fires, so a button inside a card never also
  // toggles the card.
  const el = e.target.closest("[data-action]");
  if (!el) {
    // Pointer convenience only: clicking empty space on an expandable card
    // toggles its tracklist. Keyboard/screen-reader users use the explicit
    // Tracklist/Stream buttons instead — the card itself is not interactive.
    const card = e.target.closest(".release-card.expandable");
    if (card && !e.target.closest("a, button, input, select, textarea")) {
      toggleTracklist(card);
    }
    return;
  }
  const action = ACTIONS[el.dataset.action];
  if (action) action(el, e);
});

document.addEventListener("change", e => {
  const el = e.target.closest("[data-change-action]");
  if (!el) return;
  const action = CHANGE_ACTIONS[el.dataset.changeAction];
  if (action) action(el, e);
});

document.addEventListener("input", e => {
  const el = e.target.closest("[data-input-action]");
  if (!el) return;
  const action = INPUT_ACTIONS[el.dataset.inputAction];
  if (action) action(el, e);
});

// <img> error fallbacks. `error` does not bubble, so this runs in the capture
// phase. data-cover-fallback carries the initials to swap in; data-hide-on-error
// just hides the broken image. Replaces the old inline onerror="..." handlers.
document.addEventListener("error", e => {
  const img = e.target;
  if (!img || img.tagName !== "IMG") return;
  if (img.hasAttribute("data-hide-on-error")) {
    img.style.display = "none";
    return;
  }
  const initials = img.getAttribute("data-cover-fallback");
  if (initials != null) {
    if (img.getAttribute("data-mb-cover") === "1") {
      // MusicBrainz has no CAA cover for this release group: reveal the
      // "Add cover art" suggestion and, when a local duplicate already has
      // artwork, show that instead before falling back to initials.
      const item = img.closest(".release-item");
      const suggestion = item ? item.querySelector(".cover-art-suggest") : null;
      if (suggestion) suggestion.classList.remove("hidden");
      const duplicateSrc = img.getAttribute("data-fallback-src") || "";
      if (duplicateSrc && img.dataset.fallbackTried !== "1") {
        img.dataset.fallbackTried = "1";
        img.src = duplicateSrc;
        const coverBtn = img.closest(".release-cover-btn");
        if (coverBtn) {
          coverBtn.dataset.source = img.getAttribute("data-fallback-source") || "";
          coverBtn.dataset.mbid = img.getAttribute("data-fallback-mbid") || "";
          coverBtn.dataset.artworkUrl = duplicateSrc;
          coverBtn.dataset.coverSrc = duplicateSrc;
          const artist = img.getAttribute("data-fallback-artist");
          const title = img.getAttribute("data-fallback-title");
          if (artist) coverBtn.dataset.artist = artist;
          if (title) coverBtn.dataset.title = title;
        }
        return;
      }
    }
    const fallback = document.createElement("div");
    fallback.className = "cover-fallback";
    fallback.setAttribute("aria-hidden", "true");
    fallback.textContent = initials;
    // A cover that failed to load has nothing to download, so drop the whole
    // button instead of leaving an initials tile that opens the dialog.
    const coverBtn = img.closest(".release-cover-btn");
    if (coverBtn) coverBtn.replaceWith(fallback);
    else img.replaceWith(fallback);
  }
}, true);

// --- Toast helper ---
function showToast(message, actionLabel, actionFn, timeout = 5000) {
  const container = document.getElementById("toast-container");
  if (!container) return;
  // Only one cue for a completed outcome; initial loading hints (undefined)
  // and informational messages stay quiet. The scan has its own completion cue.
  const text = String(message || "");
  const blocked = /\b(?:configure|not configured|not available|not supported|disabled|blocked|unavailable)\b/i.test(text);
  const outcome = /\bpartly\b/i.test(text) || blocked ? "warning"
    : /\b(?:could not|couldn't|cannot|can't|failed)\b/i.test(text) ? "error"
    : /\b(?:already tracked|already linked|copied|downloaded|saved|restored|added|linked|exported|connected|cleared|undone)\b/i.test(text) ? "success"
    : /\b(?:stopped|wait for|enter a|select an|no .*found|no response)\b/i.test(text) ? "warning" : undefined;
  if (outcome && typeof pulseInterfaceSound === "function") pulseInterfaceSound(outcome, outcome === "success" ? "subtle" : "normal");
  const el = document.createElement("div");
  el.className = "toast";
  const dismiss = () => {
    if (!el.isConnected || el.classList.contains("toast-leaving")) return;
    el.classList.add("toast-leaving");
    setTimeout(() => el.remove(), 180);
  };
  const msg = document.createElement("span");
  msg.textContent = message;
  el.appendChild(msg);
  if (actionLabel && actionFn) {
    const btn = document.createElement("button");
    btn.textContent = actionLabel;
    btn.onclick = () => { actionFn(); dismiss(); };
    el.appendChild(btn);
  }
  container.appendChild(el);
  setTimeout(dismiss, timeout);
}

function toggleArtistDropdown() {
  const hidden = artistDropdownMenu.classList.contains("hidden");
  if (hidden) {
    renderArtistDropdown();
    artistDropdownMenu.classList.remove("hidden");
    if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("open", "normal");
    filterArtistBtn.setAttribute("aria-expanded", "true");
    artistFilterSearch.value = "";
    artistFilterSearch.focus();
    filterArtistBtn.style.borderColor = "var(--accent)";
  } else {
    closeArtistDropdown();
  }
}

function closeArtistDropdown() {
  const wasOpen = !artistDropdownMenu.classList.contains("hidden");
  artistDropdownMenu.classList.add("hidden");
  if (wasOpen && typeof pulseInterfaceSound === "function") pulseInterfaceSound("close");
  filterArtistBtn.setAttribute("aria-expanded", "false");
  filterArtistBtn.style.borderColor = "";
  _dropdownFocusIdx = -1;
  _updateDropdownActiveDescendant(artistDropdownList, artistFilterSearch, _dropdownFocusIdx, "artist-dropdown-option");
}

// Close dropdown when clicking outside / Esc
document.addEventListener("click", e => {
  const wrapper = document.getElementById("artist-filter-wrapper");
  if (wrapper && !wrapper.contains(e.target)) closeArtistDropdown();
  const trackedWrapper = document.getElementById("tracked-filter-wrapper");
  if (trackedWrapper && !trackedWrapper.contains(e.target)) closeTrackedDropdown();
});
document.addEventListener("keydown", e => {
  if (e.key === "Escape") {
    if (!artistDropdownMenu.classList.contains("hidden")) closeArtistDropdown();
    if (typeof trackedDropdownMenu !== "undefined" && trackedDropdownMenu && !trackedDropdownMenu.classList.contains("hidden")) closeTrackedDropdown();
    if (typeof linkSourceModal !== "undefined" && !linkSourceModal.classList.contains("hidden")) closeLinkSourceModal();
    if (!checkPopup.classList.contains("hidden")) closeCheckPopup();
    if (_isFeedFilterSheetOpen()) closeFeedFilters({ restoreFocus: true });
    if (!logsPanel.classList.contains("hidden") || !settingsPanel.classList.contains("hidden") || !assistantPanel.classList.contains("hidden")) closeSidePanels();
    const srcMenu = document.getElementById("search-source-menu");
    if (srcMenu && !srcMenu.classList.contains("hidden")) closeSearchSourceMenu();
  }
  if (!artistDropdownMenu.classList.contains("hidden") && ["ArrowDown", "ArrowUp", "Enter"].includes(e.key)) {
    handleDropdownKey(e);
  }
  if (typeof trackedDropdownMenu !== "undefined" && trackedDropdownMenu && !trackedDropdownMenu.classList.contains("hidden") && ["ArrowDown", "ArrowUp", "Enter"].includes(e.key)) {
    handleTrackedDropdownKey(e);
  }
});

let _dropdownFocusIdx = -1;
let _dropdownItems = []; // {id, name}
let _filterDebounce = null;

function _dropdownOptionHtml(prefix, action, idx, id, selectedId, focusIdx, content, title = "") {
  const selected = String(id) === String(selectedId || "");
  const activeClass = idx === focusIdx ? " active" : "";
  const titleAttr = title ? ` title="${esc(title)}"` : "";
  return `<div class="dropdown-item${activeClass}" id="${prefix}-${idx}" role="option" aria-selected="${selected}" data-idx="${idx}"${dataAttrs({ action, id })}${titleAttr}>${content}</div>`;
}

function _updateDropdownActiveDescendant(list, input, focusIdx, prefix) {
  const option = focusIdx >= 0 ? list.querySelector(`#${prefix}-${focusIdx}`) : null;
  if (option) {
    list.setAttribute("aria-activedescendant", option.id);
    input.setAttribute("aria-activedescendant", option.id);
  } else {
    list.removeAttribute("aria-activedescendant");
    input.removeAttribute("aria-activedescendant");
  }
}

function renderArtistDropdown() {
  // Use local cache (already refreshed periodically) — no fetch per keystroke
  const q = artistFilterSearch.value.trim().toLowerCase();
  const data = _artistsCache || [];
  const filtered = q ? data.filter(a => a.name.toLowerCase().includes(q)) : data;

  _dropdownItems = [{ id: "", name: "All Artists" }, { id: "favorites", name: "Favourites" }, ...filtered.map(a => ({ id: String(a.id), name: a.name }))];
  _dropdownFocusIdx = _dropdownItems.findIndex(x => x.id === (activeArtistFilterId || ""));
  if (_dropdownFocusIdx < 0) _dropdownFocusIdx = 0;

  const countEl = document.getElementById("artist-dropdown-count");
  if (countEl) countEl.textContent = filtered.length ? `${filtered.length} of ${data.length}` : (data.length ? "No matches" : "No artists tracked");

  let html = _dropdownOptionHtml("artist-dropdown-option", "select-artist", 0, "", activeArtistFilterId, _dropdownFocusIdx, "<em>All Artists</em>");
  html += _dropdownOptionHtml("artist-dropdown-option", "select-artist", 1, "favorites", activeArtistFilterId, _dropdownFocusIdx, "★ Favourites", "Favourites");
  filtered.forEach((a, i) => {
    html += _dropdownOptionHtml("artist-dropdown-option", "select-artist", i + 2, String(a.id), activeArtistFilterId, _dropdownFocusIdx, esc(a.name), a.name);
  });
  artistDropdownList.innerHTML = html || '<p class="status-msg">No artists tracked yet.</p>';
  _updateDropdownActiveDescendant(artistDropdownList, artistFilterSearch, _dropdownFocusIdx, "artist-dropdown-option");
}

function handleDropdownKey(e) {
  e.preventDefault();
  if (e.key === "ArrowDown") _dropdownFocusIdx = Math.min(_dropdownFocusIdx + 1, _dropdownItems.length - 1);
  if (e.key === "ArrowUp") _dropdownFocusIdx = Math.max(_dropdownFocusIdx - 1, 0);
  if (e.key === "Enter" && _dropdownItems[_dropdownFocusIdx]) {
    selectArtist(_dropdownItems[_dropdownFocusIdx].id);
    return;
  }
  artistDropdownList.querySelectorAll(".dropdown-item").forEach(el => {
    el.classList.toggle("active", Number(el.dataset.idx) === _dropdownFocusIdx);
    if (Number(el.dataset.idx) === _dropdownFocusIdx) el.scrollIntoView({ block: "nearest" });
  });
  _updateDropdownActiveDescendant(artistDropdownList, artistFilterSearch, _dropdownFocusIdx, "artist-dropdown-option");
}

function filterArtistList() {
  clearTimeout(_filterDebounce);
  _filterDebounce = setTimeout(renderArtistDropdown, 150);
}

function selectArtist(id, name) {
  activeArtistFilterId = id ? String(id) : "";
  filterArtistBtn.dataset.artistId = activeArtistFilterId;

  if (!activeArtistFilterId) {
    filterArtistBtn.textContent = "All Artists";
    filterArtistBtn.title = "";
  } else if (activeArtistFilterId === "favorites") {
    filterArtistBtn.textContent = "Favourites";
    filterArtistBtn.title = "Favourites";
  } else {
    // `name` comes from the clicked control (e.g. a release card) and covers
    // artists that are not in the tracked-artists cache.
    const resolved = _getArtistName(activeArtistFilterId) || name || "";
    filterArtistBtn.textContent = resolved || "All Artists";
    filterArtistBtn.title = resolved;
  }
  _updateCheckBtn();
  updateResetFiltersBtn();
  closeArtistDropdown();
  applyFeedFilterChange();
}

// --- Tracked Artists Dropdown Logic (Artists tab; filters the artist list) ---
let activeTrackedFilterId = "";   // selected tracked artist ID (empty = all)
let _trackedArtists = [];         // full tracked list cache for this tab
let _trackedFocusIdx = -1;
let _trackedItems = [];           // {id, name}
let _trackedDebounce = null;
const trackedDropdownMenu = document.getElementById("tracked-dropdown-menu");
const trackedDropdownList = document.getElementById("tracked-dropdown-list");
const trackedFilterSearch = document.getElementById("tracked-filter-search");
const filterTrackedBtn = document.getElementById("filter-tracked-btn");

function _trackedAllLabel() {
  return `All tracked artists (${_trackedArtists.length})`;
}

function _updateTrackedBtn() {
  if (!filterTrackedBtn) return;
  if (!activeTrackedFilterId) {
    filterTrackedBtn.textContent = _trackedAllLabel();
    filterTrackedBtn.title = "";
  } else if (activeTrackedFilterId === "favorites") {
    filterTrackedBtn.textContent = "Favourites";
    filterTrackedBtn.title = "Favourites";
  } else {
    const a = _trackedArtists.find(x => String(x.id) === String(activeTrackedFilterId));
    filterTrackedBtn.textContent = a ? a.name : _trackedAllLabel();
    filterTrackedBtn.title = a ? a.name : "";
  }
}

function toggleTrackedDropdown() {
  const hidden = trackedDropdownMenu.classList.contains("hidden");
  if (hidden) {
    renderTrackedDropdown();
    trackedDropdownMenu.classList.remove("hidden");
    if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("open", "normal");
    filterTrackedBtn.setAttribute("aria-expanded", "true");
    trackedFilterSearch.value = "";
    trackedFilterSearch.focus();
    filterTrackedBtn.style.borderColor = "var(--accent)";
  } else {
    closeTrackedDropdown();
  }
}

function closeTrackedDropdown() {
  if (!trackedDropdownMenu) return;
  const wasOpen = !trackedDropdownMenu.classList.contains("hidden");
  trackedDropdownMenu.classList.add("hidden");
  if (wasOpen && typeof pulseInterfaceSound === "function") pulseInterfaceSound("close");
  if (filterTrackedBtn) {
    filterTrackedBtn.setAttribute("aria-expanded", "false");
    filterTrackedBtn.style.borderColor = "";
  }
  _trackedFocusIdx = -1;
  _updateDropdownActiveDescendant(trackedDropdownList, trackedFilterSearch, _trackedFocusIdx, "tracked-dropdown-option");
}

function renderTrackedDropdown() {
  const q = trackedFilterSearch.value.trim().toLowerCase();
  const data = _trackedArtists || [];
  const filtered = q ? data.filter(a => a.name.toLowerCase().includes(q)) : data;

  _trackedItems = [{ id: "", name: _trackedAllLabel() }, { id: "favorites", name: "Favourites" }, ...filtered.map(a => ({ id: String(a.id), name: a.name }))];
  _trackedFocusIdx = _trackedItems.findIndex(x => x.id === (activeTrackedFilterId || ""));
  if (_trackedFocusIdx < 0) _trackedFocusIdx = 0;

  const countEl = document.getElementById("tracked-dropdown-count");
  if (countEl) countEl.textContent = filtered.length ? `${filtered.length} of ${data.length}` : (data.length ? "No matches" : "No artists tracked");

  let html = _dropdownOptionHtml("tracked-dropdown-option", "select-tracked-artist", 0, "", activeTrackedFilterId, _trackedFocusIdx, `<em>${esc(_trackedAllLabel())}</em>`);
  html += _dropdownOptionHtml("tracked-dropdown-option", "select-tracked-artist", 1, "favorites", activeTrackedFilterId, _trackedFocusIdx, "★ Favourites", "Favourites");
  filtered.forEach((a, i) => {
    html += _dropdownOptionHtml("tracked-dropdown-option", "select-tracked-artist", i + 2, String(a.id), activeTrackedFilterId, _trackedFocusIdx, esc(a.name), a.name);
  });
  trackedDropdownList.innerHTML = html || '<p class="status-msg">No artists tracked yet.</p>';
  _updateDropdownActiveDescendant(trackedDropdownList, trackedFilterSearch, _trackedFocusIdx, "tracked-dropdown-option");
}

function handleTrackedDropdownKey(e) {
  e.preventDefault();
  if (e.key === "ArrowDown") _trackedFocusIdx = Math.min(_trackedFocusIdx + 1, _trackedItems.length - 1);
  if (e.key === "ArrowUp") _trackedFocusIdx = Math.max(_trackedFocusIdx - 1, 0);
  if (e.key === "Enter" && _trackedItems[_trackedFocusIdx]) {
    selectTrackedArtist(_trackedItems[_trackedFocusIdx].id);
    return;
  }
  trackedDropdownList.querySelectorAll(".dropdown-item").forEach(el => {
    el.classList.toggle("active", Number(el.dataset.idx) === _trackedFocusIdx);
    if (Number(el.dataset.idx) === _trackedFocusIdx) el.scrollIntoView({ block: "nearest" });
  });
  _updateDropdownActiveDescendant(trackedDropdownList, trackedFilterSearch, _trackedFocusIdx, "tracked-dropdown-option");
}

function filterTrackedList() {
  clearTimeout(_trackedDebounce);
  _trackedDebounce = setTimeout(renderTrackedDropdown, 150);
}

function selectTrackedArtist(id) {
  activeTrackedFilterId = id ? String(id) : "";
  _updateTrackedBtn();
  closeTrackedDropdown();
  renderTrackedArtists();
}

function renderTrackedArtists() {
  const visible = activeTrackedFilterId === "favorites"
    ? _trackedArtists.filter(a => a.favorite)
    : activeTrackedFilterId
      ? _trackedArtists.filter(a => String(a.id) === String(activeTrackedFilterId))
      : _trackedArtists;
  if (!visible.length) {
    artistListEl.innerHTML = activeTrackedFilterId === "favorites"
      ? '<div class="empty-wrap"><h3>No favourites yet</h3><p>Star an artist from its manage menu to pin it here.</p></div>'
      : activeTrackedFilterId
        ? '<div class="empty-wrap"><h3>Artist not found</h3><p>The selected artist is no longer tracked.</p></div>'
        : '<div class="empty-wrap"><h3>No artists tracked yet</h3><p>Search above or paste a MusicBrainz / Apple Music / Bandcamp / SoundCloud link.</p></div>';
    return;
  }
  artistListEl.innerHTML = visible.map(renderTrackedArtistItem).join("");
}

// --- Tracked-artist MB links viewer ---
// On-demand panel showing the artist's MusicBrainz url-rels (streaming +
// confirmed platform links). Same backend endpoint as the search badges;
// results cached per MBID for the session.
const _mbArtistLinksCache = {};

async function toggleMbArtistLinks(mbid, btn) {
  const item = btn ? btn.closest('.artist-item') : null;
  if (!item) return;
  const next = item.nextElementSibling;
  if (next && next.classList && next.classList.contains('mb-links-panel')) {
    next.remove();
    return;
  }
  // Only one panel open at a time
  document.querySelectorAll('.mb-links-panel').forEach(p => p.remove());
  const panel = document.createElement('div');
  panel.className = 'mb-links-panel';
  panel.innerHTML = '<p class="status-msg">Loading links from MusicBrainz…</p>';
  item.after(panel);
  try {
    let d = _mbArtistLinksCache[mbid];
    if (!d) {
      d = await api(`/api/mb-artists/${encodeURIComponent(mbid)}/links`);
      _mbArtistLinksCache[mbid] = d;
    }
    const streaming = (d && d.streaming) || [];
    if (!streaming.length) {
      panel.innerHTML = '<p class="status-msg">No streaming links on this artist\u2019s MusicBrainz page.</p>';
      return;
    }
    panel.innerHTML = `<div class="result-sources">${streamingPillsHTML(streaming)}</div>`;
  } catch {
    panel.innerHTML = '<p class="status-msg error">Failed to load links.</p>';
  }
}

// --- Type Chip Logic (multi-select; empty = all) ---
function toggleType(chipEl) {
  const type = chipEl.dataset.type;
  const idx = activeTypeFilters.indexOf(type);
  if (idx === -1) {
    activeTypeFilters.push(type);
    chipEl.classList.add("active");
    chipEl.setAttribute("aria-pressed", "true");
  } else {
    activeTypeFilters.splice(idx, 1);
    chipEl.classList.remove("active");
    chipEl.setAttribute("aria-pressed", "false");
  }
  updateResetFiltersBtn();
  applyFeedFilterChange();
}

function toggleWhen(chipEl) {
  const value = chipEl.dataset.when;
  if (value !== "upcoming" && value !== "month") return;
  activeWhenFilter = activeWhenFilter === value ? "" : value;
  document.querySelectorAll(".date-chips .chip").forEach(c => {
    const on = c.dataset.when === activeWhenFilter;
    c.classList.toggle("active", on);
    c.setAttribute("aria-pressed", on ? "true" : "false");
  });
  updateResetFiltersBtn();
  applyFeedFilterChange();
}

function clearFeedSearch() {
  activeFeedQuery = "";
  if (feedSearchInput) {
    feedSearchInput.value = "";
    feedSearchInput.focus();
  }
  if (feedSearchClear) feedSearchClear.classList.add("hidden");
  updateResetFiltersBtn();
  applyFeedFilterChange();
}

function updateResetFiltersBtn() {
  const btn = document.getElementById("reset-filters-btn");
  if (btn) {
    const isDefault = !activeArtistFilterId
      && activeTypeFilters.length === ALL_RELEASE_TYPES.length
      && !activeFeedQuery
      && !activeWhenFilter
      && activeSort === "date"
      && !activeSourceFilter
      && !filterUnseen.checked
      && !document.getElementById("filter-hidden").checked;
    btn.classList.toggle("hidden", isDefault);
  }
  _renderActiveFilterChips();
}

// Removable active-filter chips shown next to the result count. They make the
// current filter state readable at a glance and let each filter be dropped
// without hunting for its control (especially on mobile, where secondary
// filters live in the bottom sheet).
const TYPE_FILTER_LABELS = { Album: "Albums", EP: "EPs", Single: "Singles", Other: "Others" };
const SORT_FILTER_LABELS = { recent: "Recently added", artist: "Artist A–Z" };

function _activeMoreFilterCount() {
  return (activeSourceFilter ? 1 : 0) + (activeSort !== "date" ? 1 : 0);
}

function _renderActiveFilterChips() {
  const container = document.getElementById("active-filter-chips");
  if (container) {
    const chips = [];
    if (activeArtistFilterId) {
      const name = _getArtistName(activeArtistFilterId) || filterArtistBtn.textContent || "Artist";
      chips.push({ kind: "artist", label: `Artist: ${name}`, title: "Remove artist filter" });
    }
    if (activeFeedQuery) {
      chips.push({ kind: "q", label: `Search: “${activeFeedQuery}”`, title: "Clear search" });
    }
    if (activeTypeFilters.length > 0 && activeTypeFilters.length < ALL_RELEASE_TYPES.length) {
      const names = ALL_RELEASE_TYPES.filter(t => activeTypeFilters.includes(t)).map(t => TYPE_FILTER_LABELS[t] || t);
      chips.push({
        kind: "types",
        label: `${names.length === 1 ? "Type" : "Types"}: ${names.join(", ")}`,
        title: "Show all release types",
      });
    }
    if (activeWhenFilter === "upcoming") chips.push({ kind: "when", label: "Upcoming", title: "Remove date filter" });
    else if (activeWhenFilter === "month") chips.push({ kind: "when", label: "This month", title: "Remove date filter" });
    if (filterUnseen.checked) {
      chips.push({
        kind: "unseen",
        label: "Unseen only",
        title: "Stop filtering by unseen",
      });
    }
    if (_isHiddenView()) {
      chips.push({
        kind: "hidden",
        label: "Hidden only",
        title: "Back to visible releases",
      });
    }
    if (activeSourceFilter) {
      chips.push({ kind: "source", label: `Source: ${sourceLabel(activeSourceFilter)}`, title: "Remove source filter" });
    }
    if (activeSort !== "date") {
      chips.push({ kind: "sort", label: `Sort: ${SORT_FILTER_LABELS[activeSort] || activeSort}`, title: "Reset sort" });
    }
    container.innerHTML = chips.map(c =>
      `<button type="button" class="chip chip-removable"${dataAttrs({ action: "remove-filter", filter: c.kind })} title="${esc(c.title)}" aria-label="${esc(c.title)}: ${esc(c.label)}">${esc(c.label)} <span class="ui-icon ui-icon-close chip-x" aria-hidden="true"></span></button>`
    ).join("");
  }

  // "Filters" button badge counts the secondary filters kept in the mobile sheet.
  const moreCount = _activeMoreFilterCount();
  const badge = document.getElementById("feed-filters-count");
  if (badge) {
    badge.textContent = String(moreCount);
    badge.classList.toggle("hidden", moreCount === 0);
  }
  if (feedFiltersToggle) feedFiltersToggle.classList.toggle("has-active", moreCount > 0);
}

function removeActiveFilter(kind) {
  switch (kind) {
    case "artist":
      activeArtistFilterId = "";
      filterArtistBtn.dataset.artistId = "";
      filterArtistBtn.textContent = "All Artists";
      filterArtistBtn.title = "";
      _updateCheckBtn();
      break;
    case "q":
      activeFeedQuery = "";
      if (feedSearchInput) feedSearchInput.value = "";
      if (feedSearchClear) feedSearchClear.classList.add("hidden");
      break;
    case "types":
      activeTypeFilters = [...ALL_RELEASE_TYPES];
      document.querySelectorAll(".type-chips .chip").forEach(c => {
        c.classList.add("active");
        c.setAttribute("aria-pressed", "true");
      });
      break;
    case "when":
      activeWhenFilter = "";
      break;
    case "unseen":
      filterUnseen.checked = false;
      break;
    case "hidden": {
      const hiddenEl = document.getElementById("filter-hidden");
      if (hiddenEl) hiddenEl.checked = false;
      break;
    }
    case "source":
      activeSourceFilter = "";
      break;
    case "sort":
      activeSort = "date";
      break;
    default:
      return;
  }
  _syncFeedControls(true);
  _updateCheckBtn();
  updateResetFiltersBtn();
  applyFeedFilterChange();
}

// --- Mobile filter bottom sheet (secondary filters: source + sort) ---
const feedFiltersToggle = document.getElementById("feed-filters-toggle");
const feedFilterSheet = document.getElementById("feed-filter-sheet");
const feedFilterScrim = document.getElementById("feed-filter-scrim");

function _isFeedFilterSheetOpen() {
  return !!(feedFilterSheet && feedFilterSheet.classList.contains("open"));
}

function openFeedFilters() {
  if (!feedFilterSheet) return;
  feedFilterSheet.classList.add("open");
  if (feedFilterScrim) feedFilterScrim.classList.remove("hidden");
  if (feedFiltersToggle) feedFiltersToggle.setAttribute("aria-expanded", "true");
  document.body.classList.add("feed-filters-open");
  // Wait for the opening class to style the sheet (it is visibility:hidden
  // while closed) before moving focus into it.
  requestAnimationFrame(() => {
    if (!_isFeedFilterSheetOpen()) return;
    const firstSelect = feedFilterSheet.querySelector("select");
    if (firstSelect) firstSelect.focus();
  });
}

function closeFeedFilters({ restoreFocus = false } = {}) {
  if (!feedFilterSheet) return;
  const wasOpen = feedFilterSheet.classList.contains("open");
  feedFilterSheet.classList.remove("open");
  if (feedFilterScrim) feedFilterScrim.classList.add("hidden");
  if (feedFiltersToggle) feedFiltersToggle.setAttribute("aria-expanded", "false");
  document.body.classList.remove("feed-filters-open");
  if (wasOpen && restoreFocus && feedFiltersToggle) feedFiltersToggle.focus();
}

function toggleFeedFilters() {
  if (_isFeedFilterSheetOpen()) closeFeedFilters({ restoreFocus: true });
  else openFeedFilters();
}

if (window.matchMedia) {
  const _sheetMq = window.matchMedia("(max-width: 760px)");
  const _onSheetMqChange = e => { if (!e.matches) closeFeedFilters(); };
  if (_sheetMq.addEventListener) _sheetMq.addEventListener("change", _onSheetMqChange);
  else if (_sheetMq.addListener) _sheetMq.addListener(_onSheetMqChange);
}

function resetFilters() {
  activeArtistFilterId = "";
  filterArtistBtn.dataset.artistId = "";
  filterArtistBtn.textContent = "All Artists";
  filterArtistBtn.title = "";
  activeTypeFilters = [...ALL_RELEASE_TYPES];
  document.querySelectorAll(".type-chips .chip").forEach(c => { c.classList.add("active"); c.setAttribute("aria-pressed", "true"); });
  filterUnseen.checked = false;
  document.getElementById("filter-hidden").checked = false;
  activeFeedQuery = "";
  activeWhenFilter = "";
  activeSort = "date";
  activeSourceFilter = "";
  _syncFeedControls(true);
  _updateCheckBtn();
  updateResetFiltersBtn();
  applyFeedFilterChange();
}

// --- Feed paging state ---
// The feed loads one page at a time and appends more as the sentinel nears the
// viewport, instead of shipping/rendering the whole library at once.
const RELEASE_PAGE_SIZE = 60;
let _releaseCursor = "";        // opaque X-Next-Cursor from the last page
let _releaseTotal = 0;          // X-Total-Count for the active filters
let _releaseLoaded = 0;         // cards currently rendered
let _releaseLoadingMore = false;
let _releaseRequestSeq = 0;     // guards against stale responses after a filter change
let _releaseObserver = null;

function _fmtCount(value) {
  const n = Number(value || 0);
  return Number.isFinite(n) ? n.toLocaleString() : "0";
}

function _isHiddenView() {
  const hiddenEl = document.getElementById("filter-hidden");
  return !!(hiddenEl && hiddenEl.checked);
}

function _releaseFilterParams() {
  const params = new URLSearchParams();
  if (activeArtistFilterId === "favorites") params.set("favorites", "1");
  else if (activeArtistFilterId) params.set("artist_id", activeArtistFilterId);
  // Send selected types as comma-separated; empty means "all"
  if (activeTypeFilters.length > 0 && activeTypeFilters.length < 4) {
    params.set("type", activeTypeFilters.join(","));
  }
  if (filterUnseen.checked) params.set("unseen_only", "true");
  if (document.getElementById("filter-hidden").checked) params.set("hidden_only", "true");
  if (activeFeedQuery) params.set("q", activeFeedQuery);
  if (activeWhenFilter) params.set("when", activeWhenFilter);
  if (activeSourceFilter) params.set("source", activeSourceFilter);
  if (activeSort !== "date") params.set("sort", activeSort);
  return params;
}

// Shared with the calendar modal (.ics feed and /api/calendar/info): the
// calendar always covers upcoming visible releases matching artist, type,
// search and source filters.
function getCalendarFilterParams() {
  const params = new URLSearchParams();
  if (activeArtistFilterId === "favorites") params.set("favorites", "1");
  else if (activeArtistFilterId) params.set("artist_id", activeArtistFilterId);
  if (activeTypeFilters.length > 0 && activeTypeFilters.length < ALL_RELEASE_TYPES.length) {
    params.set("type", activeTypeFilters.join(","));
  }
  if (activeFeedQuery) params.set("q", activeFeedQuery);
  if (activeSourceFilter) params.set("source", activeSourceFilter);
  return params;
}

function _updateResultCount() {
  const el = document.getElementById("feed-result-count");
  if (!el) return;
  if (_releaseTotal <= 0) {
    el.textContent = "";
    return;
  }
  const scope = _isHiddenView() ? "hidden " : "";
  const noun = _releaseTotal === 1 ? "release" : "releases";
  el.textContent = `${_fmtCount(_releaseTotal)} ${scope}${noun}`;
}

function _updateCalendarLink() {
  const link = document.getElementById("calendar-export-link");
  if (!link) return;
  if (!CALENDAR_ENABLED) { link.style.display = "none"; return; }
  const qs = getCalendarFilterParams().toString();
  link.title = qs
    ? "Subscribe to or download upcoming releases matching the current artist, type, search and source filters as an .ics calendar"
    : "Subscribe to or download all upcoming releases as an .ics calendar";
}

function _releaseEmptyStateHTML() {
  const totalArtists = (_artistsCache || []).length;
  if (totalArtists === 0) {
    return `<div class="empty-wrap"><h3>No releases yet</h3><p>Add artists to start tracking.</p><button class="check-btn"${dataAttrs({ action: "goto-artists" })}>Find artists</button></div>`;
  }
  if (activeFeedQuery) {
    return `<div class="empty-wrap"><h3>No matches</h3><p>No releases match “${esc(activeFeedQuery)}” with the current filters.</p><button class="link-btn"${dataAttrs({ action: "clear-feed-search" })}>Clear search</button></div>`;
  }
  if (filterUnseen.checked) {
    return `<div class="empty-wrap"><h3>You're all caught up</h3><p>No unseen releases match your filters.</p><button class="link-btn"${dataAttrs({ action: "show-all-releases" })}>Show all releases</button></div>`;
  }
  if (activeArtistFilterId || activeTypeFilters.length < 4 || activeWhenFilter || activeSourceFilter) {
    return `<div class="empty-wrap"><h3>No matches</h3><p>Nothing matches the current filters.</p><button class="link-btn"${dataAttrs({ action: "reset-filters" })}>Reset filters</button></div>`;
  }
  return '<p class="empty-state">No releases yet. Check your artists for new releases.</p>';
}

function _releaseSkeletonHTML() {
  const row = `<div class="release-item release-skeleton" aria-hidden="true"><div class="release-card static"><div class="skeleton-cover"></div><div class="release-info"><div class="skeleton-line w-60"></div><div class="skeleton-line w-35"></div><div class="skeleton-line w-45"></div></div></div></div>`;
  return row.repeat(3);
}

function _renderReleaseCards(releases) {
  // The Today divider is injected once, immediately before the first release
  // that is not in the future. On the default date sort the server orders
  // upcoming releases newest-first above today and today/past releases
  // newest-first below it, so that is exactly the future/past boundary. Other
  // sorts interleave future and past, so the divider is omitted for them.
  let html = "";
  for (const r of releases) {
    if (activeSort === "date" && !_todayMarkerInserted && _dateSegment(r.release_date) <= 0) {
      html += _todayDividerHTML();
      _todayMarkerInserted = true;
    }
    html += renderReleaseCard(r);
  }
  return html;
}

// --- Timeline anchors ---
// release_date is a calendar date (YYYY-MM-DD, sometimes YYYY-MM or YYYY), not
// an instant, so "today" means the viewer's local calendar day. Build it from
// local getters (toISOString() would flip days around UTC midnight) and compare
// ISO strings, which already sort correctly at every precision.
let _feedToday = _localTodayISO();
let _todayMarkerInserted = false;

function _localTodayISO() {
  const now = new Date();
  const pad = n => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

// Split an ISO-ish release date, remembering whether it names a day, a month or
// only a year. Empty/unknown values fall through as null.
function _parseReleaseDate(value) {
  const match = /^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?$/.exec(value || "");
  if (!match) return null;
  const year = Number(match[1]);
  const month = match[2] ? Number(match[2]) : null;
  const day = match[3] ? Number(match[3]) : null;
  return { year, month, day, precision: day ? "day" : month ? "month" : "year" };
}

// -1 = past, 0 = today, 1 = upcoming. Plain string comparison also puts partial
// dates in a sensible bucket ("2026-11" is upcoming, "2026" is already past).
function _dateSegment(value) {
  if (!value) return -1;
  if (value === _feedToday) return 0;
  return value > _feedToday ? 1 : -1;
}

function _formatReleaseDate(value) {
  const parsed = _parseReleaseDate(value);
  if (!parsed) return "Unknown date";
  if (parsed.precision === "year") return String(parsed.year);
  const options = parsed.precision === "month"
    ? { month: "long", year: "numeric" }
    : { month: "short", day: "numeric", year: "numeric" };
  // UTC getter + explicit timeZone stops date-only values from rendering as
  // the previous day in timezones behind UTC.
  return new Date(Date.UTC(parsed.year, (parsed.month || 1) - 1, parsed.day || 1))
    .toLocaleDateString(undefined, { ...options, timeZone: "UTC" });
}

// Short "where am I" label. Day maths uses UTC midnights so a DST week is still
// exactly 7 days, and distant dates stay quiet instead of adding noise.
function _relativeDateLabel(value) {
  const parsed = _parseReleaseDate(value);
  const today = _parseReleaseDate(_feedToday);
  if (!parsed || !today) return "";

  if (parsed.precision === "day") {
    const then = Date.UTC(parsed.year, parsed.month - 1, parsed.day);
    const now = Date.UTC(today.year, today.month - 1, today.day);
    const days = Math.round((then - now) / 86400000);
    if (days === 0) return "today";
    if (days === 1) return "tomorrow";
    if (days === -1) return "yesterday";
    if (days > 1) {
      if (days <= 60) return `in ${days} days`;
      // Far-out announcements still need an orientation hint; old rows don't.
      const months = Math.round(days / 30.44);
      return months < 24 ? `in ${months} months` : `in ${Math.round(months / 12)} years`;
    }
    return days >= -60 ? `${Math.abs(days)} days ago` : "";
  }

  if (parsed.precision === "month") {
    const months = (parsed.year * 12 + parsed.month) - (today.year * 12 + today.month);
    if (months === 0) return "this month";
    if (months === 1) return "next month";
    if (months === -1) return "last month";
    if (months > 1) return months <= 12 ? `in ${months} months` : "";
    return months >= -12 ? `${Math.abs(months)} months ago` : "";
  }

  const years = parsed.year - today.year;
  if (years === 0) return "this year";
  if (years === 1) return "next year";
  return years > 1 ? `in ${years} years` : "";
}

function _todayDividerHTML() {
  const today = _parseReleaseDate(_feedToday);
  const label = new Date(today.year, today.month - 1, today.day);
  const text = label.toLocaleDateString(undefined, {
    weekday: "long", month: "short", day: "numeric", year: "numeric",
  });
  return `<div class="feed-today" id="feed-today" role="separator" aria-label="Today, ${esc(text)}">
      <span class="feed-today-line" aria-hidden="true"></span>
      <span class="feed-today-label">Today · ${esc(text)}</span>
      <span class="feed-today-line" aria-hidden="true"></span>
    </div>`;
}

// --- Today jump pill ---
// A floating shortcut back to the divider, shown only while the divider is
// off-screen (or not rendered yet because the first page is all upcoming), so
// it never competes with the feed itself.
let _todayPillFrame = 0;

// The app header is sticky (`.app-header`), so it covers the top of the
// viewport. Anything we scroll to must land below its bottom edge, and the
// "is the divider visible?" test has to use that same line.
function _feedViewportTop() {
  const header = document.querySelector(".app-header");
  return Math.max(0, header ? header.getBoundingClientRect().bottom : 0);
}

function _updateTodayPill() {
  const pill = document.getElementById("today-pill");
  if (!pill) return;
  const onFeed = document.getElementById("tab-feed")?.classList.contains("active");
  if (!onFeed || activeSort !== "date" || !releaseList.querySelector(".release-item")) {
    pill.classList.add("hidden");
    return;
  }

  const marker = document.getElementById("feed-today");
  if (!marker) {
    // More upcoming releases than one page: today is further down, not drawn.
    pill.classList.toggle("hidden", !_releaseCursor);
    pill.textContent = "↓ Jump to today";
    return;
  }

  const topLimit = _feedViewportTop();
  const rect = marker.getBoundingClientRect();
  if (rect.top >= topLimit && rect.bottom <= window.innerHeight) {
    pill.classList.add("hidden");
    return;
  }
  pill.textContent = rect.top > topLimit ? "↓ Jump to today" : "↑ Back to today";
  pill.classList.remove("hidden");
}

function _scheduleTodayPillUpdate() {
  if (_todayPillFrame) return;
  _todayPillFrame = requestAnimationFrame(() => {
    _todayPillFrame = 0;
    _updateTodayPill();
  });
}

function _scrollToToday() {
  const marker = document.getElementById("feed-today");
  if (!marker) return;
  const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  // Offset by the sticky header instead of using scrollIntoView(), which would
  // align the divider with the top of the viewport and hide it behind it.
  const top = window.scrollY + marker.getBoundingClientRect().top - _feedViewportTop() - 12;
  window.scrollTo({ top: Math.max(0, top), behavior: reduceMotion ? "auto" : "smooth" });
  _updateTodayPill();
}

async function _jumpToToday() {
  if (activeSort !== "date") return;
  if (document.getElementById("feed-today")) {
    _scrollToToday();
    return;
  }

  // The boundary lives on a later page: page forward until it renders (or the
  // feed runs out). Bounded so a bad cursor can't spin forever.
  const pill = document.getElementById("today-pill");
  if (pill) {
    pill.disabled = true;
    pill.textContent = "Finding today…";
  }
  try {
    for (let pages = 0; pages < 20 && !document.getElementById("feed-today") && _releaseCursor; pages++) {
      // Let an observer-triggered page finish first instead of bailing out.
      while (_releaseLoadingMore) await new Promise(resolve => setTimeout(resolve, 50));
      const before = _releaseLoaded;
      await _loadMoreReleases();
      if (_releaseLoaded === before) break; // failed or superseded by a filter change
    }
  } finally {
    if (pill) pill.disabled = false;
    _scrollToToday();   // also restores the pill label
  }
}

// The divider and relative labels are computed at render time. When the local
// day changes (tab left open overnight, or the window regains focus) rebuild
// against the new "today" so the boundary doesn't go stale.
function _refreshIfDayChanged() {
  const today = _localTodayISO();
  if (today === _feedToday) return;
  _feedToday = today;
  loadReleases();
}
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) _refreshIfDayChanged();
});
setInterval(() => { if (!document.hidden) _refreshIfDayChanged(); }, 60000);
window.addEventListener("scroll", _scheduleTodayPillUpdate, { passive: true });
window.addEventListener("resize", _scheduleTodayPillUpdate);

function _teardownReleaseObserver() {
  if (_releaseObserver) {
    _releaseObserver.disconnect();
    _releaseObserver = null;
  }
  const sentinel = document.getElementById("release-sentinel");
  if (sentinel) sentinel.remove();
}

function _setupReleaseObserver() {
  _teardownReleaseObserver();
  if (!_releaseCursor || _releaseLoaded >= _releaseTotal) return;

  const sentinel = document.createElement("div");
  sentinel.id = "release-sentinel";
  sentinel.className = "release-sentinel";
  sentinel.onclick = () => _loadMoreReleases();
  releaseList.appendChild(sentinel);

  if (typeof IntersectionObserver === "undefined") {
    // Fallback for very old browsers: an explicit click target.
    sentinel.textContent = "Load more";
    return;
  }

  _releaseObserver = new IntersectionObserver(entries => {
    if (entries.some(e => e.isIntersecting)) _loadMoreReleases();
  }, { rootMargin: "800px 0px" });
  _releaseObserver.observe(sentinel);
}

async function _loadMoreReleases() {
  if (_releaseLoadingMore || !_releaseCursor) return;
  _releaseLoadingMore = true;
  const seq = _releaseRequestSeq;

  const sentinel = document.getElementById("release-sentinel");
  if (sentinel) sentinel.textContent = "Loading more…";

  try {
    const params = _releaseFilterParams();
    params.set("limit", RELEASE_PAGE_SIZE);
    params.set("cursor", _releaseCursor);
    const resp = await apiRaw(`/api/releases?${params}`);
    if (seq !== _releaseRequestSeq) return; // filters changed mid-flight

    const releases = await resp.json();
    _releaseCursor = resp.headers.get("X-Next-Cursor") || "";
    if (!releases.length) { _teardownReleaseObserver(); return; }

    _releaseLoaded += releases.length;
    const cardsHtml = _renderReleaseCards(releases);
    const current = document.getElementById("release-sentinel");
    if (current) current.insertAdjacentHTML("beforebegin", cardsHtml);
    else releaseList.insertAdjacentHTML("beforeend", cardsHtml);
    _refreshCoverArtButtons();
    _updateResultCount();

    if (!_releaseCursor || _releaseLoaded >= _releaseTotal) {
      _teardownReleaseObserver();
    } else if (_releaseObserver) {
      if (sentinel) sentinel.textContent = "";
    } else if (sentinel) {
      // No IntersectionObserver: keep the click target armed for the next page.
      sentinel.textContent = "Load more";
    }
  } catch {
    // The sentinel stays put (and is clickable) so the user can retry.
    if (sentinel) sentinel.textContent = "Couldn't load more — click to retry.";
  } finally {
    _releaseLoadingMore = false;
    _scheduleTodayPillUpdate();
  }
}

function _normalizeFilterState() {
  if (!ALL_SOURCES.includes(activeSourceFilter)) activeSourceFilter = "";
}

// Once cover art has actually been added to a submitted MusicBrainz release,
// the Cover art button is no use — ask the Cover Art Archive (via the
// server, cached) and remove the button when front art exists. A cancelled
// upload leaves no art behind, so the button correctly stays.
const MB_COVER_ART_CACHE_KEY = "mrt_mb_cover_art";
function _loadMbCoverArtCache() {
  try {
    const raw = JSON.parse(localStorage.getItem(MB_COVER_ART_CACHE_KEY) || "[]");
    return new Set(Array.isArray(raw) ? raw.filter(v => typeof v === "string") : []);
  } catch {
    return new Set();
  }
}
function _rememberMbCoverArt(mbid) {
  if (!mbid) return;
  try {
    const known = _loadMbCoverArtCache();
    if (known.has(mbid)) return;
    known.add(mbid);
    // Cover art, once attached, stays attached; keep a bounded positive-only
    // cache so repeat feed loads skip the Cover Art Archive probe entirely.
    localStorage.setItem(MB_COVER_ART_CACHE_KEY, JSON.stringify([...known].slice(-500)));
  } catch { /* storage may be unavailable */ }
}

async function _refreshCoverArtButtons() {
  const links = [...releaseList.querySelectorAll("a.release-mb-submit[data-cover-art-mbid]")];
  if (!links.length) return;
  const known = _loadMbCoverArtCache();
  const byMbid = new Map();
  const dropButton = mbid => releaseList
    .querySelectorAll(`a.release-mb-submit[data-cover-art-mbid="${CSS.escape(mbid)}"]`)
    .forEach(el => el.remove());
  for (const link of links) {
    const mbid = link.dataset.coverArtMbid;
    if (!mbid) continue;
    if (known.has(mbid)) {
      dropButton(mbid);
      continue;
    }
    if (!byMbid.has(mbid)) byMbid.set(mbid, link.dataset.coverArtId);
  }
  if (!byMbid.size) return;
  await Promise.allSettled([...byMbid.entries()].map(async ([mbid, id]) => {
    try {
      const result = await api(`/api/releases/${encodeURIComponent(id)}/musicbrainz/cover-art-added?release_mbid=${encodeURIComponent(mbid)}`);
      if (result && result.has_cover_art) {
        _rememberMbCoverArt(mbid);
        dropButton(mbid);
      }
    } catch { /* keep the button on any check failure */ }
  }));
}

async function loadReleases() {
  // Any filter change funnels through here, so this is the one place that has
  // to persist the current filter state.
  _normalizeFilterState();
  saveFeedFilters();
  // New load: invalidate any in-flight page request and reset paging.
  const seq = ++_releaseRequestSeq;
  _releaseCursor = "";
  _releaseTotal = 0;
  _releaseLoaded = 0;
  _todayMarkerInserted = false;
  _updateResultCount();
  _teardownReleaseObserver();

  // Skeleton on first load (or when the previous state was empty); otherwise
  // leave the existing cards in place while a filter change refreshes.
  const hadCards = !!releaseList.querySelector(".release-item:not(.release-skeleton)");
  if (hadCards) {
    releaseList.classList.add("is-loading");
    releaseList.setAttribute("aria-busy", "true");
  } else {
    releaseList.setAttribute("aria-busy", "true");
    releaseList.innerHTML = _releaseSkeletonHTML();
  }

  const params = _releaseFilterParams();
  params.set("limit", RELEASE_PAGE_SIZE);

  let releases;
  try {
    const resp = await apiRaw(`/api/releases?${params}`);
    if (seq !== _releaseRequestSeq) return;
    releases = await resp.json();
    _releaseCursor = resp.headers.get("X-Next-Cursor") || "";
    const total = parseInt(resp.headers.get("X-Total-Count") || "", 10);
    _releaseTotal = Number.isFinite(total) ? total : releases.length;
  } catch {
    if (seq !== _releaseRequestSeq) return;
    releaseList.classList.remove("is-loading");
    releaseList.removeAttribute("aria-busy");
    _releaseTotal = 0;
    _releaseLoaded = 0;
    _updateResultCount();
    releaseList.innerHTML = `<div class="empty-wrap" role="alert"><h3>Couldn't load releases</h3><p>Check that the app is still running, then try again.</p><button class="check-btn"${dataAttrs({ action: "retry-load-releases" })}>Try again</button></div>`;
    return;
  }
  if (seq !== _releaseRequestSeq) return;
  releaseList.classList.remove("is-loading");
  releaseList.removeAttribute("aria-busy");

  if (!releases.length) {
    _releaseLoaded = 0;
    _updateResultCount();
    releaseList.innerHTML = _releaseEmptyStateHTML();
    updateUnseenBadge();
    _updateTodayPill();
    return;
  }

  _releaseLoaded = releases.length;
  releaseList.innerHTML = _renderReleaseCards(releases);
  _refreshCoverArtButtons();
  _setupReleaseObserver();
  _updateResultCount();
  updateUnseenBadge();
  _updateTodayPill();
}

// --- Credited artists (MusicBrainz artist-credit) ---
function parseCredits(raw) {
  // Credits are stored as a JSON string in SQLite; tolerate already-parsed arrays
  if (!raw) return [];
  if (Array.isArray(raw)) return raw;
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function initialsFor(name) {
  if (!name) return "?";
  const words = name.trim().split(/\s+/).slice(0, 2);
  return words.map(w => (w[0] || "").toUpperCase()).join("") || "?";
}

function sourceLabel(source) {
  if (source === "musicbrainz") return "MusicBrainz";
  if (source === "itunes") return "Apple Music";
  if (source === "bandcamp") return "Bandcamp";
  if (source === "soundcloud") return "SoundCloud";
  if (source === "deezer") return "Deezer";
  return source || "";
}

// Hidden rows carry hidden_reason (and, for dedup hides, the surviving copy
// or owning album) so the Hidden view can explain why a release is set aside.
function hiddenReasonNote(r) {
  if (r.is_visible !== 0) return "";

  let label;
  if (r.hidden_reason === "manual") {
    label = "Hidden manually";
  } else if (r.hidden_reason === "dedup_title") {
    label = r.duplicate_title
      ? `Duplicate of “${esc(r.duplicate_title)}”`
      : "Duplicate release";
  } else if (r.hidden_reason === "dedup_track") {
    label = r.duplicate_title
      ? `Album/EP track from “${esc(r.duplicate_title)}”`
      : "Album/EP track";
  } else if (r.hidden_reason === "dedup_ai") {
    label = r.duplicate_title
      ? `Duplicate of “${esc(r.duplicate_title)}” (AI suggestion)`
      : "Duplicate release (AI suggestion)";
  } else {
    label = "Hidden (reason not recorded)";
  }

  if (
    r.hidden_reason === "dedup_title" ||
    r.hidden_reason === "dedup_track" ||
    r.hidden_reason === "dedup_ai"
  ) {
    const details = [
      r.duplicate_release_type,
      r.duplicate_release_date,
      sourceLabel(r.duplicate_source),
    ]
      .filter(Boolean)
      .map(value => esc(value));
    if (r.duplicate_is_visible === 0) details.push("target hidden");
    if (details.length) {
      label += ` <span class="release-hidden-detail">(${details.join(" · ")})</span>`;
    }
  }

  return `<div class="release-hidden-note">${label}</div>`;
}

function _collabMembers(r) {
  return Array.isArray(r.collab_members) && r.collab_members.length > 1
    ? r.collab_members
    : null;
}

// Copies from lower-priority sources stay in the group for artist labels,
// unseen state and card actions, but don't supply source links, cover or
// credits — the winning source copy represents the card.
function _collabPrimaryMembers(r) {
  const members = _collabMembers(r);
  if (!members) return null;
  const primary = members.filter(m => !m.collab_suppressed);
  return primary.length ? primary : members;
}

// URL for a release's primary "View on <source>" link.
function releaseViewUrl(r) {
  const source = r.source || "musicbrainz";
  if (source === "soundcloud") {
    // SoundCloud: the stored permalink/set URL. Singles keep only their
    // numeric track id in mbid (it is the uniqueness key), and
    // soundcloud.com/{artist}/{numeric_id} does not resolve — so without a
    // stored URL the honest fallback is a search for the release.
    if (r.mb_url) return r.mb_url;
    return `https://soundcloud.com/search?q=${encodeURIComponent(`${r.artist_name} ${r.title}`)}`;
  }
  if (source === "itunes" && r.itunes_collection_id) {
    return `https://music.apple.com/us/album/${esc(r.title.toLowerCase().replace(/[^a-z0-9]/g, ''))}/${r.itunes_collection_id}`;
  }
  if (source === "itunes" && r.mb_url) return r.mb_url;
  if (source === "bandcamp") {
    return r.mb_url || (r.artist_bandcamp_url ? `https://${r.artist_bandcamp_url}` : `https://bandcamp.com/search?q=${encodeURIComponent(`${r.artist_name} ${r.title}`)}`);
  }
  if (source === "deezer") {
    return r.mb_url || (r.deezer_album_id
      ? `https://www.deezer.com/album/${encodeURIComponent(r.deezer_album_id)}`
      : `https://www.deezer.com/search/album/${encodeURIComponent(r.title)}`);
  }
  return r.mb_url || `https://musicbrainz.org/release-group/${r.mbid}`;
}

// Cover URL for one release row (null => initials fallback).
function releaseCoverUrl(r) {
  const source = r.source || "musicbrainz";
  if (["soundcloud", "itunes", "bandcamp", "deezer"].includes(source) && r.artwork_url) {
    return r.artwork_url;
  }
  if (source === "musicbrainz" && r.mbid) {
    return `/api/covers/${encodeURIComponent(r.mbid)}`;
  }
  return null;
}

// Albums/EPs always offer a tracklist. A Single only does when its source
// reports 2+ tracks: iTunes and Deezer file collections of up to several songs
// as Singles, and those need the same expander as an EP. Legacy iTunes rows
// stored before track_count existed, and Deezer rows (whose artist album
// listing has no track count), have an unknown count, so keep the expander
// available for them too (a one-track list simply shows one track; fetching
// it also teaches the row its real count). Unknown counts on other sources
// stay static so ordinary one-track Singles do not grow a useless button.
const UNKNOWN_COUNT_TRACKLIST_SOURCES = new Set(["itunes", "deezer"]);

function releaseHasTracklist(row) {
  if (!row) return false;
  if (row.release_type !== "Single") return true;
  const count = Number(row.track_count) || 0;
  if (count > 1) return true;
  const unknown = row.track_count === null || row.track_count === undefined || row.track_count === "";
  return unknown && UNKNOWN_COUNT_TRACKLIST_SOURCES.has(String(row.source || "").toLowerCase());
}

function renderReleaseCard(r) {
  const members = _collabMembers(r);
  const primaryMembers = _collabPrimaryMembers(r);
  const hasTracklist = primaryMembers
    ? primaryMembers.some(releaseHasTracklist)
    : releaseHasTracklist(r);
  const expandable = hasTracklist;
  const isUnseen = members
    ? members.some(m => m.notified === 0)
    : r.notified === 0;
  const groupIds = members
    ? [...new Set(members.map(m => Number(m.id)).filter(Number.isFinite))]
    : [r.id];
  const groupIdsAttr = members
    ? ` data-group-ids="${esc(groupIds.join(","))}"`
    : "";
  // The card is a plain container, not a button: it contains real buttons
  // and links, so making it role="button" would nest interactive elements.
  // Expansion is exposed via the Tracklist/Stream buttons (aria-expanded);
  // pointer clicks on empty card space are handled in the click listener.
  const openTag = `<div class="release-card${expandable ? " expandable" : " static"}">`;
  // Clicking the artist applies the feed's artist filter (instead of leaving
  // the app for MusicBrainz); the filter is encoded in the URL so Back works.
  // Combined collaboration cards list every tracked artist as its own filter
  // button, separated by a compact multiplication sign.
  let artistHtml;
  if (members) {
    const seenArtists = new Set();
    const artistButtons = [];
    for (const m of members) {
      const key = m.artist_id != null ? String(m.artist_id) : `name:${m.artist_name}`;
      if (seenArtists.has(key)) continue;
      seenArtists.add(key);
      if (m.artist_id) {
        artistButtons.push(`<button type="button" class="release-artist-filter"${dataAttrs({ action: "select-artist", id: m.artist_id, name: m.artist_name })} title="Show only releases by ${esc(m.artist_name)}">${esc(m.artist_name)}</button>`);
      } else {
        artistButtons.push(esc(m.artist_name));
      }
    }
    artistHtml = `<div class="release-artist release-collab-artists">${artistButtons.join('<span class="release-collab-sep" aria-hidden="true">×</span>')}</div>`;
  } else {
    const artistLink = r.artist_id
      ? `<button type="button" class="release-artist-filter"${dataAttrs({ action: "select-artist", id: r.artist_id, name: r.artist_name })} title="Show only releases by ${esc(r.artist_name)}">${esc(r.artist_name)}</button>`
      : esc(r.artist_name);
    artistHtml = `<div class="release-artist">${artistLink}</div>`;
  }

  // Determine source icon and view link(s). Combined cards only show their
  // winning-priority source copy/copies; suppressed platform copies are
  // still grouped (and acted on) without adding extra source icons.
  const source = r.source || "musicbrainz";
  const sourceRows = primaryMembers || [r];
  const sourceLinkHtml = [];
  const seenSourceLinks = new Set();
  for (const row of sourceRows) {
    const rowSource = row.source || "musicbrainz";
    const rowUrl = releaseViewUrl(row);
    const seenKey = `${rowSource}|${rowUrl}`;
    if (seenSourceLinks.has(seenKey)) continue;
    seenSourceLinks.add(seenKey);
    sourceLinkHtml.push(`<a class="release-source-link" data-source="${esc(rowSource)}" href="${esc(rowUrl)}" target="_blank" rel="noopener" title="View on ${sourceLabel(rowSource)}">${sourceIcon(rowSource, 32)}</a>`);
  }
  const sourceLinksHtml = `<div class="release-source-links">${sourceLinkHtml.join("")}</div>`;

  // MusicBrainz submission is only offered when no row in the group already
  // came from MusicBrainz, and the local DB holds no MusicBrainz duplicate
  // of this release (hidden or role-reversed copies are invisible to this
  // card's data, so the server flags them on the row). Submission state is
  // shared by all grouped rows, so any opened/submitted member is reflected
  // on the combined card.
  const submissionRows = members || [r];
  const hasMusicBrainzSource = submissionRows.some(
    row => (row.source || "musicbrainz") === "musicbrainz"
  ) || r.has_musicbrainz_duplicate === true;
  const submittedRow = submissionRows.find(
    row => row.mb_submission_release_mbid || row.mb_submission_submitted_at
  );
  const submittedMbid = submittedRow
    ? String(submittedRow.mb_submission_release_mbid || "")
    : "";
  const isSubmitted = Boolean(
    submittedRow && (submittedMbid || submittedRow.mb_submission_submitted_at)
  );
  const isOpened = submissionRows.some(row => row.mb_submission_opened_at);
  let mbSubmissionHtml = "";
  if (!hasMusicBrainzSource) {
    if (isSubmitted) {
      const mbUrl = submittedMbid
        ? `https://musicbrainz.org/release/${encodeURIComponent(submittedMbid)}`
        : "";
      const statusInner = `${sourceIcon("musicbrainz", 16)}<span class="release-mb-status-label">Submitted</span>`;
      mbSubmissionHtml = mbUrl
        ? `<a class="release-mb-status is-submitted" href="${esc(mbUrl)}" target="_blank" rel="noopener" title="Submitted to MusicBrainz — view release" aria-label="Submitted to MusicBrainz — view release">${statusInner}</a>`
        : `<span class="release-mb-status is-submitted" title="Submitted to MusicBrainz">${statusInner}</span>`;
      // Cover art can't be seeded into the release editor, so offer the
      // add-cover-art form (pre-seeded with the source artwork) right here.
      const artRow = submissionRows.find(row => row.artwork_url && (row.source || "") !== "musicbrainz")
        || submissionRows.find(row => row.artwork_url);
      if (submittedMbid && artRow) {
        mbSubmissionHtml += `<a class="release-mb-submit" data-cover-art-id="${esc(r.id)}" data-cover-art-mbid="${esc(submittedMbid)}" href="${esc(mbCoverArtAddUrl(submittedMbid, artRow.artwork_url, releaseViewUrl(artRow)))}" target="_blank" rel="noopener" title="Add cover art to the submitted MusicBrainz release (pre-seeded with this artwork)" aria-label="Add cover art to the submitted MusicBrainz release">${sourceIcon("musicbrainz", 16)}<span>Cover art</span></a>`;
      }
    } else {
      const openLabel = isOpened ? "MB editor" : "Submit to MB";
      mbSubmissionHtml = `<button type="button" class="release-mb-submit"${dataAttrs({ action: "open-mb-submit", id: r.id })} title="Review existing MusicBrainz releases and open a prefilled MusicBrainz editor" aria-label="${esc(openLabel)} — review existing MusicBrainz releases and open a prefilled MusicBrainz editor">${sourceIcon("musicbrainz", 16)}<span>${esc(openLabel)}</span></button>`;
    }
  }

  // Determine cover art URL (null => initials fallback instead of broken icon)
  // MusicBrainz covers go through the local disk-cached proxy: CAA is slow and
  // hundreds of release groups have no art, which the proxy remembers so the
  // browser never re-requests them. A combined card prefers real provider
  // artwork from its winning-priority copies over a guessed MusicBrainz cover.
  let coverUrl = null;
  let coverRow = r;
  if (members) {
    for (const candidate of sourceRows) {
      const candidateSource = candidate.source || "musicbrainz";
      if (candidateSource !== "musicbrainz" && candidate.artwork_url) {
        coverUrl = candidate.artwork_url;
        coverRow = candidate;
        break;
      }
    }
  }
  if (!coverUrl) {
    coverUrl = releaseCoverUrl(r);
    coverRow = r;
  }
  const coverRowSource = coverRow.source || "musicbrainz";
  // A MusicBrainz card whose CAA cover is missing can reuse a local
  // duplicate's artwork (annotated server-side from dedup-hidden rows).
  let coverFallback = null;
  if (coverRowSource === "musicbrainz") {
    if (coverRow.duplicate_cover) {
      coverFallback = coverRow.duplicate_cover;
    } else if (r.duplicate_cover) {
      coverFallback = r.duplicate_cover;
    } else {
      for (const row of submissionRows) {
        if ((row.source || "musicbrainz") === "musicbrainz" && row.duplicate_cover) {
          coverFallback = row.duplicate_cover;
          break;
        }
      }
    }
  }
  const coverFallbackAttrs = coverFallback
    ? ` data-fallback-src="${esc(coverFallback.artwork_url || "")}" data-fallback-source="${esc(coverFallback.source || "")}" data-fallback-mbid="${esc(coverFallback.mbid || "")}" data-fallback-artist="${esc(coverFallback.artist_name || "")}" data-fallback-title="${esc(coverFallback.title || "")}"`
    : "";
  const mbCoverAttrs = coverRowSource === "musicbrainz" ? ' data-mb-cover="1"' : "";
  // The cover doubles as a download button. The dialog sends the release's
  // source + artwork URL (or MBID) to the backend, which resolves a larger
  // variant from that provider's CDN.
  const coverHtml = coverUrl
    ? `<button type="button" class="release-cover-btn" data-action="open-artwork-download" title="Download album art" aria-label="Download album art for ${esc(r.artist_name)} — ${esc(r.title)}"${dataAttrs({
        source: coverRowSource,
        mbid: coverRow.mbid,
        "artwork-url": coverRow.artwork_url || "",
        "cover-src": coverUrl,
        artist: coverRow.artist_name,
        title: coverRow.title,
      })}><img class="release-cover" src="${coverUrl}" alt="" width="64" height="64" decoding="async" loading="lazy" data-cover-fallback="${esc(initialsFor(r.artist_name))}"${mbCoverAttrs}${coverFallbackAttrs}></button>`
    : `<div class="cover-fallback" aria-hidden="true">${esc(initialsFor(r.artist_name))}</div>`;
  // Revealed by the cover error handler only when the CAA cover is missing
  // (never shown when the release already has artwork).
  const coverSuggestionHtml = coverRowSource === "musicbrainz"
    ? `<a class="release-mb-submit cover-art-suggest hidden" href="/api/releases/${encodeURIComponent(coverRow.id || r.id)}/musicbrainz/add-cover-art" target="_blank" rel="noopener" title="${coverFallback ? "Suggest this artwork as cover art on MusicBrainz" : "Add cover art to this MusicBrainz release"}" aria-label="Add cover art on MusicBrainz">${sourceIcon("musicbrainz", 16)}<span>Add cover art</span></a>`
    : "";

    // Streaming links only exist for MusicBrainz-sourced releases.
  const hasStreaming = source === "musicbrainz";
  const streamBtn = hasStreaming
    ? `<button class="expand-btn" data-expanded="false"${dataAttrs({ action: "toggle-streaming" })} aria-expanded="false">Stream ▾</button>`
    : "";
  const trackBtn = hasTracklist
    ? `<button class="expand-btn" data-expanded="false"${dataAttrs({ action: "toggle-tracklist" })} aria-expanded="false">Tracklist ▾</button>`
    : "";

  // Credited artists (e.g. featured guests / collabs), excluding the tracked
  // artist. On combined cards the grouped artist names are already shown in
  // the artist line, so only extra credited names remain here.
  let creditsHtml = "";
  if (members) {
    const groupArtistNames = new Set(
      members.map(m => String(m.artist_name || "").trim().toLowerCase()).filter(Boolean)
    );
    const seenCredits = new Set();
    const creditNames = [];
    for (const m of primaryMembers) {
      for (const credit of parseCredits(m.credits)) {
        const name = String((credit && credit.name) || "").trim();
        const key = name.toLowerCase();
        if (!name || groupArtistNames.has(key) || seenCredits.has(key)) continue;
        seenCredits.add(key);
        creditNames.push(esc(name));
      }
    }
    if (creditNames.length) {
      creditsHtml = `<span class="release-credits">with ${creditNames.join(", ")}</span>`;
    }
  } else {
    const creditNames = parseCredits(r.credits).map(c => esc(c.name)).join(", ");
    creditsHtml = creditNames ? `<span class="release-credits">with ${creditNames}</span>` : "";
  }
  const hiddenNote = hiddenReasonNote(r);

  // Date line: human-readable date plus a short relative hint ("in 7 days",
  // "today") so the feed reads as a timeline instead of a wall of ISO strings.
  const dateSegment = _dateSegment(r.release_date);
  const dateLabel = _formatReleaseDate(r.release_date);
  const relativeLabel = _relativeDateLabel(r.release_date);
  const relativeHtml = relativeLabel
    ? ` <span class="release-relative ${dateSegment > 0 ? "is-upcoming" : dateSegment === 0 ? "is-today" : "is-past"}">${esc(relativeLabel)}</span>`
    : "";
  // Upcoming (or today's) full-date releases can be saved to a calendar. A
  // plain download link is enough; the document click handler ignores anchors
  // without data-action so it won't also expand the card.
  const calendarBtn = CALENDAR_ENABLED && r.is_visible !== 0
    && _parseReleaseDate(r.release_date)?.precision === "day"
    && dateSegment >= 0
    ? `<a class="release-cal-link" href="/api/calendar.ics?release_id=${encodeURIComponent(r.id)}" download title="Download this release as a calendar reminder (.ics)" aria-label="Add ${esc(r.title)} to calendar">+ Calendar</a>`
    : "";

  return `
    <div class="release-item ${isUnseen ? "unseen" : ""} ${r.is_visible === 0 ? "is-hidden" : ""}" data-id="${esc(r.id)}"${groupIdsAttr} data-mbid="${esc(r.mbid)}" data-source="${esc(source)}">
      ${openTag}
        ${coverHtml}
        <div class="release-info">
          <div class="release-title">${esc(r.title)}</div>
          <div class="release-artist-line">${artistHtml}${creditsHtml}</div>
          ${hiddenNote}
          <div class="release-meta">
            ${esc(r.release_type)} · ${esc(dateLabel)}${relativeHtml}
            <span class="hint-group">
              ${r.is_visible === 0
                ? `<button class="expand-btn"${dataAttrs({ action: "unhide-release", id: r.id })} title="Restore to feed">${uiIcon("visible", "ui-icon-gap")}Unhide</button>`
                : `<button type="button" class="hide-btn-inline"${dataAttrs({ action: "hide-release", id: r.id })} title="Hide from feed" aria-label="Hide ${esc(r.title)} from feed">${uiIcon("hidden")}</button>`}
              ${trackBtn}
              ${streamBtn}
              ${calendarBtn}
              ${mbSubmissionHtml}
              ${coverSuggestionHtml}
            </span>
          </div>
        </div>
        <div class="release-actions">
          ${sourceLinksHtml}
          ${isUnseen ? `<button class="release-badge"${dataAttrs({ action: "mark-seen", id: r.id })} title="Added since your last check — click to mark seen" aria-label="Mark ${esc(r.title)} as seen">UNSEEN</button>` : ""}
        </div>
      </div>
      <div class="tracklist-section"><div class="expand-inner"></div></div>
      ${hasStreaming ? '<div class="streaming-section"><div class="expand-inner"></div></div>' : ''}
    </div>
  `;
}

// --- Tracklist Toggle (integrated inline) ---
const tracklistCache = {};
// Per-release source attribution for the served tracklist (null when the
// release's own source list was served; e.g. "itunes" when a hidden
// duplicate's fuller list won).
const tracklistSourceCache = {};
const streamingCache = {};

// Source-qualified key: numeric IDs can collide across sources (iTunes
// collection IDs vs Deezer album IDs), so never cache by mbid alone.
function releaseCacheKey(item) {
  const source = item ? (item.dataset.source || "") : "";
  const mbid = item ? (item.dataset.mbid || "") : "";
  return `${source}:${mbid}`;
}

function setCardExpanded(item, kind, isExpanded) {
  if (!item) return;
  item.classList.toggle("expanded", isExpanded);
  item.querySelectorAll(".expand-btn").forEach(b => {
    const isTrack = b.textContent.includes("Tracklist");
    const isStream = b.textContent.includes("Stream");
    if ((kind === "track" && isTrack) || (kind === "stream" && isStream)) {
      b.setAttribute("aria-expanded", isExpanded ? "true" : "false");
      b.setAttribute("data-expanded", isExpanded ? "true" : "false");
      const label = isTrack ? "Tracklist" : "Stream";
      b.textContent = `${label} ${isExpanded ? "▴" : "▾"}`;
    }
  });
}

function toggleTracklist(cardEl) {
  const item = cardEl.closest(".release-item");
  const section = item.querySelector(".tracklist-section");
  const content = section.querySelector(".expand-inner") || section;
  const releaseMbid = item.dataset.mbid;
  const releaseSource = item.dataset.source || "";
  const cacheKey = releaseCacheKey(item);

  const expanded = section.classList.contains("expanded");

  if (expanded) {
    section.classList.remove("expanded");
    setCardExpanded(item, "track", false);
    return;
  }

  section.classList.add("expanded");
  setCardExpanded(item, "track", true);

  // Check cache
  if (tracklistCache[cacheKey]) {
    renderTracklist(content, tracklistCache[cacheKey], tracklistSourceCache[cacheKey]);
    return;
  }

  // Fetch tracks
  content.innerHTML = '<div class="tracklist-list"><div class="track-skeleton"><span style="width:2rem"></span><span style="flex:1"></span></div><div class="track-skeleton"><span style="width:2rem"></span><span style="flex:1"></span></div><div class="track-skeleton"><span style="width:2rem"></span><span style="flex:1"></span></div></div>';
  api(`/api/releases/${encodeURIComponent(releaseMbid)}/tracks?source=${encodeURIComponent(releaseSource)}`)
    .then(data => {
      const tracks = data.tracks;
      tracklistCache[cacheKey] = tracks;
      tracklistSourceCache[cacheKey] = data.tracklist_source || null;
      renderTracklist(content, tracks, data.tracklist_source || null);
    })
    .catch(() => {
      content.innerHTML = `<p class="tracklist-error">Failed to load tracks. <button class="link-btn"${dataAttrs({ action: "retry-tracklist" })}>Retry</button></p>`;
    });
}

function renderTracklist(container, tracks, viaSource) {
  if (!tracks || tracks.length === 0) {
    container.innerHTML = '<p class="tracklist-empty">No tracks found.</p>';
    return;
  }

  function formatLength(ms) {
    if (!ms) return "";
    const sec = Math.floor(ms / 1000);
    const min = Math.floor(sec / 60);
    const s = sec % 60;
    return `${min}:${s.toString().padStart(2, "0")}`;
  }

  const item = container.closest(".release-item");
  const mbid = item ? item.dataset.mbid : "";
  const source = item ? (item.dataset.source || "") : "";
  // When the served list came from a dedup-hidden duplicate (e.g. the
  // MusicBrainz entry is still being filled in and Apple Music already
  // lists every track), say so next to the count.
  const viaNote = viaSource
    ? raw(` <span class="tracklist-via" title="Fuller list served from this source's copy of the release">via ${esc(sourceLabel(viaSource))}</span>`)
    : "";
  container.innerHTML = html`
    <div class="tracklist-header">
      <span class="tracklist-title">Tracklist</span>
      <span><span class="tracklist-count">${tracks.length} tracks${viaNote}</span> <button class="copy-tracklist-btn"${raw(dataAttrs({ action: "copy-tracklist", mbid: mbid, source: source }))} title="Copy track titles">Copy</button></span>
    </div>
    <div class="tracklist-list">
      ${tracks.map(t => {
        const creditNames = (t.credits && t.credits.length)
          ? t.credits.map(c => c.name).join(", ")
          : "";
        const feat = creditNames
          ? html`<span class="track-feat">feat. ${creditNames}</span>`
          : "";
        const fullTitle = t.title + (creditNames ? ` (feat. ${creditNames})` : "");
        return html`
        <div class="track-item" title="${fullTitle}">
          <span class="track-number">${t.number}</span>
          <span class="track-title-text">${t.title}${t.has_single ? raw(' <span class="single-badge" title="Also released as a single">SINGLE</span>') : ''}${feat}</span>
          <span class="track-length">${formatLength(t.length)}</span>
        </div>
      `; })}
    </div>
  `;
}

function copyTracklist(mbid, btn) {
  const item = btn ? btn.closest(".release-item") : null;
  const cacheKey = item ? releaseCacheKey(item) : `${(btn && btn.dataset.source) || ""}:${mbid}`;
  const tracks = tracklistCache[cacheKey] || [];
  const text = tracks.map(t => `${t.number}. ${t.title}`).join("\n");
  navigator.clipboard.writeText(text).then(() => {
    const orig = btn.textContent;
    btn.textContent = "Copied ✓";
    setTimeout(() => { btn.textContent = orig; }, 1500);
  }).catch(() => showToast("Copy failed"));
}

// --- Streaming URLs Toggle (dedicated section, separate from tracklist) ---
function toggleStreaming(cardEl) {
  const item = cardEl.closest(".release-item");
  if (!item) return;
  const section = item.querySelector(".streaming-section");
  if (!section) return;
  const content = section.querySelector(".expand-inner") || section;

  // Streaming links only exist for MusicBrainz-sourced releases.
  const source = item.dataset.source || "musicbrainz";
  if (source !== "musicbrainz") {
    section.classList.remove("expanded");
    return;
  }

  const releaseMbid = item.dataset.mbid;
  const streamingKey = releaseCacheKey(item);
  const expanded = section.classList.contains("expanded");

  if (expanded) {
    section.classList.remove("expanded");
    setCardExpanded(item, "stream", false);
    return;
  }

  // Check cache first
  if (streamingCache[streamingKey]) {
    renderStreaming(content, streamingCache[streamingKey]);
    section.classList.add("expanded");
    setCardExpanded(item, "stream", true);
    return;
  }

  section.classList.add("expanded");
  setCardExpanded(item, "stream", true);
  content.innerHTML = '<p class="tracklist-loading">Loading streaming links...</p>';

  api(`/api/releases/${encodeURIComponent(releaseMbid)}/streaming?source=${encodeURIComponent(source)}`)
    .then(data => {
      const streaming = data.streaming || [];
      streamingCache[streamingKey] = streaming;
      renderStreaming(content, streaming);
    })
    .catch(() => {
      content.innerHTML = '<p class="tracklist-error">Failed to load streaming links.</p>';
    });
}

// --- Streaming service icon mapping ---
const STREAMING_ICONS = {
  spotify: "spotify.svg",
  apple_music: "apple-music.svg",
  amazon_music: "amazon-music.svg",
  deezer: "deezer.svg",
  tidal: "tidal.svg",
  soundcloud: "soundcloud.svg",
  qobuz: "qobuz.svg",
  bandcamp: "bandcamp.svg",
  youtube: "youtube.svg",
};

// Shared pill markup for streaming/external platform links (feed stream
// section + tracked-artist MB links panel). Same look as the search-result
// source badges: brand icon in original colors + label + ↗.
function streamingPillsHTML(streaming) {
  return html`${(streaming || []).map(s => {
    const icon = (typeof STREAMING_ICONS !== 'undefined' && STREAMING_ICONS[s.key])
      ? html`<img src="/static/assets/${STREAMING_ICONS[s.key]}" alt="" class="source-icon-inline" style="width:14px;height:14px;margin-left:0;">`
      : '';
    return html`<a class="result-pill" href="${s.url}" target="_blank" rel="noopener" title="${s.service}">${icon}${s.service} ↗</a>`;
  })}`;
}

function renderStreaming(container, streaming) {
  if (!streaming || streaming.length === 0) {
    container.innerHTML = '<p class="tracklist-empty">No streaming links found for this release.</p>';
    return;
  }

  container.innerHTML = html`
    <div class="streaming-header">
      <span class="tracklist-title">Stream on</span>
      <span class="tracklist-count">${streaming.length} link${streaming.length > 1 ? "s" : ""}</span>
    </div>
    <div class="streaming-list">
      ${streamingPillsHTML(streaming)}
    </div>
  `;
}

// --- Mark Seen ---
// A combined collaboration card stands for every grouped release row
// (data-group-ids); acting on the card applies the action to all its copies so
// the next refresh cannot reveal a leftover duplicate under another artist.
function _releaseItemIds(item, fallbackId) {
  if (item && item.dataset.groupIds) {
    const ids = item.dataset.groupIds.split(",").map(Number).filter(Number.isFinite);
    if (ids.length) return ids;
  }
  const numeric = Number(fallbackId);
  return Number.isFinite(numeric) ? [numeric] : [];
}

async function markSeen(id, el) {
  const item = el.closest(".release-item");
  const ids = _releaseItemIds(item, id);
  await Promise.all(ids.map(rid => apiRaw(`/api/releases/${rid}/seen`, { method: "POST", allowError: true })));
  if (item) {
    item.classList.remove("unseen");
    item.querySelectorAll(".release-badge").forEach(badge => badge.remove());
  }
  if (el.isConnected) el.remove();
  updateUnseenBadge();
}

async function hideRelease(id, el) {
  const item = el.closest(".release-item");
  const ids = _releaseItemIds(item, id);
  const title = item ? (item.querySelector(".release-title") || {}).textContent || "Release" : "Release";
  await Promise.all(ids.map(rid => apiRaw(`/api/releases/${rid}/hide`, { method: "POST", allowError: true })));
  if (item) {
    const placeholder = document.createComment(`hidden-release-${id}`);
    item.replaceWith(placeholder);
    showToast(`Hidden “${title.trim().slice(0, 60)}”`, "Undo", async () => {
      await Promise.all(ids.map(rid => apiRaw(`/api/releases/${rid}/unhide`, { method: "POST", allowError: true })));
      placeholder.replaceWith(item);
      item.style.opacity = "0";
      requestAnimationFrame(() => { item.style.transition = "opacity 0.3s"; item.style.opacity = "1"; });
      updateUnseenBadge();
    });
    setTimeout(() => { if (placeholder.parentNode) placeholder.remove(); }, 6000);
  }
  updateUnseenBadge();
}

async function unhideRelease(id, el) {
  await apiRaw(`/api/releases/${id}/unhide`, { method: "POST", allowError: true });
  const item = el.closest(".release-item");
  if (item) {
    item.style.transition = "opacity 0.3s";
    item.style.opacity = "0";
    setTimeout(() => { loadReleases(); }, 250);
    showToast("Restored to feed");
  } else {
    loadReleases();
  }
  updateUnseenBadge();
}

async function markAllReleasesSeen() {
  const button = document.getElementById("markallasseen");
  if (button) button.disabled = true;
  const params = _releaseFilterParams();
  // Sorting is presentation-only and is not part of the write scope.
  params.delete("sort");

  try {
    const data = await api(`/api/releases/all_seen?${params}`, { method: "POST" });
    const ids = Array.isArray(data.ids) ? data.ids.map(String) : [];
    const changed = Number(data.changed) || 0;
    if (!changed || !ids.length) {
      showToast("No unseen releases match the current feed filters.");
      updateUnseenBadge();
      return;
    }

    await loadReleases();
    showToast(
      `${changed} release(s) matching the current feed filters marked as seen.`,
      "Undo",
      async () => {
        try {
          const undoData = await api("/api/releases/all_seen/undo", { method: "POST", json: { ids } });
          const restored = Number(undoData.changed) || 0;
          await loadReleases();
          showToast(restored
            ? `${restored} release(s) restored to unseen.`
            : "No matching seen releases were restored.");
        } catch {
          showToast("Couldn't undo the scoped Seen action. Try again.");
        }
      },
      10000
    );
  } catch {
    showToast("Couldn't mark matching releases as seen. Try again.");
  } finally {
    if (button) button.disabled = false;
  }
}

function updateUnseenBadge() {
  api("/api/unseen_count")
    .then(data => {
      const badge = document.getElementById("unseen-badge");
      if (badge) {
        if (data.count > 0) { badge.textContent = data.count; badge.classList.remove("hidden"); badge.title = `${data.count} unseen release(s)`; }
        else { badge.classList.add("hidden"); }
      }
    })
    .catch(() => { /* badge is non-critical */ });
}
