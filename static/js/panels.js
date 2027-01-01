// --- Logs Panel ---
const logsPanel = document.getElementById("logs-panel");
const logsContainer = document.getElementById("logs-container");
const assistantPanel = document.getElementById("assistant-panel");
const panelScrim = document.getElementById("panel-scrim");
let logsAutoScroll = true;
let logsRefreshTimer = null;
const LOGS_REFRESH_INTERVAL = 2000; // 2 seconds
let activeLogLevel = "ALL";
let _lastFocusedEl = null;

const DEDUP_DATE_WINDOW_DEFAULT = 1;
const DEDUP_DATE_WINDOW_MAX = 30;
const PORT_DEFAULT = 7070;
const LLM_BASE_URL_DEFAULT = "http://127.0.0.1:11434/v1";
const LLM_TIMEOUT_DEFAULT = 180;
const LLM_TIMEOUT_MIN = 10;
const LLM_TIMEOUT_MAX = 600;
const LLM_MAX_TOKENS_DEFAULT = 4096;
const LLM_MAX_TOKENS_MIN = 256;
const LLM_MAX_TOKENS_MAX = 32768;
const LLM_CONTEXT_WINDOW_DEFAULT = 32768;
const LLM_CONTEXT_WINDOW_MIN = 1024;
const LLM_CONTEXT_WINDOW_MAX = 1000000;
const WEB_SEARCH_BACKEND_DEFAULT = "ddg";
const SEARXNG_URL_DEFAULT = "http://127.0.0.1:8080";
const WEB_SEARCH_BACKENDS = ["ddg", "searxng", "off"];

function normalizeWebSearchBackend(value) {
  const backend = String(value || "").trim().toLowerCase();
  return WEB_SEARCH_BACKENDS.includes(backend) ? backend : WEB_SEARCH_BACKEND_DEFAULT;
}

function normalizeDedupDateWindow(value) {
  const parsed = parseInt(value, 10);
  if (!Number.isFinite(parsed)) return DEDUP_DATE_WINDOW_DEFAULT;
  return Math.max(0, Math.min(parsed, DEDUP_DATE_WINDOW_MAX));
}

function normalizePort(value) {
  const parsed = parseInt(value, 10);
  if (!Number.isFinite(parsed) || parsed < 1024 || parsed > 65535) return PORT_DEFAULT;
  return parsed;
}

function normalizeLlmTimeout(value) {
  const parsed = parseInt(value, 10);
  if (!Number.isFinite(parsed)) return LLM_TIMEOUT_DEFAULT;
  return Math.max(LLM_TIMEOUT_MIN, Math.min(parsed, LLM_TIMEOUT_MAX));
}

function normalizeLlmMaxTokens(value) {
  const parsed = parseInt(value, 10);
  if (!Number.isFinite(parsed)) return LLM_MAX_TOKENS_DEFAULT;
  return Math.max(LLM_MAX_TOKENS_MIN, Math.min(parsed, LLM_MAX_TOKENS_MAX));
}

function normalizeLlmContextWindow(value) {
  const parsed = parseInt(value, 10);
  if (!Number.isFinite(parsed)) return LLM_CONTEXT_WINDOW_DEFAULT;
  return Math.max(LLM_CONTEXT_WINDOW_MIN, Math.min(parsed, LLM_CONTEXT_WINDOW_MAX));
}

function syncLlmMaxTokensEnabled() {
  const toggle = document.getElementById("setting-llm-max-tokens-enabled");
  const input = document.getElementById("setting-llm-max-tokens");
  if (!toggle || !input) return;
  input.disabled = !toggle.checked;
  input.title = toggle.checked
    ? ""
    : "max_tokens is not sent; the server default is used";
}
document.getElementById("setting-llm-max-tokens-enabled")?.addEventListener("change", syncLlmMaxTokensEnabled);

// Side panels sit beside the page on wide screens: the body gains right
// padding the width of the open panel, so the sticky header and main content
// shift into the remaining space instead of being covered. On narrow screens
// they stay fixed overlays with the dimming scrim. Called from every
// open/close path; resize re-runs it so the layout follows the breakpoint.
const SIDE_PANEL_NARROW_MAX = 900;

function updateSidePanels() {
  const open = !logsPanel.classList.contains("hidden") ? "logs"
    : !settingsPanel.classList.contains("hidden") ? "settings"
    : !assistantPanel.classList.contains("hidden") ? "assistant"
    : "";
  const expanded = open !== "" && window.innerWidth > SIDE_PANEL_NARROW_MAX;
  document.body.classList.toggle("side-panel-open", expanded);
  document.body.classList.toggle("panel-logs", expanded && open === "logs");
  document.body.classList.toggle("panel-settings", expanded && open === "settings");
  document.body.classList.toggle("panel-assistant", expanded && open === "assistant");
  panelScrim.classList.toggle("hidden", open === "" || expanded);
  if (open === "settings" && !expanded) settingsPanel.setAttribute("aria-modal", "true");
  else settingsPanel.removeAttribute("aria-modal");
}
window.addEventListener("resize", updateSidePanels);

function restoreSettingsFocus() {
  const target = _lastFocusedEl;
  if (target && target.isConnected && target.getClientRects().length > 0) target.focus();
  else settingsBtn.focus();
}

function closeSidePanels() {
  const wasOpen = !logsPanel.classList.contains("hidden") || !settingsPanel.classList.contains("hidden") || !assistantPanel.classList.contains("hidden");
  const settingsWasOpen = !settingsPanel.classList.contains("hidden");
  logsPanel.classList.add("hidden");
  settingsPanel.classList.add("hidden");
  assistantPanel.classList.add("hidden");
  if (wasOpen && typeof pulseInterfaceSound === "function") pulseInterfaceSound("close");
  stopLogsRefresh();
  updateSidePanels();
  if (settingsWasOpen) restoreSettingsFocus();
  else if (_lastFocusedEl) _lastFocusedEl.focus();
}
window.closeSidePanels = closeSidePanels;

document.getElementById("logs-btn").addEventListener("click", toggleLogsPanel);

function toggleLogsPanel() {
  const hidden = logsPanel.classList.contains("hidden");
  if (hidden) {
    _lastFocusedEl = document.activeElement;
    settingsPanel.classList.add("hidden");
    assistantPanel.classList.add("hidden");
    logsPanel.classList.remove("hidden");
    if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("open");
    updateSidePanels();
    startLogsRefresh();
    logsPanel.querySelector(".popup-close-btn").focus();
  } else {
    logsPanel.classList.add("hidden");
    if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("close");
    stopLogsRefresh();
    updateSidePanels();
  }
}

function setLogLevel(btn) {
  activeLogLevel = btn.dataset.logLevel;
  document.querySelectorAll(".log-filters .chip").forEach(c => c.classList.remove("active"));
  btn.classList.add("active");
  loadLogs();
}

function startLogsRefresh() {
  stopLogsRefresh(); // Clear any existing timer
  loadLogs(); // Load immediately
  logsRefreshTimer = setInterval(() => {
    if (document.hidden) return;
    if (document.getElementById("logs-pause").checked) return;
    loadLogs();
  }, LOGS_REFRESH_INTERVAL);
}

function stopLogsRefresh() {
  if (logsRefreshTimer) {
    clearInterval(logsRefreshTimer);
    logsRefreshTimer = null;
  }
}

async function loadLogs() {
  try {
    const logs = await api("/api/logs?limit=200");
    const q = (document.getElementById("logs-search").value || "").toLowerCase();
    const filtered = logs.filter(l =>
      (activeLogLevel === "ALL" || l.level === activeLogLevel || (activeLogLevel === "WARN" && l.level === "WARNING")) &&
      (!q || `${l.message} ${l.artist || ""} ${l.detail || ""}`.toLowerCase().includes(q))
    );
    const newHtml = filtered.map(l => renderLogEntry(l)).join("") || '<p class="status-msg">No logs match.</p>';
    // Only update if content changed to avoid unnecessary DOM work
    if (logsContainer.dataset.html !== newHtml) {
      logsContainer.dataset.html = newHtml;
      logsContainer.innerHTML = newHtml;
      if (logsAutoScroll) {
        logsContainer.scrollTop = logsContainer.scrollHeight;
      }
    }
  } catch {
    // silent fail
  }
}

function renderLogEntry(log) {
  const parts = log.timestamp.split("T");
  const time = parts[1] ? parts[1].slice(0, 8) : "";
  const artistPart = log.artist ? html`<span class="log-artist">[${log.artist}]</span>` : "";
  return html`
    <div class="log-entry">
      <span class="log-timestamp">${time}</span>
      <span class="log-level ${log.level}">${log.level}</span>
      ${artistPart}
      <span class="log-message">${log.message}</span>
      ${log.detail ? html`<span class="log-message"> — ${log.detail}</span>` : ""}
    </div>
  `;
}

async function clearLogs() {
  try {
    await apiRaw("/api/logs/clear", { method: "POST", allowError: true });
    logsContainer.innerHTML = "";
  } catch {
    // silent fail
  }
}

// Auto-scroll when user scrolls to bottom
logsContainer.addEventListener("scroll", () => {
  const atBottom = logsContainer.scrollHeight - logsContainer.scrollTop - logsContainer.clientHeight < 50;
  logsAutoScroll = atBottom;
});

// --- Settings Panel ---
const settingsPanel = document.getElementById("settings-panel");
const settingsBtn = document.getElementById("settings-btn");
const settingsStatus = document.getElementById("settings-status");

settingsBtn.addEventListener("click", toggleSettingsPanel);

function toggleSettingsPanel() {
  const hidden = settingsPanel.classList.contains("hidden");
  if (hidden) {
    const active = document.activeElement;
    _lastFocusedEl = active && active.getClientRects().length > 0 ? active : settingsBtn;
    logsPanel.classList.add("hidden");
    assistantPanel.classList.add("hidden");
    stopLogsRefresh();
    settingsPanel.classList.remove("hidden");
    if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("open");
    updateSidePanels();
    loadSettings();
    settingsPanel.querySelector(".popup-close-btn").focus();
  } else {
    settingsPanel.classList.add("hidden");
    if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("close");
    updateSidePanels();
    restoreSettingsFocus();
  }
}

// Close settings when clicking outside — overlay mode only. When the panel
// sits beside the page, clicking the content shouldn't dismiss it.
document.addEventListener("click", e => {
  if (!settingsPanel.classList.contains("hidden")) {
    // This shortcut lives in the assistant panel and opens Settings during
    // the same click; don't immediately treat it as an outside click.
    if (e.target.closest && e.target.closest('[data-action="assistant-open-settings"]')) return;
    if (window.innerWidth > SIDE_PANEL_NARROW_MAX) return;
    if (!settingsPanel.contains(e.target) && !settingsBtn.contains(e.target)) {
      settingsPanel.classList.add("hidden");
      if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("close");
      updateSidePanels();
      restoreSettingsFocus();
    }
  }
});

// Narrow screens use Settings as a modal overlay. Keep Tab navigation inside it,
// including wrapping at both ends; the wide side-panel layout remains nonmodal.
document.addEventListener("keydown", e => {
  if (e.key !== "Tab" || settingsPanel.classList.contains("hidden") || window.innerWidth > SIDE_PANEL_NARROW_MAX) return;
  const focusable = Array.from(settingsPanel.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])'
  )).filter(el => el.tabIndex >= 0 && el.getClientRects().length > 0);
  if (!focusable.length) {
    e.preventDefault();
    return;
  }
  const activeIndex = focusable.indexOf(document.activeElement);
  if (activeIndex === -1) {
    e.preventDefault();
    (e.shiftKey ? focusable[focusable.length - 1] : focusable[0]).focus();
  } else if (e.shiftKey && activeIndex === 0) {
    e.preventDefault();
    focusable[focusable.length - 1].focus();
  } else if (!e.shiftKey && activeIndex === focusable.length - 1) {
    e.preventDefault();
    focusable[0].focus();
  }
});

async function loadSettings() {
  const currentPortEl = document.getElementById("setting-port-current");
  // Calendar settings are parked while CALENDAR_ENABLED (feed.js) is false.
  const calSection = document.getElementById("settings-calendar-section");
  if (calSection) calSection.style.display = CALENDAR_ENABLED ? "" : "none";
  if (currentPortEl) currentPortEl.textContent = window.location.port || window.location.host;
  let loadedSettings = null;
  try {
    const settings = await api("/api/settings");
    loadedSettings = settings;
    // Default: MB/iTunes/SoundCloud enabled; Bandcamp and Deezer opt-in (off); dedup off
    _sourceEnabled = {
      musicbrainz: settings.source_musicbrainz !== "0",
      itunes: settings.source_itunes !== "0",
      bandcamp: settings.source_bandcamp === "1",
      soundcloud: settings.source_soundcloud !== "0",
      deezer: settings.source_deezer === "1",
    };
    document.getElementById("setting-startup-refresh").checked = settings.startup_refresh === "1";
    document.getElementById("setting-startup-dedup").checked = settings.startup_dedup === "1";
    document.getElementById("setting-startup-artist-all").checked = settings.startup_artist_filter !== "favorites";
    document.getElementById("setting-startup-artist-favorites").checked = settings.startup_artist_filter === "favorites";
    document.getElementById("setting-dedup-date-window").value =
      normalizeDedupDateWindow(settings.dedup_date_window);
    document.getElementById("setting-port").value = normalizePort(settings.port);
    const calendarReminder = settings.calendar_reminder || "none";
    document.getElementById("setting-cal-reminder-day-before").checked =
      calendarReminder === "day_before" || calendarReminder === "both";
    document.getElementById("setting-cal-reminder-release-day").checked =
      calendarReminder === "release_day" || calendarReminder === "both";
    document.getElementById("setting-llm-base-url").value =
      settings.llm_base_url || LLM_BASE_URL_DEFAULT;
    document.getElementById("setting-llm-model").value = settings.llm_model || "";
    // Never prefill the saved API key; blank means "keep the saved key".
    const llmKeyEl = document.getElementById("setting-llm-api-key");
    llmKeyEl.value = "";
    llmKeyEl.placeholder = settings.llm_api_key_set === "1"
      ? "Saved — leave blank to keep"
      : "Not needed for local servers";
    document.getElementById("setting-llm-timeout").value =
      normalizeLlmTimeout(settings.llm_timeout);
    document.getElementById("setting-llm-max-tokens").value =
      normalizeLlmMaxTokens(settings.llm_max_tokens);
    document.getElementById("setting-llm-max-tokens-enabled").checked =
      settings.llm_max_tokens_enabled !== "0";
    syncLlmMaxTokensEnabled();
    document.getElementById("setting-llm-context-window").value =
      normalizeLlmContextWindow(settings.llm_context_window);
    document.getElementById("setting-llm-note-backfill").checked =
      settings.llm_note_backfill === "1";
    document.getElementById("setting-web-search-backend").value =
      normalizeWebSearchBackend(settings.web_search_backend);
    document.getElementById("setting-searxng-url").value =
      settings.searxng_url || SEARXNG_URL_DEFAULT;
    document.getElementById("setting-webhook-url").value = settings.webhook_url || "";
    // Never prefill the secret: the field stays blank, saveSettings sends it
    // only when the user actually types something.
    const webhookSecretEl = document.getElementById("setting-webhook-secret");
    webhookSecretEl.value = "";
    webhookSecretEl.placeholder = settings.webhook_secret_set === "1"
      ? "Saved — leave blank to keep"
      : "Sent as X-Webhook-Secret header";
    document.getElementById("setting-webhook-on-scan").checked =
      settings.webhook_on_scan === "1";
    document.getElementById("setting-webhook-release-day").checked =
      settings.webhook_release_day === "1";
    document.getElementById("setting-llm-dedup-suggestions").checked =
      settings.llm_dedup_suggestions === "1";
  } catch {
    // On error, default to the same initial state as a fresh install
    _sourceEnabled = {
      musicbrainz: true,
      itunes: true,
      bandcamp: false,
      soundcloud: true,
      deezer: false,
    };
    document.getElementById("setting-startup-refresh").checked = false;
    document.getElementById("setting-startup-dedup").checked = false;
    document.getElementById("setting-startup-artist-all").checked = true;
    document.getElementById("setting-startup-artist-favorites").checked = false;
    document.getElementById("setting-dedup-date-window").value = DEDUP_DATE_WINDOW_DEFAULT;
    document.getElementById("setting-port").value = PORT_DEFAULT;
    document.getElementById("setting-cal-reminder-day-before").checked = false;
    document.getElementById("setting-cal-reminder-release-day").checked = false;
    document.getElementById("setting-llm-base-url").value = LLM_BASE_URL_DEFAULT;
    document.getElementById("setting-llm-model").value = "";
    document.getElementById("setting-llm-api-key").value = "";
    document.getElementById("setting-llm-api-key").placeholder = "Not needed for local servers";
    document.getElementById("setting-llm-timeout").value = LLM_TIMEOUT_DEFAULT;
    document.getElementById("setting-llm-max-tokens").value = LLM_MAX_TOKENS_DEFAULT;
    document.getElementById("setting-llm-max-tokens-enabled").checked = true;
    syncLlmMaxTokensEnabled();
    document.getElementById("setting-llm-note-backfill").checked = false;
    document.getElementById("setting-web-search-backend").value = WEB_SEARCH_BACKEND_DEFAULT;
    document.getElementById("setting-searxng-url").value = SEARXNG_URL_DEFAULT;
    document.getElementById("setting-webhook-url").value = "";
    document.getElementById("setting-webhook-secret").value = "";
    document.getElementById("setting-webhook-secret").placeholder = "Sent as X-Webhook-Secret header";
    document.getElementById("setting-webhook-on-scan").checked = false;
    document.getElementById("setting-webhook-release-day").checked = false;
    document.getElementById("setting-llm-dedup-suggestions").checked = false;
  }
  await loadThemeSettings(loadedSettings || undefined);
  loadDedupRules();
  loadExplicitMap();
  loadSourcePriority();
  if (typeof loadAssistantStatus === "function") loadAssistantStatus();
  if (typeof loadAiDedupSuggestions === "function") loadAiDedupSuggestions();
}

// --- Title ignore rules (dedup) ---
let _dedupRules = [];

async function loadDedupRules() {
  const listEl = document.getElementById("dedup-list");
  try {
    const data = await api("/api/settings/dedup-ignores");
    _dedupRules = Array.isArray(data.ignores) ? data.ignores : [];
  } catch {
    _dedupRules = [];
  }
  renderDedupList();
}

function renderDedupList() {
  const listEl = document.getElementById("dedup-list");
  if (!listEl) return;
  if (!_dedupRules.length) {
    listEl.innerHTML = '<p class="dedup-empty">No rules — every title difference counts as a different release.</p>';
    return;
  }
  listEl.innerHTML = html`${_dedupRules.map((rule, i) => html`
    <div class="dedup-card">
      <span class="dedup-text" title="${rule}"><span class="dedup-quote">“</span>${rule}<span class="dedup-quote">”</span></span>
      <button class="dedup-remove"${raw(dataAttrs({ action: "remove-dedup-rule", index: i }))} aria-label="Remove ignore rule ${rule}" title="Remove">${uiIcon("remove")}</button>
    </div>
  `)}`;
}

async function persistDedupRules(statusMsg) {
  const statusEl = document.getElementById("dedup-rules-status");
  try {
    const data = await api("/api/settings/dedup-ignores", {
      method: "PUT",
      json: { ignores: _dedupRules },
    });
    if (data.status !== "ok") throw new Error(data.message || "save failed");
    _dedupRules = data.ignores;
    renderDedupList();
    if (statusEl) {
      statusEl.textContent = statusMsg || "Saved ✓ — run Dedup to apply";
      statusEl.className = "settings-status success";
      clearTimeout(persistDedupRules._t);
      persistDedupRules._t = setTimeout(() => { statusEl.textContent = ""; statusEl.className = "settings-status"; }, 2500);
    }
  } catch (err) {
    if (statusEl) {
      statusEl.textContent = "Error saving rules";
      statusEl.className = "settings-status error";
    }
  }
}

function addDedupRule() {
  const input = document.getElementById("dedup-input");
  const raw = input.value || "";
  if (!raw.trim()) return;
  // Preserve leading space (' - Single' needs it); drop trailing whitespace only
  const value = raw.replace(/\s+$/, "");
  if (_dedupRules.some(r => r.trim().toLowerCase() === value.trim().toLowerCase())) {
    input.select();
    return;
  }
  _dedupRules.push(value);
  input.value = "";
  input.focus();
  persistDedupRules("Added ✓ — run Dedup to apply");
}

function removeDedupRule(idx) {
  _dedupRules.splice(idx, 1);
  persistDedupRules("Removed ✓ — run Dedup to apply");
}

document.getElementById("dedup-input").addEventListener("keydown", e => {
  if (e.key === "Enter") addDedupRule();
});

// --- Explicit word mappings (censored -> clean) ---
let _explicitMap = [];

async function loadExplicitMap() {
  try {
    const data = await api("/api/settings/explicit-map");
    _explicitMap = Array.isArray(data.mappings) ? data.mappings : [];
  } catch {
    _explicitMap = [];
  }
  renderExplicitMap();
}

function renderExplicitMap() {
  const listEl = document.getElementById("explicit-list");
  if (!listEl) return;
  if (!_explicitMap.length) {
    listEl.innerHTML = '<p class="dedup-empty">No mappings — censored and explicit titles compare as different releases.</p>';
    return;
  }
  listEl.innerHTML = html`${_explicitMap.map((pair, i) => html`
    <div class="dedup-card">
      <span class="dedup-text" title="${pair[0]} → ${pair[1]}"><span class="dedup-quote">“</span>${pair[0]}<span class="dedup-quote">”</span> <span class="dedup-map-arrow">→</span> <span class="dedup-quote">“</span>${pair[1]}<span class="dedup-quote">”</span></span>
      <button class="dedup-remove"${raw(dataAttrs({ action: "remove-explicit-map", index: i }))} aria-label="Remove mapping ${pair[0]}" title="Remove">${uiIcon("remove")}</button>
    </div>
  `)}`;
}

async function persistExplicitMap(statusMsg) {
  const statusEl = document.getElementById("explicit-status");
  try {
    const data = await api("/api/settings/explicit-map", {
      method: "PUT",
      json: { mappings: _explicitMap },
    });
    if (data.status !== "ok") throw new Error(data.message || "save failed");
    _explicitMap = data.mappings;
    renderExplicitMap();
    if (statusEl) {
      statusEl.textContent = statusMsg || "Saved ✓ — run Dedup to apply";
      statusEl.className = "settings-status success";
      clearTimeout(persistExplicitMap._t);
      persistExplicitMap._t = setTimeout(() => { statusEl.textContent = ""; statusEl.className = "settings-status"; }, 2500);
    }
  } catch (err) {
    if (statusEl) {
      statusEl.textContent = "Error saving mappings";
      statusEl.className = "settings-status error";
    }
  }
}

function addExplicitMapRule() {
  const censoredEl = document.getElementById("explicit-censored-input");
  const cleanEl = document.getElementById("explicit-clean-input");
  const censored = (censoredEl.value || "").trim();
  const clean = (cleanEl.value || "").trim();
  const statusEl = document.getElementById("explicit-status");
  if (!censored || !clean) return;
  if (!censored.includes("*")) {
    if (statusEl) {
      statusEl.textContent = "Censored form needs a * wildcard";
      statusEl.className = "settings-status error";
    }
    censoredEl.focus();
    return;
  }
  if (clean.includes("*")) {
    if (statusEl) {
      statusEl.textContent = "Clean word must not contain *";
      statusEl.className = "settings-status error";
    }
    cleanEl.focus();
    return;
  }
  if (_explicitMap.some(p => p[0].toLowerCase() === censored.toLowerCase())) {
    censoredEl.select();
    return;
  }
  _explicitMap.push([censored, clean]);
  censoredEl.value = "";
  cleanEl.value = "";
  censoredEl.focus();
  persistExplicitMap("Added ✓ — run Dedup to apply");
}

function removeExplicitMapRule(idx) {
  _explicitMap.splice(idx, 1);
  persistExplicitMap("Removed ✓ — run Dedup to apply");
}

document.getElementById("explicit-censored-input").addEventListener("keydown", e => {
  if (e.key === "Enter") addExplicitMapRule();
});
document.getElementById("explicit-clean-input").addEventListener("keydown", e => {
  if (e.key === "Enter") addExplicitMapRule();
});

// --- Source priority (dedup survivor order) ---
const SOURCE_PRIORITY_LABELS = {
  musicbrainz: "MusicBrainz",
  itunes: "Apple Music",
  bandcamp: "Bandcamp",
  soundcloud: "SoundCloud",
  deezer: "Deezer",
};
const SOURCE_PRIORITY_DEFAULTS = ["musicbrainz", "itunes", "bandcamp", "soundcloud", "deezer"];
let _sourcePriority = [...SOURCE_PRIORITY_DEFAULTS];
let _sourcePriorityDefaults = [...SOURCE_PRIORITY_DEFAULTS];
let _sourcePrioritySaving = false;
// Source checkboxes are rendered as part of the priority list so both
// settings share one compact row per platform. Keep their state here so
// reordering can re-render the list without losing unsaved toggle changes.
let _sourceEnabled = {
  musicbrainz: true,
  itunes: true,
  bandcamp: false,
  soundcloud: true,
  deezer: false,
};
function _syncSourceEnabledFromDom() {
  for (const source of Object.keys(SOURCE_PRIORITY_LABELS)) {
    const el = document.getElementById(`source-${source}`);
    if (el) _sourceEnabled[source] = !!el.checked;
  }
}

async function loadSourcePriority() {
  try {
    const data = await api("/api/settings/source-priority");
    _sourcePriority = Array.isArray(data.priority) ? data.priority : [...SOURCE_PRIORITY_DEFAULTS];
    _sourcePriorityDefaults = Array.isArray(data.defaults) ? data.defaults : [...SOURCE_PRIORITY_DEFAULTS];
  } catch {
    _sourcePriority = [...SOURCE_PRIORITY_DEFAULTS];
    _sourcePriorityDefaults = [...SOURCE_PRIORITY_DEFAULTS];
  }
  renderSourcePriority();
}

function renderSourcePriority() {
  const listEl = document.getElementById("source-priority-list");
  if (!listEl) return;
  const resetBtn = document.getElementById("source-priority-reset-btn");
  if (resetBtn) resetBtn.disabled = _sourcePrioritySaving;
  listEl.innerHTML = html`${_sourcePriority.map((source, i) => {
    const label = SOURCE_PRIORITY_LABELS[source] || source;
    const enabled = _sourceEnabled[source] === true;
    const upDisabled = _sourcePrioritySaving || i === 0;
    const downDisabled = _sourcePrioritySaving || i === _sourcePriority.length - 1;
    return html`
      <div class="priority-card source-card" role="listitem">
        <span class="priority-rank" aria-hidden="true">${i + 1}</span>
        <label class="priority-source-toggle" for="source-${source}">
          <input type="checkbox" id="source-${source}" data-change-action="save-settings"${raw(enabled ? " checked" : "")}>
          <span class="priority-name">${sourceIcon(source, 16)} ${label}</span>
        </label>
        <span class="priority-controls">
          <button type="button" class="priority-move"${raw(dataAttrs({ action: "move-source-priority", index: i, dir: -1 }))} aria-label="Move ${label} up" title="Move up"${raw(upDisabled ? " disabled" : "")}>${uiIcon("arrow-u")}</button>
          <button type="button" class="priority-move"${raw(dataAttrs({ action: "move-source-priority", index: i, dir: 1 }))} aria-label="Move ${label} down" title="Move down"${raw(downDisabled ? " disabled" : "")}>${uiIcon("arrow-down")}</button>
        </span>
      </div>`;
  })}`;
}

function setSourcePriorityStatus(text, kind) {
  const statusEl = document.getElementById("source-priority-status");
  if (!statusEl) return;
  statusEl.textContent = text || "";
  statusEl.className = kind ? `settings-status ${kind}` : "settings-status";
}

function moveSourcePriority(index, dir) {
  if (_sourcePrioritySaving) return;
  const target = index + dir;
  if (index < 0 || index >= _sourcePriority.length) return;
  if (target < 0 || target >= _sourcePriority.length) return;
  const next = _sourcePriority.slice();
  [next[index], next[target]] = [next[target], next[index]];
  persistSourcePriority(next, "Saved");
}

function resetSourcePriority() {
  if (_sourcePrioritySaving) return;
  persistSourcePriority(_sourcePriorityDefaults.slice(), "Reset to default");
}

async function persistSourcePriority(nextOrder, statusMsg) {
  if (_sourcePrioritySaving) return;
  _sourcePriority = nextOrder.slice();
  _sourcePrioritySaving = true;
  renderSourcePriority();
  setSourcePriorityStatus("Applying...", "");
  try {
    const data = await api("/api/settings/source-priority", {
      method: "PUT",
      json: { priority: _sourcePriority },
    });
    if (!data || data.status !== "ok") {
      throw new Error((data && data.message) || "save failed");
    }
    _sourcePriority = Array.isArray(data.priority) ? data.priority : _sourcePriority;
    _sourcePrioritySaving = false;
    renderSourcePriority();
    const dedupe = data.dedupe || {};
    const detail = ` - hid ${dedupe.hidden || 0}, restored ${dedupe.restored || 0}`;
    setSourcePriorityStatus((statusMsg || "Saved") + detail, "success");
    clearTimeout(persistSourcePriority._t);
    persistSourcePriority._t = setTimeout(() => setSourcePriorityStatus("", ""), 4000);
    if (typeof loadReleases === "function") loadReleases();
  } catch (err) {
    _sourcePrioritySaving = false;
    setSourcePriorityStatus(
      (err && err.message) ? `Error saving priority: ${err.message}` : "Error saving priority",
      "error"
    );
    await loadSourcePriority();
  }
}

async function saveSettings(auto = false) {
  const dateWindowEl = document.getElementById("setting-dedup-date-window");
  const dateWindow = normalizeDedupDateWindow(dateWindowEl.value);
  dateWindowEl.value = String(dateWindow);
  const portEl = document.getElementById("setting-port");
  const port = normalizePort(portEl.value);
  portEl.value = String(port);
  const reminderDayBefore = document.getElementById("setting-cal-reminder-day-before").checked;
  const reminderReleaseDay = document.getElementById("setting-cal-reminder-release-day").checked;
  const calendarReminder = reminderDayBefore && reminderReleaseDay
    ? "both"
    : reminderDayBefore
      ? "day_before"
      : reminderReleaseDay
        ? "release_day"
        : "none";
  const llmTimeoutEl = document.getElementById("setting-llm-timeout");
  const llmTimeout = normalizeLlmTimeout(llmTimeoutEl.value);
  llmTimeoutEl.value = String(llmTimeout);
  const llmMaxTokensEl = document.getElementById("setting-llm-max-tokens");
  const llmMaxTokens = normalizeLlmMaxTokens(llmMaxTokensEl.value);
  llmMaxTokensEl.value = String(llmMaxTokens);
  const llmMaxTokensEnabled = document.getElementById("setting-llm-max-tokens-enabled").checked;
  syncLlmMaxTokensEnabled();
  const llmContextWindowEl = document.getElementById("setting-llm-context-window");
  const llmContextWindow = normalizeLlmContextWindow(llmContextWindowEl.value);
  llmContextWindowEl.value = String(llmContextWindow);
  _syncSourceEnabledFromDom();
  const settings = {
    source_musicbrainz: _sourceEnabled.musicbrainz ? "1" : "0",
    source_itunes: _sourceEnabled.itunes ? "1" : "0",
    source_bandcamp: _sourceEnabled.bandcamp ? "1" : "0",
    source_soundcloud: _sourceEnabled.soundcloud ? "1" : "0",
    source_deezer: _sourceEnabled.deezer ? "1" : "0",
    startup_refresh: document.getElementById("setting-startup-refresh").checked ? "1" : "0",
    startup_dedup: document.getElementById("setting-startup-dedup").checked ? "1" : "0",
    startup_artist_filter: document.getElementById("setting-startup-artist-favorites").checked ? "favorites" : "all",
    dedup_date_window: String(dateWindow),
    port: String(port),
    calendar_reminder: calendarReminder,
    llm_base_url: (document.getElementById("setting-llm-base-url").value || "").trim(),
    llm_model: (document.getElementById("setting-llm-model").value || "").trim(),
    llm_timeout: String(llmTimeout),
    llm_max_tokens: String(llmMaxTokens),
    llm_max_tokens_enabled: llmMaxTokensEnabled ? "1" : "0",
    llm_context_window: String(llmContextWindow),
    llm_note_backfill: document.getElementById("setting-llm-note-backfill").checked ? "1" : "0",
    web_search_backend: normalizeWebSearchBackend(document.getElementById("setting-web-search-backend").value),
    searxng_url: (document.getElementById("setting-searxng-url").value || "").trim(),
    webhook_url: (document.getElementById("setting-webhook-url").value || "").trim(),
    webhook_on_scan: document.getElementById("setting-webhook-on-scan").checked ? "1" : "0",
    webhook_release_day: document.getElementById("setting-webhook-release-day").checked ? "1" : "0",
    llm_dedup_suggestions: document.getElementById("setting-llm-dedup-suggestions").checked ? "1" : "0",
  };
  const llmApiKey = (document.getElementById("setting-llm-api-key").value || "").trim();
  if (llmApiKey) settings.llm_api_key = llmApiKey;
  const webhookSecretEl = document.getElementById("setting-webhook-secret");
  const webhookSecret = (webhookSecretEl.value || "").trim();
  if (webhookSecret) settings.webhook_secret = webhookSecret;

  try {
    await apiRaw("/api/settings", { method: "POST", json: settings });
    const llmKeySaved = document.getElementById("setting-llm-api-key");
    if (llmKeySaved && llmKeySaved.value.trim()) {
      llmKeySaved.value = "";
      llmKeySaved.placeholder = "Saved — leave blank to keep";
    }
    if (webhookSecretEl && webhookSecretEl.value.trim()) {
      webhookSecretEl.value = "";
      webhookSecretEl.placeholder = "Saved — leave blank to keep";
    }
    settingsStatus.textContent = auto ? "Saved ✓" : "Saved";
    settingsStatus.className = "settings-status success";
    clearTimeout(saveSettings._t);
    saveSettings._t = setTimeout(() => { settingsStatus.textContent = ""; settingsStatus.className = "settings-status"; }, 2000);
    // Source toggles affect the Artists tab immediately - refresh icons/pills
    await refreshEnabledSources();
    if (typeof loadArtists === "function") loadArtists();
    if (_lastSearchResults.length && typeof renderSearchPage === "function") renderSearchPage();
    if (typeof loadAssistantStatus === "function") loadAssistantStatus();
  } catch (err) {
    settingsStatus.textContent = "Error saving";
    settingsStatus.className = "settings-status error";
  }
}

async function runDedup() {
  const status = document.getElementById("dedup-status");
  status.textContent = "Running...";
  status.className = "settings-status";
  try {
    const data = await api("/api/dedup", { method: "POST" });
    const hidden = data.hidden || 0;
    const restored = data.restored || 0;
    const totalHidden = data.total_hidden || 0;
    let detail = `Hidden ${hidden} duplicate(s) this run · ${totalHidden} total hidden`;
    if (restored) detail += ` · restored ${restored}`;
    status.textContent = detail;
    status.className = "settings-status success";
    showToast(`Dedup: ${detail}`, hidden ? "View feed" : null, hidden ? () => applyFeedFilterChange() : null);
    loadReleases();
    setTimeout(() => { status.textContent = ""; status.className = "settings-status"; }, 3000);
  } catch (err) {
    status.textContent = "Error";
    status.className = "settings-status error";
  }
}

// --- Webhook test ---
async function testWebhook() {
  const status = document.getElementById("webhook-test-status");
  status.textContent = "Sending...";
  status.className = "settings-status";
  try {
    const resp = await apiRaw("/api/webhook/test", { method: "POST", allowError: true });
    const data = await resp.json().catch(() => null);
    if (resp.ok) {
      const http = data && data.http_status ? data.http_status : resp.status;
      status.textContent = `Delivered (HTTP ${http}) ✓`;
      status.className = "settings-status success";
    } else {
      status.textContent = (data && data.message) || `Failed (HTTP ${resp.status})`;
      status.className = "settings-status error";
    }
  } catch {
    status.textContent = "Network error";
    status.className = "settings-status error";
  }
  clearTimeout(testWebhook._t);
  testWebhook._t = setTimeout(() => {
    status.textContent = "";
    status.className = "settings-status";
  }, 5000);
}

// --- AI dedup suggestions ---
let _aiDedupPollTimer = null;

function setAiDedupStatus(text, kind) {
  const status = document.getElementById("ai-dedup-status");
  if (!status) return;
  status.textContent = text;
  status.className = kind ? `settings-status ${kind}` : "settings-status";
}

function startAiDedupPoll() {
  if (_aiDedupPollTimer) return;
  _aiDedupPollTimer = setInterval(() => {
    if (document.hidden) return;
    loadAiDedupSuggestions();
  }, 3000);
}

function stopAiDedupPoll() {
  if (_aiDedupPollTimer) {
    clearInterval(_aiDedupPollTimer);
    _aiDedupPollTimer = null;
  }
}

async function loadAiDedupSuggestions() {
  let data;
  try {
    data = await api("/api/dedup-suggestions");
  } catch {
    return;
  }
  const btn = document.getElementById("ai-dedup-btn");
  if (btn) btn.disabled = !!data.running;
  if (data.running) {
    setAiDedupStatus("Running...", "");
    startAiDedupPoll();
    return;
  }
  stopAiDedupPoll();
  const summary = data.summary;
  if (summary && summary.error) {
    setAiDedupStatus(`Error: ${summary.error}`, "error");
  } else if (summary) {
    setAiDedupStatus("Last run finished.", "success");
  }
}

async function runAiDedup() {
  const btn = document.getElementById("ai-dedup-btn");
  if (btn) btn.disabled = true;
  try {
    const data = await api("/api/dedup-suggestions/run", { method: "POST" });
    if (data.status === "error") {
      setAiDedupStatus(data.message || "Could not start.", "error");
      if (btn) btn.disabled = false;
      return;
    }
    await loadAiDedupSuggestions();
  } catch {
    setAiDedupStatus("Network error", "error");
    if (btn) btn.disabled = false;
  }
}
