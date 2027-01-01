// --- Confirmation Modal ---
const confirmModal = document.getElementById("confirm-modal");
const confirmModalTitle = document.getElementById("confirm-modal-title");
const confirmModalMessage = document.getElementById("confirm-modal-message");
const confirmModalYes = document.getElementById("confirm-modal-yes");
const confirmModalCancel = document.getElementById("confirm-modal-cancel");
const confirmModalClose = document.getElementById("confirm-modal-close");

let _confirmCallback = null;
let _confirmReturnFocus = null;

function openConfirmModal({ title, message, confirmLabel = "Confirm", onConfirm, returnFocus = null }) {
  _confirmReturnFocus = returnFocus || document.activeElement;
  _confirmCallback = typeof onConfirm === "function" ? onConfirm : null;
  confirmModalTitle.textContent = title || "Confirm";
  confirmModalMessage.textContent = message || "";
  confirmModalYes.textContent = confirmLabel;
  confirmModal.classList.remove("hidden");
  if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("open");
  confirmModalCancel.focus();
}

function closeConfirmModal() {
  const wasOpen = !confirmModal.classList.contains("hidden");
  confirmModal.classList.add("hidden");
  if (wasOpen && typeof pulseInterfaceSound === "function") pulseInterfaceSound("close");
  _confirmCallback = null;
  if (_confirmReturnFocus && _confirmReturnFocus.isConnected) {
    _confirmReturnFocus.focus();
  }
  _confirmReturnFocus = null;
}

confirmModalYes.addEventListener("click", () => {
  const callback = _confirmCallback;
  closeConfirmModal();
  if (callback) callback();
});
confirmModalCancel.addEventListener("click", closeConfirmModal);
confirmModalClose.addEventListener("click", closeConfirmModal);
confirmModal.addEventListener("click", e => {
  if (e.target === confirmModal) closeConfirmModal();
});
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && !confirmModal.classList.contains("hidden")) {
    closeConfirmModal();
  }
});

// --- Link Source Modal ---
const linkSourceModal = document.getElementById("link-source-modal");
const linkSourceTitle = document.getElementById("link-source-title");
const linkSourceInput = document.getElementById("link-source-input");
const linkSourceSearchBtn = document.getElementById("link-source-search-btn");
const linkSourceResults = document.getElementById("link-source-results");

let currentLinkArtistId = null;
let currentLinkSource = "";
let _linkSearchSeq = 0;   // drops responses from superseded link searches

linkSourceSearchBtn.addEventListener("click", () => searchLinkSource());
linkSourceInput.addEventListener("keydown", e => { if (e.key === "Enter") searchLinkSource(); });

function openLinkSourceModal(artistId, artistName, source) {
  currentLinkArtistId = artistId;
  currentLinkSource = source;

  const label = source === "musicbrainz" ? "MusicBrainz"
    : source === "itunes" ? "Apple Music"
    : source === "bandcamp" ? "Bandcamp"
    : source === "soundcloud" ? "SoundCloud"
    : source === "deezer" ? "Deezer"
    : "Source";
  linkSourceTitle.textContent = `Link ${label} for ${artistName}`;
  document.getElementById("link-source-hint").textContent =
    source === "soundcloud"
      ? "Paste a SoundCloud URL or permalink, then Search."
      : source === "bandcamp"
        ? "Paste a Bandcamp artist URL (artist.bandcamp.com), then Search. Bandcamp has no name search."
        : source === "deezer"
          ? `Showing matches for “${artistName}” — refine or paste a Deezer artist URL or numeric ID, then Search.`
        : source === "musicbrainz"
          ? `Showing matches for “${artistName}” — refine, or paste a MusicBrainz, Spotify, Tidal, Qobuz, Amazon Music or YouTube artist link, then Search.`
          : `Showing matches for “${artistName}” — refine or paste a link, then Search.`;

  // Always visible input, pre-filled with artist name (or guessed profile URL)
  if (source === "soundcloud") {
    const slug = artistName.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
    linkSourceInput.value = `https://soundcloud.com/${slug}`;
  } else if (source === "bandcamp") {
    const slug = artistName.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
    linkSourceInput.value = `https://${slug}.bandcamp.com`;
  } else {
    linkSourceInput.value = artistName;
  }
  linkSourceInput.placeholder = 'Artist name or link...';
  linkSourceResults.innerHTML = '<p class="status-msg">Searching...</p>';
  linkSourceModal.classList.remove("hidden");
  if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("open");
  linkSourceInput.focus();
  linkSourceInput.select();
  searchLinkSource(linkSourceInput.value.trim());
}

function closeLinkSourceModal() {
  const wasOpen = !linkSourceModal.classList.contains("hidden");
  linkSourceModal.classList.add("hidden");
  if (wasOpen && typeof pulseInterfaceSound === "function") pulseInterfaceSound("close");
  _linkSearchSeq++;   // cancel any in-flight search
  currentLinkArtistId = null;
  currentLinkSource = "";
}

// Close modal when clicking outside
linkSourceModal.addEventListener("click", (e) => {
  if (e.target === linkSourceModal) {
    closeLinkSourceModal();
  }
});

async function searchLinkSource(query) {
  query = query || linkSourceInput.value.trim();
  if (!query) return;
  const seq = ++_linkSearchSeq;
  linkSourceResults.innerHTML = '<p class="status-msg">Searching...</p>';

  try {
    const results = await api("/api/artists/search", {
      method: "POST",
      json: {
        query,
        source: currentLinkSource === "musicbrainz" ? "musicbrainz" :
                currentLinkSource === "itunes" ? "itunes" :
                currentLinkSource === "bandcamp" ? "bandcamp" :
                currentLinkSource === "soundcloud" ? "soundcloud" :
                currentLinkSource === "deezer" ? "deezer" : ""
      },
      allowError: true,
    });
    if (seq !== _linkSearchSeq) return; // superseded or modal closed
    if (!Array.isArray(results)) {
      linkSourceResults.innerHTML = `<p class="status-msg error">Search failed. <button class="link-btn"${dataAttrs({ action: "search-link-source" })}>Retry</button></p>`;
      return;
    }

    if (results.length === 0) {
      linkSourceResults.innerHTML = `<p class="status-msg">${esc(noResultsMessage(query))}</p>`;
    } else {
      linkSourceResults.innerHTML = `<p class="status-msg">Found ${results.length} — showing ${Math.min(results.length, 10)}</p>` + results.slice(0, 10).map(a => {
        let artistImage = a.artistImageUrl || '';
        if (!artistImage && a.itunes_artist_id) artistImage = '/static/assets/apple-music.svg';
        const imageHtml = artistImage ? `<img class="result-image ${a.itunes_artist_id && !a.artistImageUrl ? 'result-image-icon' : ''}" src="${esc(artistImage)}" alt="" data-hide-on-error">` : '';
        return `
          <div class="search-result-item">
            <div class="result-info">
              ${imageHtml}
              <div class="result-text">
                <div class="result-name">${esc(a.name)}</div>
                <div class="result-detail" title="${esc(resultDetailLine(a))}">${esc(resultDetailLine(a))}</div>
                ${searchResultPills(a)}
              </div>
            </div>
            <button class="add-btn"${dataAttrs({ action: "link-source", key: registerRow(a) })}>Link</button>
          </div>
        `;
      }).join("");
      enhanceItunesCounts(results.slice(0, 10), linkSourceResults);
    }
  } catch (err) {
    if (seq !== _linkSearchSeq) return;
    linkSourceResults.innerHTML = `<p class="status-msg error">Search failed: ${esc(err.message)} <button class="link-btn"${dataAttrs({ action: "search-link-source" })}>Retry</button></p>`;
  }
}

async function linkSource(artist, btn, force = false) {
  btn.disabled = true;
  btn.textContent = force ? "Replacing..." : "Linking...";

  try {
    // Determine which source to link
    let sourceToLink = null;
    let idToLink = null;

    if (currentLinkSource === "musicbrainz" && artist.mbid) {
      sourceToLink = "musicbrainz";
      idToLink = artist.mbid;
    } else if (currentLinkSource === "itunes" && artist.itunes_artist_id) {
      sourceToLink = "itunes";
      idToLink = String(artist.itunes_artist_id);
    } else if (currentLinkSource === "bandcamp" && artist.bandcamp_url) {
      sourceToLink = "bandcamp";
      idToLink = artist.bandcamp_url;
    } else if (currentLinkSource === "soundcloud" && artist.soundcloud_permalink) {
      sourceToLink = "soundcloud";
      idToLink = artist.soundcloud_permalink;
    } else if (currentLinkSource === "deezer" && (artist.deezer_id || artist.deezer_url)) {
      sourceToLink = "deezer";
      idToLink = String(artist.deezer_id || artist.deezer_url);
    } else if (currentLinkSource === "both") {
      // Link both if available
      if (artist.mbid) {
        sourceToLink = "musicbrainz";
        idToLink = artist.mbid;
      } else if (artist.itunes_artist_id) {
        sourceToLink = "itunes";
        idToLink = String(artist.itunes_artist_id);
      } else if (artist.bandcamp_url) {
        sourceToLink = "bandcamp";
        idToLink = artist.bandcamp_url;
      } else if (artist.soundcloud_permalink) {
        sourceToLink = "soundcloud";
        idToLink = artist.soundcloud_permalink;
      }
    }

    if (!sourceToLink || !idToLink) {
      btn.textContent = "No valid source";
      btn.disabled = false;
      return;
    }

    const payload = {
      source: sourceToLink,
      id: idToLink,
      name: artist.name,
      disambiguation: artist.disambiguation
    };
    // Explicit link target: the tracked row the modal was opened from.
    // The backend links onto it directly instead of name-matching, so a
    // SoundCloud, Bandcamp or Deezer display names never spawn a new entry
    // next to the tracked name.
    if (["soundcloud", "bandcamp", "deezer"].includes(sourceToLink) && currentLinkArtistId != null) {
      payload.artist_id = currentLinkArtistId;
      if (sourceToLink === "bandcamp" && artist.bandcamp_band_id) payload.bandcamp_band_id = artist.bandcamp_band_id;
      if (force) payload.force = true;
    }

    const result = await api("/api/artists", {
      method: "POST",
      json: payload
    });

    if (result.status === "conflict") {
      const owner = (result.conflicting_artist && result.conflicting_artist.name)
        || (result.message || "").replace(/^already linked to\s*/i, "")
        || "another artist";
      showLinkConflict(btn, artist, `already linked to ${owner}`);
      return;
    }

    if (result.status === "already_exists") {
      btn.textContent = "Already linked";
    } else if (result.status === "linked") {
      btn.textContent = `Linked (${result.releases_imported || 0} releases)`;
    } else if (result.status === "error") {
      btn.textContent = result.message || "Error";
      btn.disabled = false;
      return;
    }

    // Close modal and refresh artist list
    setTimeout(() => {
      closeLinkSourceModal();
      loadArtists();
    }, 1000);
  } catch {
    btn.textContent = "Error";
    btn.disabled = false;
  }
}

function showLinkConflict(btn, artist, message) {
  btn.textContent = "Conflict";
  const item = btn.closest(".search-result-item") || btn.parentElement;
  if (item && !item.querySelector(".link-conflict-box")) {
    const box = document.createElement("div");
    box.className = "link-conflict-box";
    const safeMsg = typeof esc === "function" ? esc(message) : message;
    box.innerHTML = `<span class="link-conflict-msg">${safeMsg}. Replace + unlink from the other entry, or cancel?</span> `;
    const replaceBtn = document.createElement("button");
    replaceBtn.className = "add-btn";
    replaceBtn.textContent = "Replace";
    replaceBtn.onclick = (e) => {
      e.stopPropagation();
      box.remove();
      linkSource(artist, btn, true);
    };
    const cancelBtn = document.createElement("button");
    cancelBtn.className = "link-btn";
    cancelBtn.textContent = "Cancel";
    cancelBtn.onclick = (e) => {
      e.stopPropagation();
      box.remove();
      btn.disabled = false;
      btn.textContent = "Link";
    };
    box.appendChild(replaceBtn);
    box.appendChild(document.createTextNode(" "));
    box.appendChild(cancelBtn);
    item.appendChild(box);
  }
}

// --- Album Art Download Modal ---
// The feed cover is a button; clicking it opens this dialog so the user can
// pick a resolution. The backend resolves the provider's larger variants
// (Apple, SoundCloud, Bandcamp, Cover Art Archive) and reports the real size
// it found, which is what the toast shows after a download.
const artworkModal = document.getElementById("artwork-modal");
const artworkPreview = document.getElementById("artwork-preview");
const artworkReleaseEl = document.getElementById("artwork-modal-release");
const artworkArtistEl = document.getElementById("artwork-modal-artist");
const artworkHint = document.getElementById("artwork-size-hint");
const artworkDownloadBtn = document.getElementById("artwork-download-btn");
const artworkCancelBtn = document.getElementById("artwork-cancel");
const artworkCloseBtn = document.getElementById("artwork-modal-close");
const ARTWORK_SIZE_KEY = "mrt_artwork_download_size";
const ARTWORK_DEFAULT_SIZE = 1000;

let _artworkTarget = null;
let _artworkReturnFocus = null;
let _artworkRequestSeq = 0;   // drops results from closed/superseded dialogs

function _artworkSizeInputs() {
  return artworkModal.querySelectorAll('input[name="artwork-size"]');
}

function _artworkSelectedSize() {
  const checked = artworkModal.querySelector('input[name="artwork-size"]:checked');
  return checked ? Number(checked.value) : ARTWORK_DEFAULT_SIZE;
}

function _artworkSetSelectedSize(size) {
  const value = String(size);
  let found = false;
  _artworkSizeInputs().forEach(input => {
    const match = input.value === value;
    input.checked = match;
    if (match) found = true;
  });
  if (!found) {
    _artworkSizeInputs().forEach(input => {
      input.checked = input.value === String(ARTWORK_DEFAULT_SIZE);
    });
  }
}

function _savedArtworkSize() {
  try {
    const raw = localStorage.getItem(ARTWORK_SIZE_KEY);
    if (raw !== null) {
      const value = Number(raw);
      if ([0, 500, 1000, 1500, 2000].includes(value)) return value;
    }
  } catch { /* storage unavailable — keep the default */ }
  return ARTWORK_DEFAULT_SIZE;
}

function openArtworkDownload(btn) {
  if (!btn) return;
  _artworkRequestSeq++;   // supersede any download still in flight
  _artworkTarget = {
    source: btn.dataset.source || "",
    mbid: btn.dataset.mbid || "",
    artworkUrl: btn.dataset.artworkUrl || "",
    artist: btn.dataset.artist || "",
    title: btn.dataset.title || "",
    preview: btn.dataset.coverSrc || "",
  };
  _artworkReturnFocus = btn;

  artworkPreview.style.display = "";
  artworkPreview.src = _artworkTarget.preview;
  artworkPreview.alt = _artworkTarget.title ? `Album art for ${_artworkTarget.title}` : "";
  artworkReleaseEl.textContent = _artworkTarget.title || "Untitled release";
  artworkArtistEl.textContent = _artworkTarget.artist || "";
  _artworkSetSelectedSize(_savedArtworkSize());
  artworkHint.textContent = "The closest available resolution is used.";
  artworkHint.classList.remove("error");
  artworkDownloadBtn.disabled = false;
  artworkDownloadBtn.textContent = "Download";
  artworkModal.classList.remove("hidden");
  if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("open");
  artworkDownloadBtn.focus();
}

function closeArtworkDownload() {
  const wasOpen = !artworkModal.classList.contains("hidden");
  _artworkRequestSeq++;   // a closed dialog must not act on a late response
  artworkModal.classList.add("hidden");
  if (wasOpen && typeof pulseInterfaceSound === "function") pulseInterfaceSound("close");
  artworkPreview.removeAttribute("src");
  _artworkTarget = null;
  if (_artworkReturnFocus && _artworkReturnFocus.isConnected) {
    _artworkReturnFocus.focus();
  }
  _artworkReturnFocus = null;
}

function _artworkFilename(artist, title, width, height, contentType) {
  const extension = contentType === "image/png" ? "png"
    : contentType === "image/webp" ? "webp"
    : contentType === "image/gif" ? "gif"
    : "jpg";
  const base = [artist, title]
    .filter(part => part && part.trim())
    .join(" - ")
    .replace(/[<>:"/\\|?*\u0000-\u001f]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 120) || "album-art";
  const dimensions = width && height ? `${width}x${height}` : "artwork";
  return `${base} (${dimensions}).${extension}`;
}

async function downloadArtwork() {
  const target = _artworkTarget;
  if (!target) return;
  const seq = ++_artworkRequestSeq;
  const size = _artworkSelectedSize();
  const params = new URLSearchParams();
  params.set("source", target.source);
  params.set("size", String(size));
  if (target.mbid) params.set("mbid", target.mbid);
  if (target.artworkUrl) params.set("artwork_url", target.artworkUrl);
  if (target.artist) params.set("artist", target.artist);
  if (target.title) params.set("title", target.title);

  const idleLabel = artworkDownloadBtn.textContent;
  artworkDownloadBtn.disabled = true;
  artworkDownloadBtn.textContent = "Downloading…";
  artworkHint.textContent = "Fetching the best available artwork…";
  artworkHint.classList.remove("error");

  try {
    const resp = await apiRaw(`/api/artwork/download?${params}`, { allowError: true });
    if (seq !== _artworkRequestSeq) return;
    if (!resp.ok) {
      let message = "No artwork available for this release.";
      try {
        const data = await resp.json();
        if (data && data.message) message = data.message;
      } catch { /* non-JSON error body */ }
      throw new Error(message);
    }

    const blob = await resp.blob();
    if (seq !== _artworkRequestSeq) return;
    const width = resp.headers.get("X-Image-Width") || "";
    const height = resp.headers.get("X-Image-Height") || "";
    const filename = _artworkFilename(
      target.artist,
      target.title,
      width,
      height,
      blob.type,
    );

    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);

    try { localStorage.setItem(ARTWORK_SIZE_KEY, String(size)); } catch { /* ignore */ }
    const actual = width && height ? ` (${width} × ${height})` : "";
    showToast(`Album art downloaded${actual}`);
    closeArtworkDownload();
  } catch (err) {
    if (seq !== _artworkRequestSeq) return;
    artworkHint.textContent = err && err.message
      ? err.message
      : "Could not download artwork.";
    artworkHint.classList.add("error");
    artworkDownloadBtn.disabled = false;
    artworkDownloadBtn.textContent = idleLabel || "Download";
  }
}

artworkDownloadBtn.addEventListener("click", downloadArtwork);
artworkCancelBtn.addEventListener("click", closeArtworkDownload);
artworkCloseBtn.addEventListener("click", closeArtworkDownload);
artworkModal.addEventListener("click", e => {
  if (e.target === artworkModal) closeArtworkDownload();
});
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && !artworkModal.classList.contains("hidden")) {
    closeArtworkDownload();
  }
});

// --- MusicBrainz Submission Modal ---
// Submission is a handoff to MusicBrainz's own prefilled Release Editor. The
// app checks for existing MusicBrainz releases, shows what it will prefill, and
// opens a hidden POST form in a new tab on the user's click. The user reviews
// and submits while signed in on musicbrainz.org; no credentials touch the app.
const mbSubmitModal = document.getElementById("mb-submit-modal");
const mbSubmitTitle = document.getElementById("mb-submit-title");
const mbSubmitLoading = document.getElementById("mb-submit-loading");
const mbSubmitError = document.getElementById("mb-submit-error");
const mbSubmitContent = document.getElementById("mb-submit-content");
const mbSubmitReleaseEl = document.getElementById("mb-submit-release");
const mbSubmitStateEl = document.getElementById("mb-submit-state");
const mbSubmitDuplicatesEl = document.getElementById("mb-submit-duplicates");
const mbSubmitWarningsEl = document.getElementById("mb-submit-warnings");
const mbSubmitSummaryEl = document.getElementById("mb-submit-summary");
const mbSubmitNoteEl = document.getElementById("mb-submit-note");
const mbSubmitAckWrap = document.getElementById("mb-submit-ack-wrap");
const mbSubmitAck = document.getElementById("mb-submit-ack");
const mbSubmitAckLabel = document.getElementById("mb-submit-ack-label");
const mbSubmitOpenBtn = document.getElementById("mb-submit-open");
const mbSubmitCancelBtn = document.getElementById("mb-submit-cancel");
const mbSubmitCloseBtn = document.getElementById("mb-submit-close");

let _mbSubmitTarget = null;   // { releaseId, ids, item, returnFocus }
let _mbSubmitData = null;
let _mbSubmitSeq = 0;         // drops responses from closed/superseded dialogs
let _mbSubmitLastFocus = null;

function _formatMbLength(ms) {
  const seconds = Math.round(Number(ms) / 1000);
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function _formatMbTimestamp(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString(undefined, {
    year: "numeric", month: "short", day: "numeric",
    hour: "2-digit", minute: "2-digit",
  });
}

function openMusicBrainzSubmit(el) {
  if (!el) return;
  const item = el.closest(".release-item");
  const releaseId = Number(el.dataset.id || (item && item.dataset.id));
  if (!Number.isFinite(releaseId) || releaseId <= 0) return;
  const ids = typeof _releaseItemIds === "function"
    ? _releaseItemIds(item, releaseId)
    : [releaseId];
  _mbSubmitLastFocus = document.activeElement;
  _mbSubmitTarget = {
    releaseId,
    ids: ids.length ? ids : [releaseId],
    item,
    returnFocus: el,
  };
  _mbSubmitData = null;
  mbSubmitTitle.textContent = "Submit to MusicBrainz";
  mbSubmitModal.classList.remove("hidden");
  if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("open");
  document.body.classList.add("modal-open");
  mbSubmitModal.setAttribute("aria-busy", "true");
  mbSubmitAckWrap.classList.add("hidden");
  mbSubmitAck.checked = false;
  // Move focus into the dialog so keyboard and screen-reader users start
  // inside it (the close button is always present, even while loading).
  mbSubmitCloseBtn.focus({ preventScroll: true });
  loadMusicBrainzPreview();
}

function closeMusicBrainzSubmit() {
  if (mbSubmitModal.classList.contains("hidden")) return;
  _mbSubmitSeq++;
  mbSubmitModal.classList.add("hidden");
  if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("close");
  mbSubmitModal.removeAttribute("aria-busy");
  document.body.classList.remove("modal-open");
  const focus = (_mbSubmitTarget && _mbSubmitTarget.returnFocus) || _mbSubmitLastFocus;
  _mbSubmitLastFocus = null;
  _mbSubmitTarget = null;
  _mbSubmitData = null;
  if (focus && focus.isConnected) focus.focus({ preventScroll: true });
}

async function loadMusicBrainzPreview() {
  const target = _mbSubmitTarget;
  if (!target) return;
  const seq = ++_mbSubmitSeq;
  mbSubmitError.classList.add("hidden");
  mbSubmitError.innerHTML = "";
  mbSubmitContent.classList.add("hidden");
  mbSubmitLoading.classList.remove("hidden");
  mbSubmitModal.setAttribute("aria-busy", "true");
  mbSubmitLoading.textContent = "Checking MusicBrainz for existing releases and loading the tracklist… (MusicBrainz rate-limits requests, so this can take a few seconds)";

  try {
    const idsParam = encodeURIComponent(target.ids.join(","));
    const resp = await apiRaw(
      `/api/releases/${encodeURIComponent(target.releaseId)}/musicbrainz/preview?ids=${idsParam}`,
      { allowError: true }
    );
    let data = null;
    try { data = await resp.json(); } catch { /* non-JSON error body */ }
    if (seq !== _mbSubmitSeq) return;
    if (!resp.ok) {
      const detail = data && (data.detail || data.message);
      throw new Error(detail || `Could not prepare the submission (${resp.status} ${resp.statusText}).`);
    }
    _mbSubmitData = data;
    mbSubmitModal.removeAttribute("aria-busy");
    mbSubmitLoading.classList.add("hidden");
    mbSubmitContent.classList.remove("hidden");
    renderMusicBrainzPreview(data);
  } catch (err) {
    if (seq !== _mbSubmitSeq) return;
    mbSubmitModal.removeAttribute("aria-busy");
    mbSubmitLoading.classList.add("hidden");
    mbSubmitError.classList.remove("hidden");
    mbSubmitError.innerHTML = html`
      <p>${err && err.message ? err.message : "Could not prepare the MusicBrainz submission."}</p>
      <button type="button" class="link-btn" id="mb-submit-retry">Retry</button>
    `;
    const retry = document.getElementById("mb-submit-retry");
    if (retry) retry.addEventListener("click", loadMusicBrainzPreview);
  }
}

function _mbMatchReleaseGroupMbid(m) {
  const value = m && m.kind === "release_group" ? m.mbid : (m && m.release_group_mbid);
  return _mbIsUuid(value) ? String(value).trim() : "";
}

function _renderMbDuplicateMatch(match, allowPickReleaseGroup = true) {
  const m = match || {};
  const kindLabel = m.kind === "release" ? "Release" : "Release group";
  const flags = [];
  if (m.exact_source_url) flags.push("exact source link");
  if (m.in_app) flags.push("in your app");
  if (m.hidden) flags.push("hidden");
  const meta = [m.artist, m.date, m.type, m.status].filter(Boolean).join(" · ");
  const rgMbid = _mbMatchReleaseGroupMbid(m);
  const rgLink = (m.kind === "release" && m.release_group_mbid)
    ? ` · <a href="https://musicbrainz.org/release-group/${encodeURIComponent(m.release_group_mbid)}" target="_blank" rel="noopener">release group</a>`
    : "";
  const pick = allowPickReleaseGroup && rgMbid
    ? `<div class="mb-submit-match-actions"><button type="button" class="link-btn mb-submit-use-rg" data-mb-use-rg="${esc(rgMbid)}" aria-pressed="false" title="Prefill this release group MBID so the new release joins it">Use this release group</button></div>`
    : "";
  return `<li class="mb-submit-match${m.exact_source_url ? " is-exact" : ""}">
    <div class="mb-submit-match-head">
      <a href="${esc(m.url)}" target="_blank" rel="noopener">${esc(m.title || "Untitled")} ↗</a>
      <span class="mb-submit-match-kind">${esc(kindLabel)}</span>
      ${flags.map(flag => `<span class="mb-submit-match-flag">${esc(flag)}</span>`).join("")}
    </div>
    ${meta ? `<div class="mb-submit-match-meta">${esc(meta)}</div>` : ""}
    <div class="mb-submit-match-id">MBID ${esc(m.mbid)}${rgLink}</div>
    ${pick}
  </li>`;
}

// --- Editable prefill ---
// The dialog starts from the server's preview, but every field can be tweaked
// here before opening the MusicBrainz editor; the edited values are rebuilt
// into a fresh seed at open time (see _buildMbSeedFromEdit).
const MB_UUID_RE = /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
const MB_EDIT_BASE_WARNINGS = [];  // fetch warnings kept from the preview

function _mbIsUuid(value) {
  return MB_UUID_RE.test(String(value || "").trim());
}

// Accept "3:45", "1:02:03" or a plain number of seconds.
function _mbParseLengthInput(value) {
  const text = String(value || "").trim();
  if (!text) return 0;
  if (/^\d+(\.\d+)?$/.test(text)) {
    const seconds = Number(text);
    return Number.isFinite(seconds) && seconds > 0 ? Math.round(seconds * 1000) : 0;
  }
  const parts = text.split(":");
  if (parts.length < 2 || parts.length > 3 || parts.some(p => !/^\d+(\.\d+)?$/.test(p))) return -1;
  const nums = parts.map(Number);
  let seconds = nums.pop();
  while (nums.length) seconds += nums.pop() * 60;
  return seconds > 0 ? Math.round(seconds * 1000) : -1;
}

function _mbArtistRowHtml(artist) {
  const a = artist || {};
  return `<div class="mb-edit-artist-row">
    <input type="text" class="mb-edit-artist-name" value="${esc(a.name || "")}"
      placeholder="Artist name" autocomplete="off" aria-label="Artist name">
    <input type="text" class="mb-edit-artist-mbid" value="${esc(a.mbid || "")}"
      placeholder="MusicBrainz artist MBID (optional)" autocomplete="off"
      aria-label="MusicBrainz artist MBID (optional)">
    <button type="button" class="mb-edit-remove" data-remove-artist
      title="Remove this artist" aria-label="Remove artist">×</button>
  </div>`;
}

function _mbTrackRowHtml(track, index) {
  const t = track || {};
  return `<div class="mb-edit-track-row">
    <span class="mb-edit-track-number">${index + 1}</span>
    <input type="text" class="mb-edit-track-title" value="${esc(t.title || "")}"
      placeholder="Track title" autocomplete="off" aria-label="Track ${index + 1} title">
    <input type="text" class="mb-edit-track-length" value="${esc(_formatMbLength(t.length) || "")}"
      placeholder="3:45" autocomplete="off" aria-label="Track ${index + 1} length (minutes:seconds)">
    <button type="button" class="mb-edit-move" data-move-track="up"
      title="Move track up" aria-label="Move track up">↑</button>
    <button type="button" class="mb-edit-move" data-move-track="down"
      title="Move track down" aria-label="Move track down">↓</button>
    <button type="button" class="mb-edit-remove" data-remove-track
      title="Remove this track" aria-label="Remove track">×</button>
  </div>`;
}

function _renderMbEditableSummary(summary) {
  const s = summary || {};
  const artists = Array.isArray(s.artists) ? s.artists : [];
  const tracks = Array.isArray(s.tracks) ? s.tracks : [];
  const event = s.event || {};
  const opt = (value, current, label) =>
    `<option value="${esc(value)}"${value === current ? " selected" : ""}>${esc(label)}</option>`;
  const linkHint = s.link_type_label
    ? ` <span class="mb-submit-meta-soft">· ${esc(s.link_type_label)}</span>`
    : (s.url ? ` <span class="mb-submit-meta-soft">· no relationship type — URL will not be prefilled</span>` : "");
  return `
    <div class="mb-submit-section-title">Prefill — tweak anything here</div>
    <p class="mb-submit-section-hint">Changes go straight into the MusicBrainz editor. Join phrases (<code> &amp; </code>) are set automatically between artists; leave a length blank to skip it.</p>
    <div class="mb-edit-grid">
      <label class="mb-edit-field mb-edit-span2"><span>Title</span>
        <input type="text" id="mb-edit-title" value="${esc(s.title || "")}" autocomplete="off"></label>
      <label class="mb-edit-field"><span>Type</span>
        <select id="mb-edit-type">
          ${opt("album", s.type || "other", "Album")}
          ${opt("ep", s.type || "other", "EP")}
          ${opt("single", s.type || "other", "Single")}
          ${opt("other", s.type || "other", "Other")}
        </select></label>
      <label class="mb-edit-field"><span>Status</span>
        <select id="mb-edit-status">
          ${opt("official", s.status || "official", "Official")}
          ${opt("promotion", s.status || "official", "Promotion")}
          ${opt("bootleg", s.status || "official", "Bootleg")}
          ${opt("pseudo-release", s.status || "official", "Pseudo-release")}
        </select></label>
      <label class="mb-edit-field"><span>Packaging</span>
        <select id="mb-edit-packaging">
          ${opt("None", s.packaging || "None", "None")}
          ${opt("CD", s.packaging || "None", "CD")}
          ${opt("DVD", s.packaging || "None", "DVD")}
          ${opt("Digital Media", s.packaging || "None", "Digital Media")}
          ${opt("Vinyl", s.packaging || "None", "Vinyl")}
          ${opt("Cassette", s.packaging || "None", "Cassette")}
        </select></label>
      <label class="mb-edit-field mb-edit-span2"><span>Release group MBID (optional)</span>
        <input type="text" id="mb-edit-release-group" value="${esc(s.release_group || "")}"
          placeholder="Existing release group MBID — leave blank to create a new release group"
          autocomplete="off" aria-label="Existing release group MBID (optional)">
        <small class="mb-edit-hint">When set, the release is added to that existing release group and the type above is ignored. Leave it blank to create a new release group.</small></label>
      <div class="mb-edit-field mb-edit-span2"><span>Release date</span>
        <div class="mb-edit-date-row">
          <input type="number" id="mb-edit-year" min="1" max="9999" step="1"
            value="${esc(event.year || "")}" placeholder="Year" aria-label="Release year">
          <input type="number" id="mb-edit-month" min="1" max="12" step="1"
            value="${esc(event.month || "")}" placeholder="Month" aria-label="Release month">
          <input type="number" id="mb-edit-day" min="1" max="31" step="1"
            value="${esc(event.day || "")}" placeholder="Day" aria-label="Release day">
        </div>
      </div>
    </div>
    <div class="mb-edit-group">
      <div class="mb-edit-group-head"><span>Artist credit</span>
        <button type="button" class="link-btn" id="mb-edit-add-artist">+ Add artist</button></div>
      <div id="mb-edit-artists">${(artists.length ? artists : [{}]).map(_mbArtistRowHtml).join("")}</div>
    </div>
    <div class="mb-edit-group">
      <label class="mb-edit-field"><span>Source link${linkHint}</span>
        <input type="text" id="mb-edit-url" value="${esc(s.url || "")}" autocomplete="off"></label>
    </div>
    <div class="mb-edit-group">
      <div class="mb-edit-group-head"><span>Tracklist</span>
        <button type="button" class="link-btn" id="mb-edit-add-track">+ Add track</button></div>
      <div id="mb-edit-tracks">${tracks.map((t, i) => _mbTrackRowHtml(t, i)).join("")}</div>
    </div>
    ${s.artwork_url ? `
    <div class="mb-edit-group mb-edit-cover-art">
      <span class="mb-edit-group-head"><span>Cover art</span></span>
      <img src="${esc(s.artwork_url)}" alt="Release artwork" width="72" height="72" loading="lazy">
      <p class="mb-edit-hint">Cover art can't be prefilled into the release editor (it lives in the Cover Art Archive, attached to the release after it exists). After you submit, the card's <strong>Add cover art</strong> button opens the upload form pre-seeded with this image.</p>
    </div>` : ""}
    <div class="mb-edit-group">
      <label class="mb-edit-field"><span>Edit note</span>
        <textarea id="mb-edit-note" rows="3">${esc(s.edit_note || "")}</textarea></label>
    </div>
  `;
}

function _renderMbReadOnlySummary(summary) {
  const s = summary || {};
  const event = s.event || {};
  const dateParts = [event.year, event.month, event.day].filter(Boolean).map(String);
  const dateText = s.date || (dateParts.length ? dateParts.join("-") : "");
  const artists = Array.isArray(s.artists) ? s.artists.filter(a => a && a.name) : [];
  const artistHtml = artists.map(a => {
    const mbid = a.mbid ? ` <span class="mb-submit-mbid">${esc(a.mbid)}</span>` : "";
    return `${esc(a.name)}${mbid}`;
  }).join(" &amp; ");
  const tracks = Array.isArray(s.tracks) ? s.tracks : [];
  const tracksHtml = tracks.length
    ? `<ol class="mb-submit-tracks">${tracks.map(t => `<li>
        <span class="mb-submit-track-title">${esc(t.title || "")}</span>
        <span class="mb-submit-track-length">${esc(_formatMbLength(t.length) || "")}</span>
      </li>`).join("")}</ol>`
    : `<span class="mb-submit-meta-soft">No tracklist was prefilled.</span>`;
  const rows = [];
  const row = (label, valueHtml) => {
    if (valueHtml) rows.push(`<dt>${esc(label)}</dt><dd>${valueHtml}</dd>`);
  };
  row("Title", esc(s.title || ""));
  row("Type", esc(s.type_label || s.type || ""));
  row("Release group", s.release_group ? `<span class="mb-submit-mbid">${esc(s.release_group)}</span>` : "");
  row("Status", esc(s.status_label || s.status || ""));
  row("Packaging", esc(s.packaging || ""));
  row("Release date", esc(dateText));
  row("Artist credit", artistHtml);
  row("Source link", s.url
    ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.url)}</a>${s.link_type_label ? ` <span class="mb-submit-meta-soft">· ${esc(s.link_type_label)}</span>` : ""}`
    : "");
  row("Tracklist", tracksHtml);
  row("Edit note", s.edit_note ? `<div class="mb-submit-edit-note">${esc(s.edit_note)}</div>` : "");
  const artwork = s.artwork_url
    ? `<div class="mb-edit-group mb-edit-cover-art">
        <span class="mb-edit-group-head"><span>Cover art</span></span>
        <img src="${esc(s.artwork_url)}" alt="Release artwork" width="72" height="72" loading="lazy">
        <p class="mb-edit-hint">Cover art is attached to the release in the Cover Art Archive after submission.</p>
      </div>`
    : "";
  return `<div class="mb-submit-section-title">Submitted details</div>
    <dl class="mb-submit-fields">${rows.join("")}</dl>
    ${artwork}`;
}

function _mbEditValues() {
  const val = id => {
    const el = document.getElementById(id);
    return el ? el.value : "";
  };
  const artists = [...document.querySelectorAll("#mb-edit-artists .mb-edit-artist-row")]
    .map(row => ({
      name: row.querySelector(".mb-edit-artist-name").value.trim(),
      mbid: row.querySelector(".mb-edit-artist-mbid").value.trim(),
    }));
  const tracks = [...document.querySelectorAll("#mb-edit-tracks .mb-edit-track-row")]
    .map(row => ({
      title: row.querySelector(".mb-edit-track-title").value.trim(),
      length: row.querySelector(".mb-edit-track-length").value.trim(),
    }));
  return {
    title: val("mb-edit-title").trim(),
    type: val("mb-edit-type"),
    releaseGroup: val("mb-edit-release-group").trim(),
    status: val("mb-edit-status"),
    packaging: val("mb-edit-packaging"),
    year: val("mb-edit-year").trim(),
    month: val("mb-edit-month").trim(),
    day: val("mb-edit-day").trim(),
    artists,
    url: val("mb-edit-url").trim(),
    tracks,
    editNote: val("mb-edit-note").trim(),
  };
}

function _mbDatePartsAreValid(v) {
  const year = Number(v.year), month = Number(v.month), day = Number(v.day);
  if (v.year && (!Number.isInteger(year) || year < 1 || year > 9999)) return false;
  if (v.month && (!Number.isInteger(month) || month < 1 || month > 12)) return false;
  if (v.day && (!Number.isInteger(day) || day < 1 || day > 31)) return false;
  if (v.year && v.month && v.day) {
    const d = new Date(year, month - 1, day);
    if (d.getFullYear() !== year || d.getMonth() !== month - 1 || d.getDate() !== day) return false;
  }
  return true;
}

function _mbEditValidation() {
  const v = _mbEditValues();
  const errors = [];
  if (!v.title) errors.push("Title is empty — set it before opening the editor.");
  const namedArtists = v.artists.filter(a => a.name);
  if (!namedArtists.length) errors.push("Artist credit is empty — add at least one artist.");
  v.artists.forEach((a, i) => {
    if (a.name && !a.mbid) return;
    if (a.mbid && !_mbIsUuid(a.mbid)) {
      errors.push(`Artist ${i + 1}${a.name ? ` (${a.name})` : ""} has an invalid MusicBrainz MBID — fix it or leave it blank.`);
    }
    if (!a.name && a.mbid) errors.push(`Artist ${i + 1} has an MBID but no name.`);
  });
  if (v.releaseGroup && !_mbIsUuid(v.releaseGroup)) {
    errors.push("Release group MBID looks invalid — fix it or leave it blank to create a new release group.");
  }
  if (!_mbDatePartsAreValid(v)) {
    errors.push("Release date looks invalid — check the year, month and day.");
  }
  v.tracks.forEach((t, i) => {
    if (t.title && t.length && _mbParseLengthInput(t.length) < 0) {
      errors.push(`Track ${i + 1} length should be like 3:45 (or plain seconds).`);
    }
  });
  return { ok: errors.length === 0, errors };
}

function _renderMbWarningsFromEdit(data) {
  const v = _mbEditValues();
  const summary = data.summary || {};
  const warnings = [...MB_EDIT_BASE_WARNINGS];
  if (!v.title) warnings.push("Title is empty; set it before opening the editor.");
  if (!v.year) warnings.push("Release date is missing or invalid; add it in the MusicBrainz editor.");
  if (!v.artists.some(a => a.name)) warnings.push("No artist credit could be prepared; set the artist credit in MusicBrainz.");
  if (!v.url) {
    warnings.push("No direct source release URL was found, so no URL relationship was prefilled.");
  } else if (!summary.link_type) {
    warnings.push("No MusicBrainz URL relationship type is configured for this source; the source URL was not prefilled.");
  }
  if (v.releaseGroup && _mbIsUuid(v.releaseGroup)) {
    warnings.push(`This release will be added to existing release group ${v.releaseGroup} instead of creating a new one.`);
  }
  if (!v.tracks.some(t => t.title)) warnings.push("No tracklist could be loaded; add tracks in the MusicBrainz editor.");
  mbSubmitWarningsEl.innerHTML = warnings.length
    ? `<div class="mb-submit-section-title">Before you open the editor</div>
       <ul class="mb-submit-warning-list">${warnings.map(w => `<li>${esc(w)}</li>`).join("")}</ul>`
    : "";
  mbSubmitWarningsEl.classList.toggle("hidden", !warnings.length);
}

function _buildMbSeedFromEdit(data) {
  const v = _mbEditValues();
  const validation = _mbEditValidation();
  if (!validation.ok) return null;
  const seed = {};
  seed.name = v.title;
  if (v.releaseGroup && _mbIsUuid(v.releaseGroup)) {
    // MusicBrainz reuses an existing release group when release_group is
    // seeded; type is only used to create a new release group.
    seed.release_group = v.releaseGroup;
  } else {
    seed.type = v.type || "other";
  }
  seed.status = v.status || "official";
  seed.packaging = v.packaging || "None";

  const year = Number(v.year), month = Number(v.month), day = Number(v.day);
  if (Number.isInteger(year) && year >= 1 && year <= 9999) {
    seed["events.0.date.year"] = String(year);
    if (Number.isInteger(month) && month >= 1 && month <= 12) {
      seed["events.0.date.month"] = String(month);
      if (Number.isInteger(day) && day >= 1 && day <= 31) {
        const d = new Date(year, month - 1, day);
        if (d.getFullYear() === year && d.getMonth() === month - 1 && d.getDate() === day) {
          seed["events.0.date.day"] = String(day);
        }
      }
    }
  }

  const summary = data.summary || {};
  if (v.url && summary.link_type) {
    seed["urls.0.url"] = v.url;
    seed["urls.0.link_type"] = String(summary.link_type);
  }

  const artists = v.artists.filter(a => a.name);
  artists.forEach((artist, index) => {
    const prefix = `artist_credit.names.${index}`;
    seed[`${prefix}.name`] = artist.name;
    seed[`${prefix}.artist.name`] = artist.name;
    if (_mbIsUuid(artist.mbid)) seed[`${prefix}.mbid`] = artist.mbid;
    if (index < artists.length - 1) seed[`${prefix}.join_phrase`] = " & ";
  });

  const tracks = v.tracks.filter(t => t.title);
  if (tracks.length) {
    seed["mediums.0.format"] = "digital media";
    tracks.forEach((track, index) => {
      const prefix = `mediums.0.track.${index}`;
      seed[`${prefix}.name`] = track.title;
      seed[`${prefix}.number`] = String(index + 1);
      const length = _mbParseLengthInput(track.length);
      if (length > 0) seed[`${prefix}.length`] = String(length);
    });
  }

  if (v.editNote) seed.edit_note = v.editNote;
  const originalSeed = data.seed || {};
  if (originalSeed.redirect_uri) seed.redirect_uri = originalSeed.redirect_uri;
  return seed;
}

function _markMbInvalid(el, invalid) {
  if (!el) return;
  el.classList.toggle("is-invalid", Boolean(invalid));
  if (invalid) el.setAttribute("aria-invalid", "true");
  else el.removeAttribute("aria-invalid");
}

function _syncMbReleaseGroupPickers() {
  const input = document.getElementById("mb-edit-release-group");
  const current = input ? input.value.trim().toLowerCase() : "";
  mbSubmitDuplicatesEl.querySelectorAll("[data-mb-use-rg]").forEach(btn => {
    const selected = Boolean(current) && (btn.dataset.mbUseRg || "").toLowerCase() === current;
    btn.classList.toggle("is-selected", selected);
    btn.setAttribute("aria-pressed", selected ? "true" : "false");
    btn.textContent = selected ? "Selected release group" : "Use this release group";
  });
}

function _refreshMbEditState() {
  const errEl = document.getElementById("mb-submit-edit-error");
  const titleEl = document.getElementById("mb-edit-title");
  if (!titleEl) {
    // Submitted state renders a read-only summary; there is nothing to edit.
    if (errEl) {
      errEl.textContent = "";
      errEl.classList.add("hidden");
    }
    _syncMbReleaseGroupPickers();
    updateMusicBrainzOpenButton();
    return;
  }
  const values = _mbEditValues();
  const validation = _mbEditValidation();
  if (errEl) {
    errEl.textContent = validation.errors.join(" ");
    errEl.classList.toggle("hidden", validation.ok);
  }
  _markMbInvalid(titleEl, !values.title);
  const rgEl = document.getElementById("mb-edit-release-group");
  _markMbInvalid(rgEl, Boolean(values.releaseGroup && !_mbIsUuid(values.releaseGroup)));
  const dateOk = _mbDatePartsAreValid(values);
  ["mb-edit-year", "mb-edit-month", "mb-edit-day"].forEach(id => {
    _markMbInvalid(document.getElementById(id), !dateOk);
  });
  document.querySelectorAll("#mb-edit-artists .mb-edit-artist-row").forEach(row => {
    const name = row.querySelector(".mb-edit-artist-name").value.trim();
    const mbidInput = row.querySelector(".mb-edit-artist-mbid");
    const mbid = mbidInput.value.trim();
    const bad = (mbid && !_mbIsUuid(mbid)) || (!name && Boolean(mbid));
    _markMbInvalid(mbidInput, bad);
  });
  document.querySelectorAll("#mb-edit-tracks .mb-edit-track-row").forEach(row => {
    const title = row.querySelector(".mb-edit-track-title").value.trim();
    const lengthInput = row.querySelector(".mb-edit-track-length");
    const length = lengthInput.value.trim();
    _markMbInvalid(lengthInput, Boolean(title && length && _mbParseLengthInput(length) < 0));
  });
  _syncMbReleaseGroupPickers();
  if (_mbSubmitData) _renderMbWarningsFromEdit(_mbSubmitData);
  updateMusicBrainzOpenButton();
}

function _renumberMbTracks() {
  const rows = [...document.querySelectorAll("#mb-edit-tracks .mb-edit-track-row")];
  rows.forEach((row, i) => {
    const num = row.querySelector(".mb-edit-track-number");
    if (num) num.textContent = String(i + 1);
    const up = row.querySelector('[data-move-track="up"]');
    const down = row.querySelector('[data-move-track="down"]');
    if (up) {
      up.disabled = i === 0;
      up.setAttribute("aria-label", `Move track ${i + 1} up`);
    }
    if (down) {
      down.disabled = i === rows.length - 1;
      down.setAttribute("aria-label", `Move track ${i + 1} down`);
    }
  });
}

function renderMusicBrainzPreview(data) {
  const summary = data.summary || {};
  const source = data.source || {};
  const state = data.state || {};
  const duplicates = data.duplicates || {};
  const matches = Array.isArray(duplicates.matches) ? duplicates.matches : [];
  const warnings = Array.isArray(data.warnings) ? data.warnings : [];
  const dupWarnings = Array.isArray(duplicates.warnings) ? duplicates.warnings : [];
  const artists = (summary.artists || []).map(a => a.name).filter(Boolean);
  const allowPick = !state.submitted;

  mbSubmitTitle.textContent = state.submitted
    ? "MusicBrainz submission"
    : "Submit to MusicBrainz";
  mbSubmitReleaseEl.innerHTML = html`
    <div class="mb-submit-release-title">${summary.title || "Untitled"}</div>
    <div class="mb-submit-release-meta">${artists.join(" & ")}${source.label ? ` · from ${source.label}` : ""}</div>
  `;

  let stateHtml = "";
  if (state.submitted) {
    const when = state.submitted_at ? ` on ${esc(_formatMbTimestamp(state.submitted_at))}` : "";
    const link = state.release_url
      ? ` <a href="${esc(state.release_url)}" target="_blank" rel="noopener">View release on MusicBrainz ↗</a>`
      : "";
    const artLink = state.release_mbid && summary.artwork_url
      ? ` <a href="${esc(mbCoverArtAddUrl(state.release_mbid, summary.artwork_url, source.view_url || ""))}" target="_blank" rel="noopener">Add cover art ↗</a>`
      : "";
    stateHtml = `<div class="mb-submit-banner is-submitted">
      <strong>Already submitted to MusicBrainz${when}.</strong>${link}${artLink}
      <span class="mb-submit-banner-soft">No need to submit it again.</span>
    </div>`;
  } else if (state.opened) {
    const when = state.opened_at ? ` on ${esc(_formatMbTimestamp(state.opened_at))}` : "";
    stateHtml = `<div class="mb-submit-banner is-opened">
      The prefilled editor was opened${when}, but no submission has been confirmed yet.
      Reopen it if you still need to submit the release.
    </div>`;
  }
  mbSubmitStateEl.innerHTML = stateHtml;

  let dupHtml = "";
  if (!duplicates.checked) {
    dupHtml += `<div class="mb-submit-warning-note">
      <strong>MusicBrainz duplicate check did not finish.</strong>
      ${matches.length
        ? "Showing the matches that were found, plus any matches already in your app."
        : "Showing matches already in your app only. Please check MusicBrainz before saving."}
      ${dupWarnings.length ? ` ${dupWarnings.map(w => esc(w)).join(" ")}` : ""}
    </div>`;
  }
  if (matches.length) {
    dupHtml += `<div class="mb-submit-section-title">Existing MusicBrainz matches (${matches.length})</div>
      <p class="mb-submit-section-hint">Check these before submitting — adding a release to an existing release group or updating an existing release is usually better than creating a duplicate.</p>
      <ul class="mb-submit-match-list">${matches.map(m => _renderMbDuplicateMatch(m, allowPick)).join("")}</ul>`;
  } else if (duplicates.checked) {
    dupHtml += `<div class="mb-submit-ok">No existing MusicBrainz release or release group matched this title for this artist.</div>`;
  }
  mbSubmitDuplicatesEl.innerHTML = dupHtml;

  // Warnings about the editable prefill fields are recomputed from the
  // editor's current values; only fetch-fallback warnings stay server-side.
  // A submitted release shows a read-only summary instead of edit controls.
  MB_EDIT_BASE_WARNINGS.length = 0;
  if (state.submitted) {
    mbSubmitWarningsEl.innerHTML = "";
    mbSubmitWarningsEl.classList.add("hidden");
    mbSubmitSummaryEl.innerHTML = _renderMbReadOnlySummary(summary);
  } else {
    MB_EDIT_BASE_WARNINGS.push(...warnings.filter(w =>
      w.startsWith("Could not fetch") || w.startsWith("Using the stored track titles")));
    mbSubmitWarningsEl.classList.remove("hidden");
    mbSubmitSummaryEl.innerHTML = _renderMbEditableSummary(summary);
    _renumberMbTracks();
  }

  mbSubmitNoteEl.classList.toggle("hidden", Boolean(state.submitted));
  mbSubmitNoteEl.textContent =
    "MusicBrainz opens in a new tab with these fields prefilled. Sign in there yourself, review and fix anything that looks wrong, then submit the form on MusicBrainz. Music Release Tracker never sees or stores your MusicBrainz password.";

  const needAck = Boolean(!state.submitted && data.can_submit && data.requires_ack);
  mbSubmitAck.checked = false;
  mbSubmitAckWrap.classList.toggle("hidden", !needAck);
  if (needAck) {
    if (matches.length && duplicates.checked) {
      mbSubmitAckLabel.textContent =
        `I checked the ${matches.length} existing MusicBrainz match${matches.length === 1 ? "" : "es"} above and confirm this is not a duplicate.`;
    } else if (matches.length && !duplicates.checked) {
      mbSubmitAckLabel.textContent =
        "I checked the matches above and understand the MusicBrainz duplicate check did not finish; I still want to open the editor.";
    } else {
      mbSubmitAckLabel.textContent =
        "MusicBrainz could not finish checking for duplicates. I confirm I want to open the editor anyway and will check MusicBrainz before saving.";
    }
  } else {
    mbSubmitAckLabel.textContent = "";
  }

  mbSubmitCancelBtn.textContent = state.submitted ? "Close" : "Cancel";
  mbSubmitOpenBtn.classList.toggle("hidden", Boolean(state.submitted) || !data.can_submit);
  _refreshMbEditState();
}

function updateMusicBrainzOpenButton() {
  const data = _mbSubmitData;
  const hasEdit = Boolean(document.getElementById("mb-edit-title"));
  const editOk = !hasEdit || _mbEditValidation().ok;
  const enabled = Boolean(
    data && data.can_submit && editOk && (!data.requires_ack || mbSubmitAck.checked)
  );
  mbSubmitOpenBtn.disabled = !enabled;
  if (data && data.state && data.state.opened && !data.state.submitted) {
    mbSubmitOpenBtn.textContent = "Reopen prefilled editor";
  } else {
    mbSubmitOpenBtn.textContent = "Open prefilled editor";
  }
}

function openMusicBrainzPrefilledEditor() {
  const data = _mbSubmitData;
  if (!data || !data.can_submit || (data.state && data.state.submitted)) return;
  if (data.requires_ack && !mbSubmitAck.checked) return;
  const target = _mbSubmitTarget;
  const seed = _buildMbSeedFromEdit(data);
  if (!seed) {
    _refreshMbEditState();
    return;
  }
  const form = document.createElement("form");
  form.method = "POST";
  form.action = data.action_url || "https://musicbrainz.org/release/add";
  form.target = "_blank";
  form.acceptCharset = "UTF-8";
  form.style.display = "none";
  for (const [name, value] of Object.entries(seed)) {
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = name;
    input.value = value == null ? "" : String(value);
    form.appendChild(input);
  }
  document.body.appendChild(form);
  // Submit synchronously inside the click handler so browsers treat the new
  // tab as user-initiated (no popup blocker); clean the form up afterwards.
  form.submit();
  setTimeout(() => form.remove(), 1000);
  closeMusicBrainzSubmit();
  showToast("Opened MusicBrainz editor in a new tab — review and submit it there.");

  if (!target) return;
  apiRaw(`/api/releases/${encodeURIComponent(target.releaseId)}/musicbrainz/opened`, {
    method: "POST",
    json: { ids: target.ids },
    allowError: true,
  }).then(resp => {
    if (resp && resp.ok) {
      if (typeof loadReleases === "function") loadReleases();
    } else {
      showToast("Opened MusicBrainz editor, but couldn't record that it was opened.");
    }
  }).catch(() => {
    showToast("Opened MusicBrainz editor, but couldn't record that it was opened.");
  });
}

mbSubmitOpenBtn.addEventListener("click", openMusicBrainzPrefilledEditor);
mbSubmitCancelBtn.addEventListener("click", closeMusicBrainzSubmit);
mbSubmitCloseBtn.addEventListener("click", closeMusicBrainzSubmit);
mbSubmitAck.addEventListener("change", updateMusicBrainzOpenButton);
// Editable prefill: live validation/warnings, add/remove artist and track rows.
mbSubmitSummaryEl.addEventListener("input", () => {
  if (_mbSubmitData) _refreshMbEditState();
});
mbSubmitSummaryEl.addEventListener("change", () => {
  if (_mbSubmitData) _refreshMbEditState();
});
mbSubmitSummaryEl.addEventListener("click", e => {
  const removeArtist = e.target.closest("[data-remove-artist]");
  if (removeArtist) {
    removeArtist.closest(".mb-edit-artist-row").remove();
    const container = document.getElementById("mb-edit-artists");
    if (container && !container.querySelector(".mb-edit-artist-row")) {
      container.insertAdjacentHTML("beforeend", _mbArtistRowHtml({}));
    }
    _refreshMbEditState();
    return;
  }
  const moveTrack = e.target.closest("[data-move-track]");
  if (moveTrack) {
    const row = moveTrack.closest(".mb-edit-track-row");
    const container = document.getElementById("mb-edit-tracks");
    if (row && container) {
      const direction = moveTrack.dataset.moveTrack;
      if (direction === "up" && row.previousElementSibling) {
        container.insertBefore(row, row.previousElementSibling);
      } else if (direction === "down" && row.nextElementSibling) {
        container.insertBefore(row.nextElementSibling, row);
      }
      _renumberMbTracks();
      _refreshMbEditState();
      if (!moveTrack.disabled) {
        moveTrack.focus();
      } else {
        const titleInput = row.querySelector(".mb-edit-track-title");
        if (titleInput) titleInput.focus();
      }
    }
    return;
  }
  const removeTrack = e.target.closest("[data-remove-track]");
  if (removeTrack) {
    removeTrack.closest(".mb-edit-track-row").remove();
    _renumberMbTracks();
    _refreshMbEditState();
    return;
  }
  if (e.target.closest("#mb-edit-add-artist")) {
    const container = document.getElementById("mb-edit-artists");
    if (container) {
      container.insertAdjacentHTML("beforeend", _mbArtistRowHtml({}));
      const nameInput = container.querySelector(".mb-edit-artist-row:last-child .mb-edit-artist-name");
      if (nameInput) nameInput.focus();
    }
    _refreshMbEditState();
    return;
  }
  if (e.target.closest("#mb-edit-add-track")) {
    const container = document.getElementById("mb-edit-tracks");
    if (container) {
      const count = container.querySelectorAll(".mb-edit-track-row").length;
      container.insertAdjacentHTML("beforeend", _mbTrackRowHtml({}, count));
      _renumberMbTracks();
      const titleInput = container.querySelector(".mb-edit-track-row:last-child .mb-edit-track-title");
      if (titleInput) titleInput.focus();
    }
    _refreshMbEditState();
  }
});
mbSubmitDuplicatesEl.addEventListener("click", e => {
  const pick = e.target.closest("[data-mb-use-rg]");
  if (!pick) return;
  const input = document.getElementById("mb-edit-release-group");
  if (!input) return;
  input.value = pick.dataset.mbUseRg || "";
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.focus();
});
mbSubmitModal.addEventListener("click", e => {
  if (e.target === mbSubmitModal) closeMusicBrainzSubmit();
});
document.addEventListener("keydown", e => {
  if (mbSubmitModal.classList.contains("hidden")) return;
  if (e.key === "Escape") {
    closeMusicBrainzSubmit();
    return;
  }
  if (e.key !== "Tab") return;
  const focusables = [...mbSubmitModal.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
  )].filter(el => !el.hidden && el.getClientRects().length > 0);
  if (!focusables.length) {
    e.preventDefault();
    return;
  }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const active = document.activeElement;
  if (e.shiftKey) {
    if (active === first || !mbSubmitModal.contains(active)) {
      e.preventDefault();
      last.focus();
    }
  } else if (active === last || !mbSubmitModal.contains(active)) {
    e.preventDefault();
    first.focus();
  }
});

// Handle the redirect back from MusicBrainz. The server already consumed the
// one-time token and recorded the release MBID; this shows the outcome, strips
// the return query params from the address bar and refreshes the feed so the
// card flips to its Submitted state.
function handleMbSubmitReturn(result) {
  if (!result) return;
  delete window.__MB_SUBMIT_RETURN__;
  try {
    const url = new URL(location.href);
    if (url.searchParams.has("mb_submit") || url.searchParams.has("release_mbid")) {
      url.searchParams.delete("mb_submit");
      url.searchParams.delete("release_mbid");
      history.replaceState(
        history.state,
        "",
        url.pathname + (url.search || "") + (url.hash || "")
      );
    }
  } catch { /* ignore malformed URLs */ }

  if (result.status === "submitted") {
    const releaseUrl = result.release_url || "";
    const coverArtUrl = result.cover_art_url || "";
    showToast(
      result.message || "MusicBrainz submission recorded.",
      coverArtUrl ? "Add cover art" : (releaseUrl ? "Open on MB" : null),
      coverArtUrl
        ? () => window.open(coverArtUrl, "_blank", "noopener")
        : (releaseUrl ? () => window.open(releaseUrl, "_blank", "noopener") : null),
      10000
    );
    if (typeof loadReleases === "function") loadReleases();
  } else {
    showToast(result.message || "MusicBrainz submission was not recorded.", null, null, 9000);
  }
}

