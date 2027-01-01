// Optional, synthesized interface sounds. The scan completion chime has its
// own preference in check.js and is deliberately independent of this layer.
const INTERFACE_SOUND_KEY = "mrt_interface_sound";
const INTERFACE_SOUND_DEFAULTS = { enabled: true, volume: 0.35 };
let interfaceSound = { ...INTERFACE_SOUND_DEFAULTS, ready: false };

function readInterfaceSoundPreference() {
  try {
    const raw = JSON.parse(localStorage.getItem(INTERFACE_SOUND_KEY) || "null");
    if (raw && typeof raw === "object") {
      const volume = Number(raw.volume);
      return {
        enabled: raw.enabled === false ? false : true,
        volume: Number.isFinite(volume) ? Math.max(0, Math.min(1, volume)) : INTERFACE_SOUND_DEFAULTS.volume,
      };
    }
  } catch { /* An unavailable or invalid preference: use the defaults. */ }
  return { ...INTERFACE_SOUND_DEFAULTS };
}

function saveInterfaceSoundPreference() {
  try {
    localStorage.setItem(INTERFACE_SOUND_KEY, JSON.stringify({
      enabled: interfaceSound.enabled, volume: interfaceSound.volume,
    }));
  } catch { /* Sounds still work for this session without storage. */ }
}

function syncInterfaceSoundUI() {
  const toggle = document.getElementById("interface-sounds-enabled");
  const volume = document.getElementById("interface-sound-volume");
  const status = document.getElementById("interface-sounds-status");
  const preview = document.getElementById("interface-sound-preview");
  if (toggle) toggle.checked = interfaceSound.enabled;
  if (preview) preview.disabled = !interfaceSound.ready || !interfaceSound.enabled || interfaceSound.volume === 0;
  if (status) status.classList.toggle("error", !interfaceSound.ready || status.dataset.previewError === "true");
  if (volume) {
    volume.disabled = !interfaceSound.enabled;
    const volumeText = String(Math.round(interfaceSound.volume * 100));
    if (volume.dataset.userAdjustment !== "1") volume.value = volumeText;
    volume.setAttribute("aria-valuetext", `${volume.value}%`);
  }
  if (status) {
    if (!interfaceSound.ready) status.textContent = "Unavailable in this browser.";
    else if (!interfaceSound.enabled) status.textContent = "Off. The scan completion chime has its own setting.";
    else if (interfaceSound.volume === 0) status.textContent = "Muted. The scan completion chime has its own setting.";
    else status.textContent = `On at ${Math.round(interfaceSound.volume * 100)}% volume. The scan completion chime has its own setting.`;
    if (status.dataset.previewError === "true") status.textContent = "Preview could not start. Check this browser's audio permissions and try again.";
    else if (status.dataset.previewError === "false" && interfaceSound.ready && interfaceSound.enabled && interfaceSound.volume > 0) {
      status.textContent = `Preview sent at ${Math.round(interfaceSound.volume * 100)}% volume. Do not hear it? Check your device or browser volume.`;
    }
  }
}

function initInterfaceSounds() {
  interfaceSound = { ...readInterfaceSoundPreference(), ready: false, generation: 0, stopper: null, playPreview: null };
  const toggle = document.getElementById("interface-sounds-enabled");
  const volume = document.getElementById("interface-sound-volume");
  const status = document.getElementById("interface-sounds-status");
  if (status) status.dataset.previewError = "";
  syncInterfaceSoundUI();
  toggle?.addEventListener("change", () => {
    interfaceSound.enabled = toggle.checked;
    saveInterfaceSoundPreference();
    status.dataset.previewError = "";
    syncInterfaceSoundUI();
    toggle.dispatchEvent(new CustomEvent("interface-sounds-enabled"));
  });
  volume?.addEventListener("input", () => {
    if (!interfaceSound.enabled) return;
    volume.dataset.userAdjustment = "1";
    if (status) status.textContent = `${volume.value}% volume. Release to save.`;
  });
  volume?.addEventListener("change", () => {
    if (volume.dataset.userAdjustment !== "1") return;
    volume.dataset.userAdjustment = "";
    const percent = Number(volume.value);
    interfaceSound.volume = Number.isFinite(percent) ? Math.max(0, Math.min(100, percent)) / 100 : INTERFACE_SOUND_DEFAULTS.volume;
    status.dataset.previewError = "";
    saveInterfaceSoundPreference();
    syncInterfaceSoundUI();
    void interfaceSound.playPreview?.();
  });
  void loadInterfaceSounds();
}

function playInterfaceSound(kind) {
  if (!interfaceSound.ready || !interfaceSound.enabled || interfaceSound.volume === 0) return;
  if (!["success", "warning", "error", "select"].includes(kind)) return;
  window.musicReleaseSounds?.outcome(kind);
}

function pulseInterfaceSound(cue, emphasis = "subtle") {
  if (!interfaceSound.ready) return;
  if (!["open", "close", "select", "success", "warning", "error"].includes(cue)) return;
  window.musicReleaseSounds?.play(cue, { emphasis });
}

function disconnectInterfaceSounds() {
  interfaceSound.stopper?.();
  interfaceSound.stopper = null;
  window.musicReleaseSounds = undefined;
}

async function loadInterfaceSounds() {
  const generation = ++interfaceSound.generation;
  disconnectInterfaceSounds();
  const toggle = document.getElementById("interface-sounds-enabled");
  const volume = document.getElementById("interface-sound-volume");
  const preview = document.getElementById("interface-sound-preview");
  let api;
  try {
    api = await import("/static/vendor/ruido/index.js");
    // The user asked not to hear UI sounds (independent from colour themes).
    api.setEnabled(interfaceSound.enabled);
    api.setVolume(interfaceSound.volume);
    api.setTheme("glass");
    api.bind();
  } catch (error) {
    console.warn("Interface sounds are unavailable", error);
  }
  if (generation !== interfaceSound.generation) {
    // The user switched it off (or reloaded) while the module was loading.
    if (api) { api.setEnabled(false); api.stopAll(); }
    return;
  }
  interfaceSound.ready = Boolean(api);
  if (api) {
    interfaceSound.stopper = api.stopAll;
    window.musicReleaseSounds = {
      play: (cue, options = {}) => {
        if (!interfaceSound.enabled || interfaceSound.volume === 0) return;
        api.play(cue, options);
      },
      outcome: (kind = "success") => playInterfaceSound(kind),
    };
  }
  syncInterfaceSoundUI();
  const status = document.getElementById("interface-sounds-status");
  let lastPreview = null;
  if (api) {
    interfaceSound.playPreview = async () => {
      if (!interfaceSound.enabled || !api.isEnabled() || interfaceSound.volume === 0) return;
      if (!await api.unlock()) {
        status.dataset.previewError = "true";
        syncInterfaceSoundUI();
        return;
      }
      if (!interfaceSound.enabled || generation !== interfaceSound.generation) return;
      lastPreview?.stop();
      lastPreview = api.play("success", { emphasis: "strong" });
      status.dataset.previewError = lastPreview.playing ? "false" : "true";
      syncInterfaceSoundUI();
    };
    preview?.addEventListener("click", () => void interfaceSound.playPreview());
    toggle?.addEventListener("interface-sounds-enabled", () => {
      api.setEnabled(interfaceSound.enabled);
      if (interfaceSound.enabled) {
        api.unlock().then((running) => {
          if (running && interfaceSound.enabled && generation === interfaceSound.generation) {
            api.play("toggle", { pitch: interfaceSound.volume > 0 ? 2 : 0 });
          }
        });
      }
    });
    volume?.addEventListener("interface-sounds-enabled", () => api.setVolume(interfaceSound.volume));
  }
  const disconnect = () => {
    lastPreview?.stop();
    lastPreview = null;
    api?.stopAll();
    api?.setEnabled(false);
  };
  window.addEventListener("pagehide", disconnect);
  interfaceSound.stopper = () => {
    disconnect();
    window.removeEventListener("pagehide", disconnect);
  };
}

function registerInterfaceSounds(elements) {
  for (const el of elements) {
    if (!el || el.hasAttribute("data-ruido") || el.closest('[aria-disabled="true"]')) continue;
    const explicit = el.dataset.soundCue;
    if (explicit === "none") continue;
    el.dataset.ruido = explicit || "tap";
    if (explicit === "open" || explicit === "close" || explicit === "select") {
      // These usually have a state-change handler of their own (which also
      // covers Esc and outside clicks). Do not play the result on release.
      el.dataset.ruidoOn = "press";
    } else if (el.type !== "checkbox" && el.getAttribute("role") !== "switch" && !el.closest("label.checkbox-label, label.settings-toggle")) {
      if (!el.hasAttribute("data-ruido-on")) el.dataset.ruidoOn = "press";
      el.dataset.ruidoRelease = "";
      if (el.classList.contains("nav-btn-quiet") || el.classList.contains("popup-close-btn") || el.hasAttribute("data-template-sound")) {
        el.dataset.ruidoEmphasis = "subtle";
      }
    }
  }
}

function registerTemplateSound(el) {
  if (!el || el.hasAttribute("data-ruido") || el.closest('[aria-disabled="true"]')) return;
  if (el.dataset.soundCue === "none") return;
  el.dataset.ruidoOn = "press";
  el.dataset.ruido = "tap";
  el.dataset.ruidoEmphasis = "subtle";
}

// Mark action buttons, not whole cards or links in prose. Accordions and
// expansions signal "open" only when a handler changes their state.
function decorateInterfaceSounds(root = document) {
  const selector = 'button[data-action], [data-dialog-action], [data-result-action], [data-add-artist]';
  registerInterfaceSounds(root.querySelectorAll(selector));
  // Template sounds still need a press marker; their completion is played by
  // the handler which performs the action, not from the button markup.
  root.querySelectorAll('[data-template-sound]').forEach(registerTemplateSound);
}

function initInterfaceSoundAttributes() {
  decorateInterfaceSounds(document);
  const observer = new MutationObserver(mutations => {
    for (const mutation of mutations) {
      for (const node of mutation.addedNodes) {
        if (node.nodeType !== Node.ELEMENT_NODE) continue;
        if (node.matches('.nav-btn, button[type="button"], button:not([type])')) {
          registerInterfaceSounds([node]);
        }
        decorateInterfaceSounds(node);
      }
    }
  });
  observer.observe(document.body, { childList: true, subtree: true });
}

function bindInterfaceSoundOutcomes() {
  document.addEventListener("change", e => {
    if (e.target.matches?.("#confirm-modal-open, #mb-submit-open")) {
      const enabled = !e.target.disabled;
      e.target.dataset.ruido = enabled ? "tap" : "";
      e.target.toggleAttribute("data-ruido-release", enabled);
    }
  });
  document.addEventListener("click", e => {
    const result = e.target.closest?.('[data-template-sound]');
    if (!result) return;
    const cue = result.dataset.soundCue;
    if (["open", "close", "select", "success", "warning", "error"].includes(cue)) {
      pulseInterfaceSound(cue, cue === "success" ? "subtle" : "normal");
    }
  });
}
