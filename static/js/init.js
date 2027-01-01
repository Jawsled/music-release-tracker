// --- Init ---
restoreFeedFilters();     // apply saved feed filters before the first load
initThemeUI();            // theme picker + custom color editor (themes.js)
initInterfaceSoundAttributes();
bindInterfaceSoundOutcomes();
void initInterfaceSounds(); // optional synthesized UI layer; completion chime stays separate
(async () => {
await applyStartupArtistFilter();  // startup landing preference (Favourites vs All)

// On a plain "#/feed" load, encode the restored filters into the current
// history entry (without adding one) so Back/Forward has a baseline. If the URL
// already carries filters (reload, bookmark, shared link), those win.
if (getRoute() === "feed" && !parseHash().params.toString()) {
  const hash = feedFilterHash();
  if (location.hash !== hash) history.replaceState(history.state, "", hash);
}

const { route: initialRoute, params: initialParams } = parseHash();
navigateTo(initialRoute, initialParams);   // sets the initial tab and loads its data
// MusicBrainz redirects back here with ?mb_submit=…&release_mbid=…; the server
// already recorded the submission and injected the outcome for a toast.
if (typeof handleMbSubmitReturn === "function") {
  handleMbSubmitReturn(window.__MB_SUBMIT_RETURN__);
}
updateUnseenBadge();
loadSettings();
refreshEnabledSources();
updateResetFiltersBtn();
document.getElementById("filter-hidden").addEventListener("change", updateResetFiltersBtn);

// --- Keyboard shortcuts ---
// Skip while typing or when a modal is open. Escape/panel closing is handled
// by the feed/check listeners; these are the global jump/action keys.
document.addEventListener("keydown", e => {
  if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
  const target = e.target;
  if (target && (
    target.tagName === "INPUT" || target.tagName === "TEXTAREA" ||
    target.tagName === "SELECT" || target.isContentEditable
  )) return;
  const modalOpen = ["confirm-modal", "artwork-modal", "link-source-modal", "calendar-modal", "mb-submit-modal"].some(id => {
    const el = document.getElementById(id);
    return el && !el.classList.contains("hidden");
  });
  if (modalOpen) return;

  const route = parseHash().route;
  const logsOpen = !logsPanel.classList.contains("hidden");
  const settingsOpen = !settingsPanel.classList.contains("hidden");
  const assistantOpen = typeof assistantPanel !== "undefined" && assistantPanel
    ? !assistantPanel.classList.contains("hidden")
    : false;
  const panelOpen = logsOpen || settingsOpen || assistantOpen;

  if (e.key === "/") {
    let input = null;
    if (logsOpen) input = document.getElementById("logs-search");
    else if (settingsOpen || assistantOpen) return;
    else if (route === "artists") input = document.getElementById("artist-search-input");
    else input = document.getElementById("feed-search-input");
    if (input) {
      e.preventDefault();
      input.focus();
      if (typeof input.select === "function") input.select();
    }
  } else if (e.key === "c" || e.key === "C") {
    if (route !== "feed" || panelOpen) return;
    e.preventDefault();
    toggleCheckPopup();
  } else if (e.key === "1" || e.key === "2") {
    if (panelOpen) return;
    if (e.key === "1") {
      const hash = feedFilterHash();
      if (location.hash !== hash) location.hash = hash;
    } else if (route !== "artists") {
      location.hash = "#/artists";
    }
  } else if (e.key === "?") {
    e.preventDefault();
    showToast("Shortcuts: / focus search · c check feed · 1 Feed · 2 Artists · Esc close popups", null, null, 8000);
  }
});
})();