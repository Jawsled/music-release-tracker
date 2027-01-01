// --- Check Now Popup ---
const checkBtn = document.getElementById("check-btn");
const checkPopup = document.getElementById("check-popup");
const popupTitle = document.getElementById("popup-title");
const checkProgressBar = document.getElementById("check-progress-bar");
const checkProgressText = document.getElementById("check-progress-text");
const checkProgressDetail = document.getElementById("check-progress-detail");
const summaryBody = document.getElementById("summary-body");
const summaryActions = document.getElementById("summary-actions");
const pauseBtn = document.getElementById("pause-btn");
const checkHistoryBtn = document.getElementById("check-history-btn");
const checkHistoryDropdown = document.getElementById("check-history-dropdown");
const checkHistoryBadge = document.getElementById("check-history-badge");
const globalScanIndicator = document.getElementById("global-scan-indicator");
const globalScanLabel = document.getElementById("global-scan-label");
let lastSummary = [];

// Header indicator visible from any tab while a check is running or paused.
function _updateGlobalScanIndicator(text) {
  if (!globalScanIndicator) return;
  if (!scanRunning && !backgroundScanActive) {
    globalScanIndicator.classList.add("hidden");
    return;
  }
  globalScanIndicator.classList.remove("hidden");
  if (globalScanLabel) globalScanLabel.textContent = text || (scanPaused ? "Paused" : "Checking…");
  globalScanIndicator.title = scanPaused
    ? "Check paused — click to show progress"
    : "Show check progress";
}

// Clicking the header indicator jumps to the feed and opens the check popup.
function showScanProgress() {
  if (parseHash().route !== "feed") {
    const hash = typeof feedFilterHash === "function" ? feedFilterHash() : "#/feed";
    if (location.hash !== hash) location.hash = hash;
  }
  window.setTimeout(() => openCheckPopup(), 80);
}

// Last completed scan, kept across reloads so its results stay available from
// the dropdown beside the check button.
const LAST_SCAN_KEY = "mrt_last_scan";
// Bump when the stored summary format changes (v2 = filtered after dedup).
const LAST_SCAN_VERSION = 2;
let lastScan = _loadLastScan();

function parseProgressMessage(msg) {
  // Server: "Checking 2 source(s) (MB, ITUNES) - artist 7 of 24: Name..."
  const m = /artist\s+(\d+)\s+of\s+(\d+):\s*(.*)/i.exec(msg || "");
  if (m) return { counter: `Artist ${m[1]} of ${m[2]}`, detail: m[3] || "" };
  return { counter: "", detail: msg || "" };
}

function _loadLastScan() {
  try {
    const saved = JSON.parse(localStorage.getItem(LAST_SCAN_KEY) || "null");
    if (!saved || saved.version !== LAST_SCAN_VERSION || !Array.isArray(saved.summary)) return null;
    saved.failed = Array.isArray(saved.failed) ? saved.failed : [];
    saved.failedIds = _normalizeIds(saved.failedIds);
    saved.selectedFailedIds = _normalizeIds(saved.selectedFailedIds);
    const storedFailedCount = saved.failedCount;
    saved.failedCount = Number.isInteger(storedFailedCount) && storedFailedCount >= 0
      ? storedFailedCount
      : saved.failed.length;
    return saved;
  } catch {
    return null;
  }
}

function _normalizeIds(value) {
  if (!Array.isArray(value)) return [];
  return [...new Set(value.map(id => Number(id)).filter(id => Number.isInteger(id) && id > 0))];
}

function _saveLastScan(scan) {
  try {
    localStorage.setItem(LAST_SCAN_KEY, JSON.stringify(scan));
  } catch {
    // Storage can be full or disabled; the in-memory copy still works.
  }
}

function _lastScanTotal(scan = lastScan) {
  if (!scan || !Array.isArray(scan.summary)) return 0;
  return scan.summary.reduce(
    (sum, s) => sum + (Array.isArray(s.new_releases) ? s.new_releases.length : 0),
    0,
  );
}

function _formatScanTime(value) {
  const date = new Date(value);
  if (isNaN(date.getTime())) return "";
  const now = new Date();
  const time = date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (date.toDateString() === now.toDateString()) return `today at ${time}`;
  const day = date.toLocaleDateString([], { month: "short", day: "numeric" });
  return `${day} at ${time}`;
}

function _updateCheckHistoryBadge() {
  if (!checkHistoryBadge || !checkHistoryBtn) return;
  const total = _lastScanTotal();
  if (total > 0) {
    checkHistoryBadge.textContent = total > 99 ? "99+" : String(total);
    checkHistoryBadge.classList.remove("hidden");
    checkHistoryBtn.title = `${total} new release(s) in last scan — show last scan results`;
  } else {
    checkHistoryBadge.textContent = "";
    checkHistoryBadge.classList.add("hidden");
    checkHistoryBtn.title = "Show last scan results";
  }
}

function renderCheckHistory() {
  if (!checkHistoryDropdown) return;
  if (!lastScan) {
    checkHistoryDropdown.innerHTML = `
      <div class="check-history-header">
        <div>
          <div class="check-history-title">Last scan</div>
          <div class="check-history-meta">No completed scan yet</div>
        </div>
        <button type="button" class="popup-close-btn" data-action="close-check-history" aria-label="Close last scan results"><span class="ui-icon ui-icon-close" aria-hidden="true"></span></button>
      </div>
    `;
    _updateCheckHistoryBadge();
    return;
  }

  const total = _lastScanTotal();
  const failed = lastScan.failed || [];
  const failedCount = Number.isInteger(lastScan.failedCount) && lastScan.failedCount >= 0
    ? lastScan.failedCount
    : failed.length;
  const scope = lastScan.artistName ? `Checked ${lastScan.artistName}` : "All artists";
  const meta = [scope, _formatScanTime(lastScan.finishedAt)].filter(Boolean).join(" · ");
  const results = total > 0
    ? `<div class="popup-results check-history-results">${renderSummary(lastScan.summary, "")}</div>`
    : `<p class="check-history-empty">No new releases found.</p>`;
  const failedText = failed.length
    ? failed.map(n => esc(n)).join(", ")
    : `${failedCount} artist(s)`;
  const remaining = failedCount - failed.length;
  const failedHtml = failedCount > 0
    ? `<div class="check-history-failed">Could not check: ${failedText}${remaining > 0 ? ` (+${remaining} more)` : ""}</div>`
    : "";
  const viewAction = total > 0
    ? `<button type="button" class="check-btn" data-action="view-new-results">View new in feed</button>`
    : "";

  checkHistoryDropdown.innerHTML = `
    <div class="check-history-header">
      <div>
        <div class="check-history-title">Last scan</div>
        <div class="check-history-meta">${esc(meta)}</div>
      </div>
      <button type="button" class="popup-close-btn" data-action="close-check-history" aria-label="Close last scan results"><span class="ui-icon ui-icon-close" aria-hidden="true"></span></button>
    </div>
    <div class="check-history-status">${esc(total)} new release(s)${failedCount > 0 ? ` · ${failedCount} failed` : ""}</div>
    ${results}
    ${failedHtml}
    <div class="check-history-actions">${viewAction}</div>
  `;
  _updateCheckHistoryBadge();
}

function closeCheckHistory() {
  if (!checkHistoryDropdown) return;
  checkHistoryDropdown.classList.add("hidden");
  if (checkHistoryBtn) checkHistoryBtn.setAttribute("aria-expanded", "false");
}

function toggleCheckHistory() {
  if (!checkHistoryDropdown) return;
  if (!checkHistoryDropdown.classList.contains("hidden")) {
    closeCheckHistory();
    return;
  }
  closeCheckPopup();
  renderCheckHistory();
  checkHistoryDropdown.classList.remove("hidden");
  if (checkHistoryBtn) checkHistoryBtn.setAttribute("aria-expanded", "true");
}

// Close the last-scan dropdown when clicking outside it.
document.addEventListener("click", e => {
  if (!checkHistoryDropdown || checkHistoryDropdown.classList.contains("hidden")) return;
  if (!checkHistoryDropdown.contains(e.target) && !(checkHistoryBtn && checkHistoryBtn.contains(e.target))) {
    closeCheckHistory();
  }
});

document.addEventListener("keydown", e => {
  if (e.key === "Escape") closeCheckHistory();
});

let scanRunning = false;
let scanPaused = false;
let currentSkip = 0; // How many artists have been fully checked (for resume)
let activeSource = null; // Current EventSource connection
let partialSummary = []; // Accumulated results across pause/resume cycles
let scanStartTime = 0;
let scanArtistFilter = "";
let scanArtistName = "";
let lastFailed = [];
let lastFailedIds = [];
let scanFailedIds = []; // Exact failed-only target set for pause/resume
// A release check started from the assistant chat runs server-side without an
// SSE stream on this page; the background watch mirrors its progress into the
// same UI (header indicator, popup, button) a Check Now scan gets.
let backgroundScanActive = false;
let backgroundScanStatus = null;
let backgroundCheckAnnounced = false;

function retryFailed() {
  if (!lastFailedIds.length || scanRunning || scanPaused) return;
  runCheck(0, [...lastFailedIds]);
}

document.getElementById("markallasseen").addEventListener("click", markAllReleasesSeen);
checkBtn.addEventListener("click", toggleCheckPopup);

// Click outside to close — only when idle (not scanning, not background-checking)
document.addEventListener("click", e => {
  const visible = !checkPopup.classList.contains("hidden");
  if (visible && !scanRunning && !backgroundScanActive) {
    if (!checkBtn.contains(e.target) && !checkPopup.contains(e.target)) {
      window.closeCheckPopup();
    }
  }
});

function toggleCheckPopup() {
  const hidden = checkPopup.classList.contains("hidden");

  if (hidden) {
    openCheckPopup();
  } else {
    closeCheckPopup(); // Minimize — scan keeps running in background
  }
}

function openCheckPopup() {
  closeCheckHistory();
  const filtersEl = document.querySelector(".filters");
  const scrollY = window.scrollY || window.pageYOffset;
  const btnRect = checkBtn.getBoundingClientRect();
  const filterRect = filtersEl.getBoundingClientRect();

  // Position below the button, right-aligned to avoid obscuring left-side UI
  const top = btnRect.bottom - filterRect.top + scrollY + 8;

  checkPopup.style.top = `${top}px`;
  checkPopup.style.right = "0";
  checkPopup.style.left = "auto";
  checkPopup.style.transform = "none";
  checkPopup.classList.remove("hidden");

  // Start scan if not already running (and not paused mid-scan). A background
  // check started by the assistant is mirrored from /api/check/status instead.
  if (!scanRunning && !scanPaused) {
    if (backgroundScanActive && backgroundScanStatus) {
      _showBackgroundScanProgress(backgroundScanStatus);
    } else {
      runCheck();
    }
  }
}

function closeCheckPopup() {
  checkPopup.classList.add("hidden");
}

window.closeCheckPopup = closeCheckPopup;

// Pause: closes SSE so server stops processing, keeps state for resume
window.togglePauseCheck = function () {
  if (activeSource && !scanPaused) {
    // PAUSE
    scanPaused = true;
    activeSource.close();
    activeSource = null;

    pauseBtn.textContent = "Resume";
    pauseBtn.classList.add("resuming");
    popupTitle.textContent = `Paused at artist ${currentSkip}`;
    _updateGlobalScanIndicator("Paused");
  } else if (scanPaused) {
    // RESUME — reconnect with skip param to continue where we left off
    scanPaused = false;

    pauseBtn.textContent = "Pause";
    pauseBtn.classList.remove("resuming");
    runCheck(
      currentSkip,
      scanFailedIds.length ? [...scanFailedIds] : null,
      scanArtistFilter
    );
  }
};

function runCheck(skip = 0, failedIds = null, artistFilter = null) {
  if (activeSource) activeSource.close(); // Close any lingering connection
  if (backgroundScanActive) return; // The server is already checking; poll that run instead.

  scanRunning = true;
  currentSkip = skip;
  scanStartTime = Date.now();
  _updateGlobalScanIndicator("Checking…");
  // Snapshot filter at scan start so mid-scan filter changes don't corrupt resume
  const retryIds = _normalizeIds(failedIds);
  scanFailedIds = retryIds;
  scanArtistFilter = retryIds.length
    ? ""
    : (artistFilter !== null ? artistFilter : (activeArtistFilterId || ""));
  scanArtistName = retryIds.length
    ? retryIds.map(id => _getArtistName(String(id)) || String(id)).join(", ")
    : (scanArtistFilter ? (_getArtistName(scanArtistFilter) || "") : "");
  lastFailed = [];
  lastFailedIds = [];

  // Build URL with artist_id if a specific artist is selected
  let url = `/api/check?skip=${skip}`;
  if (retryIds.length) {
    for (const id of retryIds) url += `&failed_ids=${encodeURIComponent(id)}`;
    checkBtn.innerHTML = `<span class="check-spinner" aria-hidden="true"></span> Checking failed artists…`;
  } else if (scanArtistFilter === "favorites") {
    url += `&favorites=1`;
    checkBtn.innerHTML = `<span class="check-spinner" aria-hidden="true"></span> Checking Favourites…`;
  } else if (scanArtistFilter) {
    url += `&artist_id=${scanArtistFilter}`;
    const name = _getArtistName(scanArtistFilter);
    checkBtn.innerHTML = `<span class="check-spinner" aria-hidden="true"></span> Checking ${esc(name || "")}…`;
  } else {
    checkBtn.innerHTML = `<span class="check-spinner" aria-hidden="true"></span> Checking…`;
  }

  popupTitle.textContent = `Starting check…`;

  summaryBody.innerHTML = "";
  summaryBody.classList.add("hidden");
  const failedBody = document.getElementById("failed-body");
  if (failedBody) { failedBody.innerHTML = ""; failedBody.classList.add("hidden"); }
  const retryBtn = document.getElementById("retry-failed-btn");
  if (retryBtn) retryBtn.style.display = "none";
  if (summaryActions) summaryActions.classList.add("hidden");
  if (checkProgressDetail) checkProgressDetail.textContent = "";
  checkProgressBar.style.width = "0%";
  checkProgressBar.classList.remove("done");

  pauseBtn.classList.remove("hidden");
  pauseBtn.textContent = "Pause";
  pauseBtn.classList.remove("resuming");

  const source = new EventSource(url);
  activeSource = source;

  // Compute total artists for progress bar (fetch once)
  let totalArtists = null;

  source.onmessage = event => {
    if (activeSource !== source) return; // Ignore a late message from a closed/resumed stream.
    const data = JSON.parse(event.data);

    if (data.type === "progress") {
      if (data.total && !totalArtists) totalArtists = data.total - skip; // remaining artists
      // `completed` counts finished artists (drives the bar); `resume` is the
      // contiguous checkpoint pause/resume restarts from. Fall back to the
      // legacy `current` field if an older server omits them.
      const done = typeof data.completed === "number" ? data.completed : data.current;
      if (typeof data.resume === "number") currentSkip = data.resume;
      else if (typeof data.current === "number") currentSkip = data.current;
      if (typeof done === "number" && totalArtists) {
        const pct = Math.round(((skip + done) / (skip + totalArtists)) * 100);
        checkProgressBar.style.width = pct + "%";

        // Live percentage on button too
        checkBtn.textContent = `${pct}%`;
        _updateGlobalScanIndicator(`Checking ${pct}%`);
        const elapsed = Math.round((Date.now() - scanStartTime) / 1000);
        popupTitle.textContent = `Checking… ${pct}% · ${elapsed}s`;
      }
      const parsed = parseProgressMessage(data.message);
      if (checkProgressDetail) {
        checkProgressDetail.textContent = parsed.counter;
        checkProgressDetail.title = parsed.counter;
      }
      checkProgressText.textContent = parsed.detail || data.message;
      checkProgressText.title = parsed.detail || data.message;
      checkProgressText.className = "check-progress-text";
    } else if (data.type === "warning") {
      // Per-artist failure (e.g. timeout / rate limit after retries).
      // Show it, but let the scan continue.
      checkProgressText.textContent = data.message;
      checkProgressText.className = "check-progress-text error";
    } else if (data.type === "error") {
      scanRunning = false;
      source.close();
      activeSource = null;
      pauseBtn.classList.add("hidden");
      _updateCheckBtn();
      _updateGlobalScanIndicator();
      popupTitle.textContent = "Error";
      if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("error");
      checkProgressText.textContent = data.message;
      checkProgressText.className = "check-progress-text error";
    } else if (data.type === "done") {
      scanRunning = false;
      source.close();
      activeSource = null;
      pauseBtn.classList.add("hidden");
      _updateGlobalScanIndicator();
      playChime();

      // Merge partial results from this run with earlier runs
      const mergedSummary = [...partialSummary];
      for (const s of data.summary) {
        const existing = mergedSummary.find(m => m.artist === s.artist);
        if (existing) {
          existing.new_releases.push(...s.new_releases);
        } else {
          mergedSummary.push(s);
        }
      }

      // Update button text to reflect current filter state
      _updateCheckBtn();
      
      popupTitle.textContent = "Done!";
      checkProgressBar.style.width = "100%";
      checkProgressBar.classList.add("done");

      const totalNew = mergedSummary.reduce((sum, s) => sum + s.new_releases.length, 0);
      const failedNames = Array.isArray(data.failed) ? data.failed : [];
      lastFailed = failedNames;
      lastFailedIds = _normalizeIds(data.failed_ids);
      const failedCount = Math.max(failedNames.length, lastFailedIds.length);
      const serverMessage = typeof data.message === "string" ? data.message : "";
      const noResultMessage = mergedSummary.length === 0 && failedCount === 0 && serverMessage;
      _notifyScanDone(totalNew, failedCount);
      const elapsed = Math.round((Date.now() - scanStartTime) / 1000);
      checkProgressText.textContent = noResultMessage
        ? serverMessage
        : `Done in ${elapsed}s — ${totalNew} new release(s).` +
          (failedCount > 0 ? ` ${failedCount} failed.` : "");
      checkProgressText.className = "check-progress-text" + (failedCount > 0 ? " error" : " done");
      const failedBody = document.getElementById("failed-body");
      if (failedBody) {
        if (failedCount > 0) {
          failedBody.innerHTML = `Could not check: ${failedNames.map(n => esc(n)).join(", ")}`;
          failedBody.classList.remove("hidden");
        } else {
          failedBody.innerHTML = "";
          failedBody.classList.add("hidden");
        }
      }
      const retryBtn = document.getElementById("retry-failed-btn");
      if (retryBtn) {
        retryBtn.style.display = failedCount > 0 && lastFailedIds.length > 0 ? "" : "none";
      }

      if (mergedSummary.length > 0) {
        lastSummary = mergedSummary;
        summaryBody.innerHTML = renderSummary(mergedSummary);
        summaryBody.classList.remove("hidden");
        if (summaryActions) summaryActions.classList.remove("hidden");
      } else {
        lastSummary = [];
        if (summaryActions) summaryActions.classList.add("hidden");
      }

      // Keep this completed run available from the dropdown beside the button.
      recordCompletedScan({
        finishedAt: new Date().toISOString(),
        durationSeconds: elapsed,
        artistName: scanArtistName,
        summary: mergedSummary,
        failed: failedNames,
        failedIds: lastFailedIds,
        selectedFailedIds: _normalizeIds(data.selected_failed_ids),
        failedCount,
      });
      if (typeof pulseInterfaceSound === "function") pulseInterfaceSound(failedCount > 0 ? "warning" : "success");

      // Reset state for next scan
      partialSummary = [];
      currentSkip = 0;
    }
  };

  source.onerror = () => {
    if (activeSource !== source) return; // A pause or a newer run already detached this stream.
    if (!scanPaused) { // Don't error out when we intentionally closed it (pause)
      source.close();
      scanRunning = false;
      activeSource = null;
      pauseBtn.classList.add("hidden");
      _updateCheckBtn();
      _updateGlobalScanIndicator();
      popupTitle.textContent = "Error";
      if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("error");
      checkProgressText.textContent = "Connection lost.";
      checkProgressText.className = "check-progress-text error";
    }
  };
}

// --- Completion chime ---
// Tiny WAV (~13KB) played when a check finishes. Toggle persists in localStorage.
const chimeAudio = new Audio("/static/assets/chime.wav");
chimeAudio.preload = "auto";
chimeAudio.volume = 0.25; // gentle notification level, not a jumpscare
let soundEnabled = localStorage.getItem("mrt_sound_enabled") !== "0"; // default: on

const soundToggle = document.getElementById("sound-enabled");
soundToggle.checked = soundEnabled;
soundToggle.addEventListener("change", () => {
  soundEnabled = soundToggle.checked;
  localStorage.setItem("mrt_sound_enabled", soundEnabled ? "1" : "0");
});

// --- Desktop alerts on completion ---
// Opt-in (browser permission required). Only fires while the tab is hidden so
// the in-page popup remains the primary feedback when the app is visible.
const notifyToggle = document.getElementById("notify-enabled");
let notifyEnabled = localStorage.getItem("mrt_notify_enabled") === "1";

function _syncNotifyToggle() {
  if (!notifyToggle) return;
  if (!("Notification" in window)) {
    notifyToggle.disabled = true;
    notifyToggle.checked = false;
    const label = notifyToggle.closest("label");
    if (label) label.title = "Desktop alerts aren't supported by this browser";
    return;
  }
  notifyToggle.checked = notifyEnabled && Notification.permission === "granted";
}

function _notifyScanDone(totalNew, failedCount) {
  if (!notifyEnabled || !("Notification" in window) || Notification.permission !== "granted") return;
  if (!document.hidden) return;
  const title = totalNew > 0
    ? `${totalNew} new release${totalNew === 1 ? "" : "s"} found`
    : "Check complete";
  const body = failedCount > 0
    ? `${failedCount} artist${failedCount === 1 ? "" : "s"} couldn't be checked.`
    : totalNew > 0
      ? "Click to view them in the feed."
      : "No new releases found.";
  try {
    const note = new Notification("Music Release Tracker", { body, tag: "mrt-scan-complete" });
    note.onclick = () => {
      window.focus();
      note.close();
      if (totalNew > 0) viewNewResults();
    };
  } catch { /* notification construction can fail on some platforms */ }
}

if (notifyToggle) {
  _syncNotifyToggle();
  notifyToggle.addEventListener("change", async () => {
    if (!notifyToggle.checked) {
      notifyEnabled = false;
      localStorage.setItem("mrt_notify_enabled", "0");
      return;
    }
    if (!("Notification" in window)) {
      notifyToggle.checked = false;
      showToast("Desktop alerts aren't supported by this browser");
      return;
    }
    let permission = Notification.permission;
    if (permission === "default") {
      try { permission = await Notification.requestPermission(); }
      catch { permission = "denied"; }
    }
    if (permission === "granted") {
      notifyEnabled = true;
      localStorage.setItem("mrt_notify_enabled", "1");
      showToast("Desktop alerts enabled");
    } else {
      notifyEnabled = false;
      notifyToggle.checked = false;
      localStorage.setItem("mrt_notify_enabled", "0");
      showToast("Notifications are blocked — allow them in your browser's site settings");
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) _syncNotifyToggle();
  });
}

function playChime() {
  if (!soundEnabled) return;
  try {
    chimeAudio.currentTime = 0;
    chimeAudio.play().catch(() => {}); // ignore autoplay-policy rejections
  } catch { /* ignore */ }
}

function renderSummary(summary, heading = "New Releases Found") {
  return html`
    ${heading ? html`<h3>${heading}</h3>` : ""}
    ${summary.map(s => html`
      <div class="summary-artist">
        <button class="summary-artist-name"${raw(dataAttrs({ action: "jump-to-artist", artist: s.artist }))}>${s.artist}</button>
        <ul>${s.new_releases.map(r => html`<li>${r}</li>`)}</ul>
      </div>
    `)}
  `;
}

function jumpToArtistFromSummary(artistName) {
  const match = (_artistsCache || []).find(a => a.name === artistName);
  if (match) {
    closeCheckPopup();
    closeCheckHistory();
    selectArtist(String(match.id), match.name);
  }
}

function viewNewResults() {
  closeCheckPopup();
  closeCheckHistory();
  filterUnseen.checked = true;
  document.getElementById("filter-hidden").checked = false;
  activeSourceFilter = "";
  // Search/date filters could hide the newly found releases; clear them so
  // "View new" always lands on something useful. Artist/type stay selected.
  activeFeedQuery = "";
  activeWhenFilter = "";
  _syncFeedControls(true);
  updateResetFiltersBtn();
  applyFeedFilterChange();
}

// --- Shared scan completion ---
// Used by the Check Now SSE flow and by the background-check adoption below,
// so a finished scan always lands in the last-scan dropdown, badge and feed.
function recordCompletedScan(scan, { notify = false } = {}) {
  const failed = Array.isArray(scan.failed) ? scan.failed : [];
  const storedFailedCount = scan.failedCount;
  const failedCount = Number.isInteger(storedFailedCount) && storedFailedCount >= 0
    ? storedFailedCount
    : failed.length;
  lastScan = {
    version: LAST_SCAN_VERSION,
    finishedAt: scan.finishedAt || new Date().toISOString(),
    durationSeconds: Number(scan.durationSeconds) || 0,
    artistName: scan.artistName || "",
    summary: Array.isArray(scan.summary) ? scan.summary : [],
    failed: failed,
    failedCount: failedCount,
    failedIds: _normalizeIds(scan.failedIds),
    selectedFailedIds: _normalizeIds(scan.selectedFailedIds),
  };
  _saveLastScan(lastScan);
  _updateCheckHistoryBadge();
  if (checkHistoryDropdown && !checkHistoryDropdown.classList.contains("hidden")) {
    renderCheckHistory();
  }
  updateUnseenBadge();
  loadReleases();
  if (notify) {
    playChime();
    _notifyScanDone(_lastScanTotal(), failedCount);
  }
}

// --- Background checks started from the assistant chat ---
// A check triggered via the assistant keeps running server-side after the chat
// turn ends, and this page never sees its SSE stream. Poll the server for the
// run and mirror its live progress into the regular UI (header indicator,
// check popup, button), then adopt its results when it finishes so they show
// up in the last-scan dropdown, badge and feed like a Check Now scan. The
// adopted run is remembered in localStorage so a reload does not adopt it (or
// chime) twice.
const ADOPTED_RUN_KEY = "mrt_adopted_scan_run";
const BACKGROUND_CHECK_POLL_MS = 3000;
const BACKGROUND_CHECK_MAX_POLLS = 600; // ~30 minutes of polling
let backgroundCheckTimer = null;
let backgroundCheckPolls = 0;
let backgroundCheckToasted = false;

function _adoptedRunMarker(runId, finishedAt) {
  return `${runId}|${finishedAt}`;
}

// Progress mirror for a running assistant check: same visuals the Check Now
// SSE flow produces, driven by /api/check/status instead of the event stream.
function _showBackgroundScanProgress(status) {
  backgroundScanActive = true;
  backgroundScanStatus = status;
  const total = Number(status.total) || 0;
  const completed = total > 0 ? Number(status.completed) || 0 : 0;
  const pct = Math.min(100, Math.round((100 * completed) / total)) || 0;
  const parsed = parseProgressMessage(status.message);
  _updateGlobalScanIndicator(total > 0 ? `Checking ${pct}%` : "Checking…");
  checkBtn.innerHTML = `<span class="check-spinner" aria-hidden="true"></span> Checking…`;
  if (checkPopup.classList.contains("hidden")) return;
  // Clear results and retry controls left over from an earlier UI run.
  summaryBody.innerHTML = "";
  summaryBody.classList.add("hidden");
  if (summaryActions) summaryActions.classList.add("hidden");
  const failedBody = document.getElementById("failed-body");
  if (failedBody) { failedBody.innerHTML = ""; failedBody.classList.add("hidden"); }
  const retryBtn = document.getElementById("retry-failed-btn");
  if (retryBtn) retryBtn.style.display = "none";
  pauseBtn.classList.add("hidden"); // background runs cannot be paused
  popupTitle.textContent = total > 0 ? `Checking… ${pct}%` : "Checking…";
  checkProgressBar.style.width = pct + "%";
  checkProgressBar.classList.remove("done");
  if (checkProgressDetail) {
    checkProgressDetail.textContent = parsed.counter;
    checkProgressDetail.title = parsed.counter;
  }
  checkProgressText.textContent = parsed.detail || status.message || "";
  checkProgressText.title = parsed.detail || status.message || "";
  checkProgressText.className = "check-progress-text";
}

// Called once the run stops: restore button/indicator and, if the popup is
// open, show its finished (or failed) state like the SSE done handler does.
function _endBackgroundScanUi(status) {
  backgroundScanActive = false;
  backgroundScanStatus = null;
  _updateGlobalScanIndicator();
  _updateCheckBtn();
  const summary = Array.isArray(status && status.summary) ? status.summary : [];
  const failed = Array.isArray(status && status.failed) ? status.failed : [];
  const storedFailedCount = status && status.failed_count;
  const failedCount = Number.isInteger(storedFailedCount) && storedFailedCount >= 0
    ? storedFailedCount
    : failed.length;
  lastFailedIds = _normalizeIds(status && status.failed_ids);
  lastFailed = failed;
  if (checkPopup.classList.contains("hidden")) return;
  pauseBtn.classList.add("hidden");
  summaryBody.innerHTML = "";
  summaryBody.classList.add("hidden");
  if (summaryActions) summaryActions.classList.add("hidden");
  const totalNew = summary.reduce(
    (sum, s) => sum + (Array.isArray(s.new_releases) ? s.new_releases.length : 0),
    0
  );
  checkProgressBar.style.width = "100%";
  checkProgressBar.classList.add("done");
  const failedBody = document.getElementById("failed-body");
  const retryBtn = document.getElementById("retry-failed-btn");
  if (failedBody) {
    if (failedCount > 0) {
      const failedText = failed.length
        ? failed.map(n => esc(n)).join(", ")
        : `${failedCount} artist(s)`;
      const remaining = failedCount - failed.length;
      failedBody.innerHTML = `Could not check: ${failedText}${remaining > 0 ? ` (+${remaining} more)` : ""}`;
      failedBody.classList.remove("hidden");
    } else {
      failedBody.innerHTML = "";
      failedBody.classList.add("hidden");
    }
  }
  if (retryBtn) {
    retryBtn.style.display = failedCount > 0 && lastFailedIds.length > 0 ? "" : "none";
  }
  if (status && status.error) {
    popupTitle.textContent = "Check failed";
    checkProgressText.textContent = status.error;
    checkProgressText.className = "check-progress-text error";
    return;
  }
  popupTitle.textContent = "Done!";
  const doneText = `Done — ${totalNew} new release(s).` +
    (failedCount > 0 ? ` ${failedCount} failed.` : "");
  checkProgressText.textContent =
    totalNew === 0 && failedCount === 0 && status && status.message
      ? String(status.message)
      : doneText;
  checkProgressText.className = "check-progress-text" + (failedCount > 0 ? " error" : " done");
  if (totalNew > 0) {
    lastSummary = summary;
    summaryBody.innerHTML = renderSummary(summary);
    summaryBody.classList.remove("hidden");
    if (summaryActions) summaryActions.classList.remove("hidden");
  } else {
    lastSummary = [];
  }
  const partial = failedCount > 0;
  if (typeof pulseInterfaceSound === "function") pulseInterfaceSound(partial ? "warning" : "success");
}

async function _adoptCompletedBackgroundScan(status) {
  if (!status || status.running) return false;
  const runId = Number(status.run_id) || 0;
  const finishedAt = String(status.finished_at || "");
  // Only adopt runs started by the assistant; Check Now scans adopt their own
  // results through their SSE stream.
  if (!runId || !finishedAt || status.source !== "assistant") return false;
  let marker = "";
  try { marker = localStorage.getItem(ADOPTED_RUN_KEY) || ""; } catch { marker = ""; }
  if (marker === _adoptedRunMarker(runId, finishedAt)) return false;
  try {
    localStorage.setItem(ADOPTED_RUN_KEY, _adoptedRunMarker(runId, finishedAt));
  } catch { /* storage disabled; worst case a finished run is adopted twice */ }
  if (status.error) {
    // The run ended with an error: nothing to adopt. The marker above keeps
    // this toast from repeating after a reload.
    showToast(`Assistant check failed — ${status.error}`);
    return false;
  }
  const startedAt = status.started_at ? new Date(status.started_at).getTime() : 0;
  const finishedMs = new Date(finishedAt).getTime();
  const durationSeconds = startedAt && finishedMs > startedAt
    ? Math.round((finishedMs - startedAt) / 1000)
    : 0;
  recordCompletedScan({
    finishedAt,
    durationSeconds,
    artistName: status.scope === "artist" || status.scope === "failed" ? (status.artist_name || "") : "",
    summary: status.summary,
    failed: status.failed,
    failedIds: _normalizeIds(status.failed_ids),
    selectedFailedIds: _normalizeIds(status.selected_failed_ids),
    failedCount: status.failed_count,
  }, { notify: true });
  if (!backgroundCheckToasted) {
    backgroundCheckToasted = true;
    const total = _lastScanTotal();
    showToast(total > 0
      ? `Assistant check finished — ${total} new release${total === 1 ? "" : "s"} found`
      : "Assistant check finished — no new releases");
  }
  return true;
}

function scheduleBackgroundCheckWatch() {
  if (backgroundCheckTimer) return; // already watching
  backgroundCheckPolls = 0;
  const tick = async () => {
    backgroundCheckTimer = null;
    let status = null;
    try {
      status = await api("/api/check/status");
    } catch {
      status = null;
    }
    if (!status) {
      backgroundCheckPolls += 1;
      if (backgroundCheckPolls >= BACKGROUND_CHECK_MAX_POLLS) return; // give up quietly
      backgroundCheckTimer = window.setTimeout(tick, BACKGROUND_CHECK_POLL_MS);
      return;
    }
    if (status.running) {
      // Mirror assistant-started runs into the regular UI; a Check Now scan
      // already drives its own indicator through its SSE stream.
      if (status.source === "assistant") {
        _showBackgroundScanProgress(status);
        if (!backgroundCheckAnnounced) {
          backgroundCheckAnnounced = true;
          showToast("Checking for new releases — progress shows in the header");
        }
      }
      backgroundCheckPolls += 1;
      if (backgroundCheckPolls >= BACKGROUND_CHECK_MAX_POLLS) return; // give up quietly
      backgroundCheckTimer = window.setTimeout(tick, BACKGROUND_CHECK_POLL_MS);
      return;
    }
    if (status.source === "assistant") {
      _endBackgroundScanUi(status);
    }
    await _adoptCompletedBackgroundScan(status);
  };
  tick();
}

_updateCheckHistoryBadge();
// Adopt a background check started from the assistant chat, including one
// that was already running when this page (re)loaded.
scheduleBackgroundCheckWatch();
