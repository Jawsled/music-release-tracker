// --- Themes ---
// Every theme is a small set of core colors. The remaining CSS custom
// properties (muted text shades, danger surfaces, hover tints, contrast text)
// are derived from those core colors, so a custom theme only needs a handful
// of values to stay internally consistent.
//
// The active theme is applied as inline custom properties on <html>, cached
// in localStorage for a flash-free first paint (see applyCachedTheme, called
// from <head>), and persisted in the app's settings.

const THEME_CACHE_KEY = "mrt_theme_cache";
const THEME_DEFAULT_ID = "warm";
const THEME_CUSTOM_ID = "custom";

const THEME_CORE_KEYS = [
  "bg", "bg-deep", "surface-dim", "surface", "surface-raised", "surface-hover", "surface-active",
  "border", "border-strong", "border-emphasis", "border-hover",
  "text", "text-strong", "text-muted", "text-dim", "text-faint",
  "accent", "danger", "success", "warn",
];

const THEME_CORE_GROUPS = [
  { title: "Backgrounds", keys: ["bg", "bg-deep", "surface-dim", "surface", "surface-raised", "surface-hover", "surface-active"] },
  { title: "Borders", keys: ["border", "border-strong", "border-emphasis", "border-hover"] },
  { title: "Text", keys: ["text", "text-strong", "text-muted", "text-dim", "text-faint"] },
  { title: "Accents & status", keys: ["accent", "danger", "success", "warn"] },
];

const THEME_CORE_LABELS = {
  bg: "Background",
  "bg-deep": "Deep bg",
  "surface-dim": "Surface dim",
  surface: "Surface",
  "surface-raised": "Raised",
  "surface-hover": "Hover surface",
  "surface-active": "Active surface",
  border: "Border",
  "border-strong": "Strong border",
  "border-emphasis": "Emphasis border",
  "border-hover": "Border hover",
  text: "Text",
  "text-strong": "Strong text",
  "text-muted": "Muted text",
  "text-dim": "Dim text",
  "text-faint": "Faint text",
  accent: "Accent",
  danger: "Danger",
  success: "Success",
  warn: "Warning",
};

const THEME_PRESETS = [
  {
    id: "warm",
    name: "Warm",
    scheme: "dark",
    core: {
      bg: "#171512", "bg-deep": "#1b1815", "surface-dim": "#201c18", surface: "#251f1a",
      "surface-raised": "#2c251f", "surface-hover": "#3d342b", "surface-active": "#4a3f34",
      border: "#35302a", "border-strong": "#443d35", "border-emphasis": "#575044", "border-hover": "#655d50",
      text: "#e8e2d8", "text-strong": "#efe9df", "text-muted": "#a39a8d", "text-dim": "#968d7f", "text-faint": "#8d8577",
      accent: "#c08a5a", danger: "#b06a5a", success: "#8a8468", warn: "#c4a86a",
    },
    extra: {
      "text-heading": "#d8d0c2", "text-soft": "#cfc6b8", "text-dim-2": "#9c9484",
      "text-faint-2": "#9c9484", "text-label": "#b3a994", "text-track": "#b8ae9d", "text-link": "#bab0a0",
      "surface-danger": "#2e211d", "surface-danger-hover": "#3d2a24",
      "border-danger": "#6b4238", "border-warm": "#a8987c",
      "danger-bright": "#d97f6a", "success-bright": "#a89e82", "warn-bright": "#e0a878",
      "on-accent": "#171512", "on-danger": "#171512", "on-success": "#171512", "on-warn": "#171512",
    },
  },
  {
    id: "nord",
    name: "Nord",
    scheme: "dark",
    core: {
      bg: "#2e3440", "bg-deep": "#272c36", "surface-dim": "#2b303b", surface: "#343b49",
      "surface-raised": "#3b4252", "surface-hover": "#434c5e", "surface-active": "#4c566a",
      border: "#3d4656", "border-strong": "#4c566a", "border-emphasis": "#5b677e", "border-hover": "#6b7890",
      text: "#d8dee9", "text-strong": "#eceff4", "text-muted": "#a7b3c6", "text-dim": "#94a1b7", "text-faint": "#7f8da4",
      accent: "#88c0d0", danger: "#bf616a", success: "#a3be8c", warn: "#ebcb8b",
    },
    extra: {
      "text-heading": "#e5e9f0", "text-soft": "#d8dee9", "text-label": "#b6c2d4",
      "text-track": "#c7d0de", "text-link": "#bcc8d8", "border-warm": "#88c0d0",
      "danger-bright": "#d07a82", "success-bright": "#b8d1a3", "warn-bright": "#f0d69f",
    },
  },
  {
    id: "dracula",
    name: "Dracula",
    scheme: "dark",
    core: {
      bg: "#282a36", "bg-deep": "#21222c", "surface-dim": "#21222c", surface: "#2b2d3a",
      "surface-raised": "#343746", "surface-hover": "#44475a", "surface-active": "#55596e",
      border: "#3d4152", "border-strong": "#4d5166", "border-emphasis": "#6272a4", "border-hover": "#7b8ac0",
      text: "#f8f8f2", "text-strong": "#ffffff", "text-muted": "#b8b9c8", "text-dim": "#a4a6b8", "text-faint": "#7f8296",
      accent: "#bd93f9", danger: "#ff5555", success: "#50fa7b", warn: "#f1fa8c",
    },
    extra: {
      "text-heading": "#f8f8f2", "text-soft": "#e2e2dc", "text-label": "#c5c6d4",
      "text-track": "#dedee8", "text-link": "#d0d1e0", "border-warm": "#bd93f9",
      "danger-bright": "#ff6e6e", "success-bright": "#69ff8f", "warn-bright": "#ffb86c",
    },
  },
  {
    id: "catppuccin-mocha",
    name: "Catppuccin Mocha",
    scheme: "dark",
    core: {
      bg: "#1e1e2e", "bg-deep": "#181825", "surface-dim": "#181825", surface: "#24273a",
      "surface-raised": "#313244", "surface-hover": "#45475a", "surface-active": "#585b70",
      border: "#36394c", "border-strong": "#45475a", "border-emphasis": "#585b70", "border-hover": "#6c7086",
      text: "#cdd6f4", "text-strong": "#f5f6fb", "text-muted": "#a6adc8", "text-dim": "#9399b2", "text-faint": "#7f849c",
      accent: "#cba6f7", danger: "#f38ba8", success: "#a6e3a1", warn: "#f9e2af",
    },
    extra: {
      "text-heading": "#e6e9fa", "text-soft": "#dce1f7", "text-label": "#bac2de",
      "text-track": "#d5dcf5", "text-link": "#c8d0ee", "border-warm": "#cba6f7",
      "danger-bright": "#f6a5bc", "success-bright": "#bceab8", "warn-bright": "#fbe8c0",
    },
  },
  {
    id: "catppuccin-latte",
    name: "Catppuccin Latte",
    scheme: "light",
    core: {
      bg: "#eff1f5", "bg-deep": "#e6e9ef", "surface-dim": "#e6e9ef", surface: "#e9ebf2",
      "surface-raised": "#f7f8fb", "surface-hover": "#dfe3ec", "surface-active": "#ccd0da",
      border: "#ccd0da", "border-strong": "#bcc0cc", "border-emphasis": "#acb0be", "border-hover": "#9ca0b0",
      text: "#4c4f69", "text-strong": "#2f3147", "text-muted": "#6c6f85", "text-dim": "#7c7f93", "text-faint": "#8c8fa1",
      accent: "#8839ef", danger: "#d20f39", success: "#40a02b", warn: "#df8e1d",
    },
    extra: {
      "text-heading": "#3a3d58", "text-soft": "#5c5f77", "text-label": "#5c5f77",
      "text-track": "#4c4f69", "text-link": "#5c5f77", "border-warm": "#8839ef",
      "surface-danger": "#f7dfe4", "surface-danger-hover": "#f1c9d2", "border-danger": "#d98a9d",
      "danger-bright": "#b80d32", "success-bright": "#368a25", "warn-bright": "#bf7a18",
    },
  },
  {
    id: "tokyo-night",
    name: "Tokyo Night",
    scheme: "dark",
    core: {
      bg: "#1a1b26", "bg-deep": "#16161e", "surface-dim": "#16161e", surface: "#1f2335",
      "surface-raised": "#24283b", "surface-hover": "#2f3549", "surface-active": "#3b4261",
      border: "#2b3048", "border-strong": "#3b4261", "border-emphasis": "#545c7e", "border-hover": "#6b7394",
      text: "#c0caf5", "text-strong": "#e0e6ff", "text-muted": "#9aa5ce", "text-dim": "#8993b8", "text-faint": "#737da3",
      accent: "#7aa2f7", danger: "#f7768e", success: "#9ece6a", warn: "#e0af68",
    },
    extra: {
      "text-heading": "#d5dcfa", "text-soft": "#c8d1f7", "text-label": "#a9b4da",
      "text-track": "#b8c2ea", "text-link": "#b4bfe8", "border-warm": "#7aa2f7",
      "danger-bright": "#ff8fa3", "success-bright": "#b4dc88", "warn-bright": "#ecc07f",
    },
  },
  {
    id: "gruvbox-dark",
    name: "Gruvbox Dark",
    scheme: "dark",
    core: {
      bg: "#282828", "bg-deep": "#1d2021", "surface-dim": "#1d2021", surface: "#32302f",
      "surface-raised": "#3c3836", "surface-hover": "#504945", "surface-active": "#665c54",
      border: "#3c3836", "border-strong": "#504945", "border-emphasis": "#665c54", "border-hover": "#7c6f64",
      text: "#ebdbb2", "text-strong": "#fbf1c7", "text-muted": "#bdae93", "text-dim": "#a89984", "text-faint": "#928374",
      accent: "#fabd2f", danger: "#fb4934", success: "#b8bb26", warn: "#fe8019",
    },
    extra: {
      "text-heading": "#f2e5bc", "text-soft": "#e0d0ab", "text-label": "#c9b99c",
      "text-track": "#d5c4a1", "text-link": "#d0c0a5", "border-warm": "#fabd2f",
      "danger-bright": "#ff6659", "success-bright": "#d0d34a", "warn-bright": "#ff9b4a",
    },
  },
  {
    id: "rose-pine",
    name: "Rosé Pine",
    scheme: "dark",
    core: {
      bg: "#191724", "bg-deep": "#16141f", "surface-dim": "#16141f", surface: "#1f1d2e",
      "surface-raised": "#26233a", "surface-hover": "#2f2b44", "surface-active": "#403d52",
      border: "#2a273f", "border-strong": "#403d52", "border-emphasis": "#524f67", "border-hover": "#6e6a86",
      text: "#e0def4", "text-strong": "#f4f2ff", "text-muted": "#908caa", "text-dim": "#817d9a", "text-faint": "#6e6a86",
      accent: "#c4a7e7", danger: "#eb6f92", success: "#9ccfd8", warn: "#f6c177",
    },
    extra: {
      "text-heading": "#ebe9fb", "text-soft": "#d8d5ee", "text-label": "#a6a2c0",
      "text-track": "#cdcae6", "text-link": "#c5c1de", "border-warm": "#c4a7e7",
      "danger-bright": "#f38fae", "success-bright": "#b4dfe6", "warn-bright": "#f9d29a",
    },
  },
  {
    id: "solarized-light",
    name: "Solarized Light",
    scheme: "light",
    core: {
      bg: "#fdf6e3", "bg-deep": "#f5eeda", "surface-dim": "#f5eeda", surface: "#eee8d5",
      "surface-raised": "#fbf7ea", "surface-hover": "#e4ddc8", "surface-active": "#d5cdb6",
      border: "#d9d1b8", "border-strong": "#c9c0a5", "border-emphasis": "#b3aa8f", "border-hover": "#9a9178",
      text: "#586e75", "text-strong": "#073642", "text-muted": "#657b83", "text-dim": "#70858c", "text-faint": "#839496",
      accent: "#268bd2", danger: "#dc322f", success: "#859900", warn: "#b58900",
    },
    extra: {
      "text-heading": "#073642", "text-soft": "#4b6068", "text-label": "#586e75",
      "text-track": "#4b6068", "text-link": "#3f5a62", "border-warm": "#268bd2",
      "surface-danger": "#f6ddd6", "surface-danger-hover": "#efc9bf", "border-danger": "#d99288",
      "danger-bright": "#b32320", "success-bright": "#6d7d00", "warn-bright": "#947000",
    },
  },
];

let _activeThemeId = THEME_DEFAULT_ID;
let _customTheme = null; // { base: presetId, colors: { coreKey: "#rrggbb" } }
let _themeSaveTimer = null;

function _themePreset(id) {
  return THEME_PRESETS.find(p => p.id === id) || null;
}

function _normalizeHex(value) {
  if (typeof value !== "string") return null;
  let v = value.trim().toLowerCase();
  if (!v) return null;
  if (!v.startsWith("#")) v = "#" + v;
  if (/^#[0-9a-f]{3}$/.test(v)) {
    v = "#" + v.slice(1).split("").map(c => c + c).join("");
  }
  return /^#[0-9a-f]{6}$/.test(v) ? v : null;
}

function _hexToRgb(hex) {
  const v = _normalizeHex(hex) || "#000000";
  return {
    r: parseInt(v.slice(1, 3), 16),
    g: parseInt(v.slice(3, 5), 16),
    b: parseInt(v.slice(5, 7), 16),
  };
}

function _rgbToHex(r, g, b) {
  const to = n => Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2, "0");
  return "#" + to(r) + to(g) + to(b);
}

// Mix two hex colors; weightA is the share of color A (0..1).
function _mix(a, b, weightA) {
  const ca = _hexToRgb(a);
  const cb = _hexToRgb(b);
  return _rgbToHex(
    ca.r * weightA + cb.r * (1 - weightA),
    ca.g * weightA + cb.g * (1 - weightA),
    ca.b * weightA + cb.b * (1 - weightA),
  );
}

function _rgba(hex, alpha) {
  const c = _hexToRgb(hex);
  return `rgba(${c.r}, ${c.g}, ${c.b}, ${alpha})`;
}

function _relativeLuminance(hex) {
  const c = _hexToRgb(hex);
  const channel = value => {
    const s = value / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * channel(c.r) + 0.7152 * channel(c.g) + 0.0722 * channel(c.b);
}

function _contrastText(hex) {
  return _relativeLuminance(hex) > 0.179 ? "#0b0b0f" : "#ffffff";
}

function _buildThemeTokens(core, scheme, extra) {
  const t = { ...core };
  const light = scheme === "light";

  // Text hierarchy defaults; presets may override any of these in `extra`.
  t["text-heading"] = t["text-strong"];
  t["text-soft"] = t.text;
  t["text-dim-2"] = t["text-dim"];
  t["text-faint-2"] = t["text-faint"];
  t["text-label"] = t["text-muted"];
  t["text-track"] = t.text;
  t["text-link"] = t.text;

  // Tints and status shades.
  t["accent-hover"] = light ? _mix(t.accent, "#000000", 0.85) : _mix(t.accent, "#ffffff", 0.82);
  t["accent-soft"] = _rgba(t.accent, 0.16);
  t["surface-danger"] = _mix(t.danger, t.surface, 0.15);
  t["surface-danger-hover"] = _mix(t.danger, t.surface, 0.26);
  t["border-danger"] = _mix(t.danger, t.border, 0.55);
  t["border-warm"] = _mix(t.accent, t["text-muted"], 0.55);
  t["danger-bright"] = light ? _mix(t.danger, "#000000", 0.82) : _mix(t.danger, "#ffffff", 0.78);
  t["success-bright"] = light ? _mix(t.success, "#000000", 0.82) : _mix(t.success, "#ffffff", 0.78);
  t["warn-bright"] = light ? _mix(t.warn, "#000000", 0.82) : _mix(t.warn, "#ffffff", 0.78);
  t["white"] = "#ffffff";
  t["overlay-rgb"] = light ? "0, 0, 0" : "255, 255, 255";

  if (extra) Object.assign(t, extra);

  // Contrast text for colored buttons/badges follows the final accent colors.
  t["on-accent"] = extra && extra["on-accent"] ? extra["on-accent"] : _contrastText(t.accent);
  t["on-danger"] = extra && extra["on-danger"] ? extra["on-danger"] : _contrastText(t.danger);
  t["on-success"] = extra && extra["on-success"] ? extra["on-success"] : _contrastText(t.success);
  t["on-warn"] = extra && extra["on-warn"] ? extra["on-warn"] : _contrastText(t.warn);
  return t;
}

function _defaultCustom(baseId) {
  const base = _themePreset(baseId) || _themePreset(THEME_DEFAULT_ID);
  return { base: base.id, colors: { ...base.core } };
}

function _parseCustomTheme(raw) {
  if (raw == null || raw === "") return null;
  let obj = raw;
  if (typeof raw === "string") {
    try { obj = JSON.parse(raw); } catch { return null; }
  }
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) return null;
  // Accept either {base, colors} or a bare color map.
  const baseId = _themePreset(obj.base) ? obj.base : THEME_DEFAULT_ID;
  const base = _themePreset(baseId);
  const source = (obj.colors && typeof obj.colors === "object") ? obj.colors : obj;
  const colors = {};
  for (const key of THEME_CORE_KEYS) {
    colors[key] = _normalizeHex(source[key]) || base.core[key];
  }
  return { base: base.id, colors };
}

function resolveTheme(themeId, custom) {
  if (themeId === THEME_CUSTOM_ID) {
    const base = _themePreset(custom && custom.base) || _themePreset(THEME_DEFAULT_ID);
    const colors = {};
    for (const key of THEME_CORE_KEYS) {
      colors[key] = _normalizeHex(custom && custom.colors && custom.colors[key]) || base.core[key];
    }
    return {
      id: THEME_CUSTOM_ID,
      name: "Custom",
      scheme: base.scheme,
      base: base.id,
      core: colors,
      tokens: _buildThemeTokens(colors, base.scheme, base.extra),
    };
  }
  const preset = _themePreset(themeId) || _themePreset(THEME_DEFAULT_ID);
  return {
    id: preset.id,
    name: preset.name,
    scheme: preset.scheme,
    base: preset.id,
    core: { ...preset.core },
    tokens: _buildThemeTokens(preset.core, preset.scheme, preset.extra),
  };
}

function applyTheme(theme) {
  const root = document.documentElement;
  for (const [key, value] of Object.entries(theme.tokens)) {
    root.style.setProperty(`--${key}`, value);
  }
  root.dataset.theme = theme.id;
  root.dataset.themeScheme = theme.scheme;
  root.style.colorScheme = theme.scheme;
}

function _cacheTheme() {
  try {
    localStorage.setItem(THEME_CACHE_KEY, JSON.stringify({
      theme: _activeThemeId,
      custom: _customTheme,
    }));
  } catch { /* storage unavailable — theme still applies for this session */ }
}

function _applyCurrentTheme() {
  const theme = resolveTheme(_activeThemeId, _customTheme);
  applyTheme(theme);
  _cacheTheme();
  return theme;
}

// Runs from <head> before the stylesheet paints, so a saved theme never
// flashes the default palette first.
function applyCachedTheme() {
  let cached = null;
  try { cached = JSON.parse(localStorage.getItem(THEME_CACHE_KEY) || "null"); } catch { cached = null; }
  const id = cached && typeof cached.theme === "string" ? cached.theme : THEME_DEFAULT_ID;
  const custom = _parseCustomTheme(cached && cached.custom);
  _activeThemeId = (id === THEME_CUSTOM_ID || _themePreset(id)) ? id : THEME_DEFAULT_ID;
  _customTheme = custom || (id === THEME_CUSTOM_ID ? _defaultCustom(THEME_DEFAULT_ID) : null);
  applyTheme(resolveTheme(_activeThemeId, _customTheme));
}

function _themeStatus(message, cls) {
  const el = document.getElementById("theme-status");
  if (!el) return;
  el.textContent = message || "";
  el.className = "settings-status theme-status" + (cls ? " " + cls : "");
  if (message) {
    clearTimeout(_themeStatus._t);
    _themeStatus._t = setTimeout(() => { el.textContent = ""; el.className = "settings-status theme-status"; }, 2200);
  }
}

async function _saveThemeSettings(message) {
  clearTimeout(_themeSaveTimer);
  _themeSaveTimer = null;
  try {
    await apiRaw("/api/settings", {
      method: "POST",
      json: {
        theme: _activeThemeId,
        custom_theme: _customTheme ? JSON.stringify(_customTheme) : "",
      },
    });
    _themeStatus(message || "Saved ✓", "success");
  } catch {
    _themeStatus("Error saving theme", "error");
  }
}

function _scheduleThemeSave() {
  clearTimeout(_themeSaveTimer);
  _themeSaveTimer = setTimeout(() => { _saveThemeSettings(); }, 350);
}

// --- Theme settings UI ---
function _themePreviewStyle(core) {
  return `--pv-bg:${core.bg};--pv-surface:${core["surface-hover"]};--pv-accent:${core.accent};--pv-text:${core.text};`;
}

function _renderThemePresetGrid() {
  const grid = document.getElementById("theme-preset-grid");
  if (!grid) return;
  const buttons = THEME_PRESETS.map(preset => html`
    <button type="button" class="theme-preset" data-theme-id="${preset.id}" aria-pressed="false" title="${preset.name} — ${preset.scheme}">
      <span class="theme-preview" style="${_themePreviewStyle(preset.core)}" aria-hidden="true"><span class="theme-preview-text"></span></span>
      <span class="theme-preset-name">${preset.name}</span>
    </button>
  `);
  buttons.push(html`
    <button type="button" class="theme-preset" data-theme-id="${THEME_CUSTOM_ID}" aria-pressed="false" title="Custom — build your own colors">
      <span class="theme-preview is-custom" aria-hidden="true"><span class="theme-preview-text"></span></span>
      <span class="theme-preset-name">Custom</span>
    </button>
  `);
  grid.innerHTML = html`${buttons}`;
}

function _renderCustomFields() {
  const container = document.getElementById("theme-custom-fields");
  if (!container || !_customTheme) return;
  container.innerHTML = html`${THEME_CORE_GROUPS.map(group => html`
    <div class="theme-custom-group">
      <div class="theme-custom-group-title">${group.title}</div>
      <div class="theme-custom-grid">
        ${group.keys.map(key => {
          const value = _customTheme.colors[key] || _themePreset(_customTheme.base).core[key];
          const label = THEME_CORE_LABELS[key] || key;
          return html`
            <div class="theme-color-field" title="${label}">
              <input type="color" data-theme-key="${key}" value="${value}" aria-label="${label} color picker">
              <span class="theme-color-meta">
                <span class="theme-color-name">${label}</span>
                <input type="text" data-theme-key="${key}" value="${value}" maxlength="7" spellcheck="false" autocomplete="off" aria-label="${label} hex value">
              </span>
            </div>
          `;
        })}
      </div>
    </div>
  `)}`;
}

function _syncThemeUI() {
  const grid = document.getElementById("theme-preset-grid");
  if (!grid) return;
  grid.querySelectorAll(".theme-preset").forEach(btn => {
    const active = btn.dataset.themeId === _activeThemeId;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  });
  const editor = document.getElementById("theme-custom-editor");
  if (editor) editor.classList.toggle("hidden", _activeThemeId !== THEME_CUSTOM_ID);
  if (_activeThemeId === THEME_CUSTOM_ID && _customTheme) {
    const select = document.getElementById("theme-custom-base");
    if (select) {
      if (!select.options.length) {
        select.innerHTML = html`${THEME_PRESETS.map(p => html`<option value="${p.id}">${p.name}</option>`)}`;
      }
      select.value = _customTheme.base;
    }
    const resetLabel = document.getElementById("theme-custom-reset-label");
    const base = _themePreset(_customTheme.base) || _themePreset(THEME_DEFAULT_ID);
    if (resetLabel) resetLabel.textContent = base.name;
    const fields = document.getElementById("theme-custom-fields");
    if (fields && !fields.children.length) _renderCustomFields();
  }
}

function _playThemeSelectionSound() {
  if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("select");
}

function _selectTheme(themeId) {
  if (themeId === THEME_CUSTOM_ID) {
    if (!_customTheme) {
      _customTheme = _defaultCustom(_activeThemeId === THEME_CUSTOM_ID ? THEME_DEFAULT_ID : _activeThemeId);
    }
    _activeThemeId = THEME_CUSTOM_ID;
  } else if (_themePreset(themeId)) {
    _activeThemeId = themeId;
  } else {
    return;
  }
  _applyCurrentTheme();
  const fields = document.getElementById("theme-custom-fields");
  if (themeId === THEME_CUSTOM_ID && fields) _renderCustomFields();
  _syncThemeUI();
  _saveThemeSettings();
}

function _resetCustomToBase() {
  if (!_customTheme) return;
  const base = _themePreset(_customTheme.base) || _themePreset(THEME_DEFAULT_ID);
  _customTheme.colors = { ...base.core };
  _applyCurrentTheme();
  _renderCustomFields();
  _syncThemeUI();
  _saveThemeSettings();
}

function _updateCustomColor(key, value) {
  if (!_customTheme || !THEME_CORE_KEYS.includes(key)) return;
  const hex = _normalizeHex(value);
  if (!hex) return;
  _customTheme.colors[key] = hex;
  _applyCurrentTheme();
}

function initThemeUI() {
  const grid = document.getElementById("theme-preset-grid");
  if (!grid) return;
  _renderThemePresetGrid();
  if (_activeThemeId === THEME_CUSTOM_ID && _customTheme) _renderCustomFields();

  grid.addEventListener("click", e => {
    const btn = e.target.closest(".theme-preset");
    if (!btn) return;
    const changed = btn.getAttribute("aria-pressed") !== "true";
    _selectTheme(btn.dataset.themeId);
    if (changed) _playThemeSelectionSound();
  });

  const baseSelect = document.getElementById("theme-custom-base");
  if (baseSelect) {
    baseSelect.addEventListener("change", () => {
      if (!_customTheme) return;
      const base = _themePreset(baseSelect.value) || _themePreset(THEME_DEFAULT_ID);
      _customTheme.base = base.id;
      _customTheme.colors = { ...base.core };
      _applyCurrentTheme();
      _renderCustomFields();
      _syncThemeUI();
      _saveThemeSettings();
    });
  }

  const resetBtn = document.getElementById("theme-custom-reset");
  if (resetBtn) resetBtn.addEventListener("click", _resetCustomToBase);

  const fields = document.getElementById("theme-custom-fields");
  if (fields) {
    // Live preview while dragging a picker or typing a valid hex value.
    fields.addEventListener("input", e => {
      const input = e.target.closest("[data-theme-key]");
      if (!input || !_customTheme) return;
      const key = input.dataset.themeKey;
      if (input.type === "color") {
        const hex = _normalizeHex(input.value);
        if (!hex) return;
        const textInput = fields.querySelector(`input[type="text"][data-theme-key="${key}"]`);
        if (textInput) textInput.value = hex;
        _updateCustomColor(key, hex);
        _scheduleThemeSave();
      } else {
        const hex = _normalizeHex(input.value);
        if (!hex || input.value.trim().replace(/^#/, "").length !== 6) return;
        const colorInput = fields.querySelector(`input[type="color"][data-theme-key="${key}"]`);
        if (colorInput) colorInput.value = hex;
        _updateCustomColor(key, hex);
        _scheduleThemeSave();
      }
    });

    fields.addEventListener("change", e => {
      const input = e.target.closest("[data-theme-key]");
      if (!input || !_customTheme) return;
      const key = input.dataset.themeKey;
      if (input.type === "text") {
        const hex = _normalizeHex(input.value);
        if (hex) {
          input.value = hex;
          const colorInput = fields.querySelector(`input[type="color"][data-theme-key="${key}"]`);
          if (colorInput) colorInput.value = hex;
          _updateCustomColor(key, hex);
        } else {
          // Revert an invalid hex value to the saved color.
          input.value = _customTheme.colors[key];
        }
      }
      _saveThemeSettings();
    });
  }

  _syncThemeUI();
}

// Load the persisted theme (server settings are authoritative; the cache is
// only for the flash-free first paint).
async function loadThemeSettings(settings) {
  if (!settings) {
    try { settings = await api("/api/settings"); } catch { settings = null; }
  }
  if (settings) {
    const id = typeof settings.theme === "string" ? settings.theme : THEME_DEFAULT_ID;
    const custom = _parseCustomTheme(settings.custom_theme);
    if (custom) _customTheme = custom;
    if (id === THEME_CUSTOM_ID) {
      _activeThemeId = THEME_CUSTOM_ID;
      if (!_customTheme) _customTheme = _defaultCustom(THEME_DEFAULT_ID);
    } else if (_themePreset(id)) {
      _activeThemeId = id;
    } else {
      _activeThemeId = THEME_DEFAULT_ID;
    }
    _applyCurrentTheme();
  }
  const fields = document.getElementById("theme-custom-fields");
  if (fields) fields.innerHTML = "";
  _syncThemeUI();
}
