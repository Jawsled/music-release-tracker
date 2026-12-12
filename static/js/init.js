// --- Init ---
restoreFeedFilters();     // apply saved feed filters before the first load

// On a plain "#/feed" load, encode the restored filters into the current
// history entry (without adding one) so Back/Forward has a baseline. If the URL
// already carries filters (reload, bookmark, shared link), those win.
if (getRoute() === "feed" && !parseHash().params.toString()) {
  const hash = feedFilterHash();
  if (location.hash !== hash) history.replaceState(history.state, "", hash);
}

const { route: initialRoute, params: initialParams } = parseHash();
navigateTo(initialRoute, initialParams);   // sets the initial tab and loads its data
updateUnseenBadge();
loadSettings();
refreshEnabledSources();
updateResetFiltersBtn();
document.getElementById("filter-hidden").addEventListener("change", updateResetFiltersBtn);