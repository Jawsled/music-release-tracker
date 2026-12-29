// --- Hash router ---
const navLinks = document.querySelectorAll(".nav-link");
const tabContents = document.querySelectorAll(".tab-content");

// Parse the hash into a route plus its query string. Feed filter state lives
// there (#/feed?artist=…&type=…&unseen=1&hidden=1), so Back/Forward and reloads
// reproduce exactly what the user was looking at.
function parseHash() {
  const hash = location.hash.replace(/^#\/?/, "");
  const qIdx = hash.indexOf("?");
  const path = qIdx === -1 ? hash : hash.slice(0, qIdx);
  const query = qIdx === -1 ? "" : hash.slice(qIdx + 1);
  return {
    route: ["feed", "artists"].includes(path) ? path : "feed",
    params: new URLSearchParams(query),
  };
}

function navigateTo(route, params) {
  if (!route) route = "feed";
  tabContents.forEach(c => c.classList.remove("active"));
  navLinks.forEach(l => l.classList.remove("active"));
  const section = document.getElementById(`tab-${route}`);
  if (section) section.classList.add("active");
  const link = document.querySelector(`.nav-link[data-route="${route}"]`);
  if (link) link.classList.add("active");
  if (route === "feed") {
    // URL params are authoritative: an absent filter means "all", which is how
    // going Back to #/feed clears a previously selected artist.
    if (params) applyFeedFiltersFromParams(params);
    loadReleases();
  }
  if (route === "artists") loadArtists();
}

function getRoute() {
  return parseHash().route;
}

window.addEventListener("hashchange", () => {
  const { route, params } = parseHash();
  navigateTo(route, params);
});
// NOTE: the initial navigateTo(getRoute()) call lives in init.js, which is
// loaded last. It used to run here, but loadReleases() reads module state
// (e.g. _releaseRequestSeq, filterUnseen) declared in feed.js, so calling it
// this early threw a TDZ ReferenceError on every page load.

// --- HTML helpers ---
// esc() escapes any value for interpolation into HTML (text or attribute
// context). It is a pure string function (no placeholder element) and unlike
// the old version escapes quotes too, so values dropped into attributes can't
// break out of them.
function esc(value) {
  if (value == null) return "";
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

// Marks a string as trusted HTML so `html` won't re-escape it. It stringifies
// like a plain string, so a raw()/html() result can still be assigned to
// innerHTML or dropped into an ordinary template literal. A plain constructor
// (not a class) so it is hoisted and can be referenced from top-level code
// that runs earlier in the file.
function SafeHtml(markup) { this.markup = String(markup); }
SafeHtml.prototype.toString = function () { return this.markup; };
function raw(markup) { return new SafeHtml(markup); }

function _renderValue(value) {
  if (value instanceof SafeHtml) return value.markup;
  if (Array.isArray(value)) return value.map(_renderValue).join("");
  return esc(value);
}

// Tagged template that escapes every interpolated value by default — the safe
// way to build markup from data. Splice in already-safe fragments (built with
// `html` or wrapped in raw()) and they pass through verbatim.
function html(strings, ...values) {
  let out = strings[0];
  for (let i = 0; i < values.length; i++) {
    out += _renderValue(values[i]);
    out += strings[i + 1];
  }
  return raw(out);
}

// --- HTTP helpers ---
// Thin wrapper over fetch: JSON in/out, and HTTP errors become exceptions
// (pass allowError to inspect a non-2xx response instead of throwing).
async function apiRaw(path, { method = "GET", json, body, headers, allowError = false } = {}) {
  const init = { method, headers: { ...headers } };
  if (json !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(json);
  } else if (body !== undefined) {
    init.body = body;
  }
  const resp = await fetch(path, init);
  if (!resp.ok && !allowError) {
    const err = new Error(`${method} ${path} → ${resp.status} ${resp.statusText}`);
    err.status = resp.status;
    err.response = resp;
    throw err;
  }
  return resp;
}

async function api(path, opts) {
  const resp = await apiRaw(path, opts);
  const text = await resp.text();
  return text ? JSON.parse(text) : null;
}

// --- Source icon helper ---
function sourceIcon(source, size = 16) {
  const icons = {
    musicbrainz: '/static/assets/musicbrainz.svg',
    itunes: '/static/assets/apple-music.svg',
    bandcamp: '/static/assets/bandcamp.svg',
    soundcloud: '/static/assets/soundcloud.svg',
    deezer: '/static/assets/deezer.svg'
  };
  const src = icons[source];
  if (!src) return raw('');
  return raw(`<img src="${src}" alt="" class="source-icon-inline" style="width:${size}px;height:${size}px;">`);
}

// Cover art can't be seeded into the release editor (it lives in the Cover
// Art Archive, attached to an existing release MBID), so after submission we
// open the add-cover-art form pre-seeded with the source artwork via the
// Enhanced Cover Art Uploads userscript's x_seed format. Without that
// userscript the extra query params are ignored and the plain form opens.
function mbCoverArtAddUrl(releaseMbid, artworkUrl, originUrl) {
  const base = `https://musicbrainz.org/release/${encodeURIComponent(releaseMbid)}/add-cover-art`;
  if (!artworkUrl) return base;
  const params = new URLSearchParams();
  params.set("x_seed.image.0.url", artworkUrl);
  params.set("x_seed.image.0.types", "[1]");
  if (originUrl) params.set("x_seed.origin", originUrl);
  return `${base}?${params.toString()}`;
}

// Deezer search results and tracked artists use the backend's numeric ID and
// canonical profile URL. Build the profile URL when only the ID is present.
function deezerArtistId(artist) {
  const id = artist.deezer_id;
  return id == null || id === "" ? "" : String(id).trim();
}

function deezerArtistUrl(artist) {
  if (artist.deezer_url) return artist.deezer_url;
  const id = deezerArtistId(artist);
  return id ? `https://www.deezer.com/artist/${encodeURIComponent(id)}` : "";
}

// --- Monochrome UI icon helper (static/assets/*.svg) ---
// Icons are rendered as CSS masks so currentColor adapts to every theme and
// button state. Pass "ui-icon-gap" via extraClass for icon+label buttons.
const _UI_ICON_NAMES = new Set([
  "add-link-horizontal", "arrow-down", "arrow-u", "brain", "thinking-atom", "close", "document", "edit", "export",
  "feed", "follow-add", "globe", "hidden", "human-approval",
  "import-download", "keyword-search",
  "link-off-horizontal", "log", "memory-search", "meter-gauge", "open", "plus", "remove",
  "search", "settings-cog", "tool-calling", "tool-call-star", "token-usage-storage", "toolbox", "undo",
  "user-non-approval", "user-person", "users-people", "visible",
  "webhook-in", "webhook-out",
]);
function uiIcon(name, extraClass = "") {
  const key = String(name || "");
  if (!_UI_ICON_NAMES.has(key)) return raw('');
  const cls = `ui-icon ui-icon-${key}${extraClass ? ` ${extraClass}` : ""}`;
  return raw(`<span class="${cls}" aria-hidden="true"></span>`);
}
