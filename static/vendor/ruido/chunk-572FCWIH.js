import { glass } from './chunk-QFB6L2RC.js';
import { isTheme, isCue, arrange, EMPHASIS_GAIN, activeSpace, effectTails } from './chunk-DIKASXDS.js';
import { insert, releaseSend, sharedSend, acquireSend } from './chunk-47Q2M7PZ.js';
import { nudge, seeded } from './chunk-FQ7SDB3Y.js';
import { finite, clamp } from './chunk-EV4Y4ZG2.js';

// src/core/registry.ts
var themes = /* @__PURE__ */ new Map([[glass.name, glass]]);
var current = glass;
function registerTheme(theme) {
  themes.set(theme.name, theme);
}
function setTheme(theme) {
  if (isTheme(theme)) {
    registerTheme(theme);
    current = theme;
    return;
  }
  const found = themes.get(theme);
  if (found) current = found;
}
function getTheme(name) {
  if (name === void 0) return current;
  if (isTheme(name)) {
    if (!themes.has(name.name)) registerTheme(name);
    return name;
  }
  return themes.get(name) ?? current;
}
function listThemes() {
  return [...themes.keys()];
}
function resolveCue(cue, theme) {
  const active2 = getTheme(theme);
  if (isCue(cue)) return { cue, key: cue, theme: active2 };
  if (typeof cue !== "string") return null;
  const found = Object.prototype.hasOwnProperty.call(active2.cues, cue) ? active2.cues[cue] : void 0;
  return found ? { cue: found, key: cue, theme: active2 } : null;
}

// src/core/output.ts
var SUBSONIC_HZ = 35;
var CLIP_KNEE = 0.75;
var CLIP_POINTS = 2049;
var NOISE_SECONDS = 2;
function softClip(level) {
  const over = Math.abs(level) - CLIP_KNEE;
  if (over <= 0) return level;
  const shoulder = 1 - CLIP_KNEE;
  return Math.sign(level) * (CLIP_KNEE + shoulder * Math.tanh(over / shoulder));
}
function createBus(context2, volume2 = 1) {
  const input = context2.createGain();
  const level = context2.createGain();
  level.gain.value = volume2;
  const subsonic = context2.createBiquadFilter();
  subsonic.type = "highpass";
  subsonic.frequency.value = SUBSONIC_HZ;
  subsonic.Q.value = 0.5;
  const compressor = context2.createDynamicsCompressor();
  compressor.threshold.value = -12;
  compressor.knee.value = 8;
  compressor.ratio.value = 4;
  compressor.attack.value = 2e-3;
  compressor.release.value = 0.12;
  const clip = context2.createWaveShaper();
  clip.curve = Float32Array.from({ length: CLIP_POINTS }, (_, i) => softClip(2 * i / (CLIP_POINTS - 1) - 1));
  input.connect(subsonic).connect(compressor).connect(clip).connect(level).connect(context2.destination);
  return { input, level };
}
var noiseCache = /* @__PURE__ */ new WeakMap();
var NOISE_SEEDS = { white: 1, pink: 2, brown: 3 };
function fillNoise(data, color, seed = NOISE_SEEDS[color]) {
  const random = seeded(seed);
  if (color === "white") {
    for (let i = 0; i < data.length; i++) data[i] = random() * 2 - 1;
    return;
  }
  if (color === "pink") {
    let b0 = 0, b1 = 0, b2 = 0, b3 = 0, b4 = 0, b5 = 0, b6 = 0;
    for (let i = 0; i < data.length; i++) {
      const white = random() * 2 - 1;
      b0 = 0.99886 * b0 + white * 0.0555179;
      b1 = 0.99332 * b1 + white * 0.0750759;
      b2 = 0.969 * b2 + white * 0.153852;
      b3 = 0.8665 * b3 + white * 0.3104856;
      b4 = 0.55 * b4 + white * 0.5329522;
      b5 = -0.7616 * b5 - white * 0.016898;
      data[i] = (b0 + b1 + b2 + b3 + b4 + b5 + b6 + white * 0.5362) * 0.11;
      b6 = white * 0.115926;
    }
    return;
  }
  let last = 0;
  for (let i = 0; i < data.length; i++) {
    last = (last + 0.02 * (random() * 2 - 1)) / 1.02;
    data[i] = last * 3.5;
  }
}
function getNoise(context2, color) {
  let cache = noiseCache.get(context2);
  if (!cache) noiseCache.set(context2, cache = /* @__PURE__ */ new Map());
  const cached = cache.get(color);
  if (cached) return cached;
  const length = Math.max(1, Math.floor(NOISE_SECONDS * context2.sampleRate));
  const buffer = context2.createBuffer(1, length, context2.sampleRate);
  fillNoise(buffer.getChannelData(0), color);
  cache.set(color, buffer);
  return buffer;
}

// src/core/render.ts
var EMPHASES = ["subtle", "normal", "strong"];
function toEmphasis(value) {
  return EMPHASES.includes(value) ? value : "normal";
}
function renderCue(context2, bus2, cue, theme, options, held, startTime) {
  const emphasis = toEmphasis(options.emphasis);
  const layers = arrange(cue.layers, emphasis);
  if (layers.length === 0) return null;
  const { vary } = cue;
  const pitch = 2 ** (finite(options.pitch, 0) / 12) * (vary?.pitch ? nudge(vary.pitch) : 1);
  const force = vary?.level ? nudge(vary.level) : 1;
  const stretch = Math.max(0.1, finite(options.stretch, 1)) * (vary?.time ? nudge(vary.time) : 1);
  const master = context2.createGain();
  const level = cue.gain * theme.gain * EMPHASIS_GAIN[emphasis] * clamp(finite(options.volume, 1), 0, 1);
  master.gain.value = level;
  const pan = options.pan ? clamp(options.pan, -1, 1) : 0;
  const space = activeSpace(cue, theme);
  const { tail, linger } = effectTails(cue, layers, space);
  const owned = [master];
  const faders = [master.gain];
  let used = [];
  const tap = (from, effect, amount, panned) => {
    if (amount <= 0) return null;
    const gain = context2.createGain();
    gain.gain.value = amount;
    owned.push(gain);
    let node = from.connect(gain);
    if (pan && !panned) {
      const panner = context2.createStereoPanner();
      panner.pan.value = pan;
      owned.push(panner);
      node = node.connect(panner);
    }
    node.connect(acquireSend(context2, effect, bus2.input).input);
    used.push(effect);
    return gain.gain;
  };
  let output = master;
  const sends = [];
  for (const effect of cue.effects) {
    if (effect.mode === "insert") {
      output = insert(context2, effect, output);
      owned.push(output);
    } else sends.push({ effect, from: output });
  }
  const chainEnd = output;
  if (pan) {
    const panner = context2.createStereoPanner();
    panner.pan.value = pan;
    output.connect(panner);
    output = panner;
    owned.push(panner);
  }
  output.connect(bus2.input);
  for (const { effect, from } of sends) {
    if (from === chainEnd) tap(output, effect, effect.mix, true);
    else tap(from, effect, effect.mix, false);
  }
  if (space) tap(output, space, space.mix * cue.room * theme.room, true);
  const groups = /* @__PURE__ */ new Map();
  const destinationOf = (layer) => {
    const effects = layer.effects;
    if (!effects?.length) return master;
    const existing = groups.get(effects);
    if (existing) return existing;
    const input = context2.createGain();
    owned.push(input);
    let node = input;
    for (const effect of effects) {
      if (effect.mode === "insert") {
        node = insert(context2, effect, node);
        owned.push(node);
        continue;
      }
      const fader = tap(node, effect, effect.mix * level, false);
      if (fader) faders.push(fader);
    }
    node.connect(master);
    groups.set(effects, input);
    return input;
  };
  const base = {
    context: context2,
    pitch,
    force,
    stretch,
    held,
    random: Math.random,
    noise: (color) => getNoise(context2, color)
  };
  const voices = layers.map(
    (layer) => layer.render({ ...base, destination: destinationOf(layer), time: startTime + layer.offset * stretch })
  );
  return {
    get end() {
      return Math.max(...voices.map((voice) => voice.end));
    },
    tail,
    linger,
    release(at) {
      return Math.max(...voices.map((voice) => voice.release(at)));
    },
    stop(at) {
      for (const voice of voices) voice.stop(at);
    },
    fade(at, duration) {
      for (const param of faders) {
        param.cancelScheduledValues(at);
        param.setValueAtTime(param.value, at);
        param.setTargetAtTime(0, at, duration / 4);
      }
      for (const voice of voices) voice.stop(at + duration);
    },
    disconnect() {
      for (const node of owned) node.disconnect();
      for (const effect of used) releaseSend(context2, effect);
      used = [];
    }
  };
}

// src/core/engine.ts
var LEAD = 4e-3;
var MAX_VOICES = 32;
var REPLACE_FADE = 0.05;
var STEAL_FADE = 0.02;
var CLEANUP_PADDING = 0.25;
var RESUME_TIMEOUT = 300;
var SLOW_RESUME_TIMEOUT = 3e3;
var IDLE_MIN = 1500;
var context = null;
var bus = null;
var enabled = true;
var volume = 1;
var armed = false;
var blocked = false;
var hasRun = false;
var tailUntil = 0;
var idleTimer;
var active = /* @__PURE__ */ new Set();
var latest = /* @__PURE__ */ new Map();
var lastPlayed = /* @__PURE__ */ new Map();
function audioConstructor() {
  if (typeof window === "undefined") return null;
  const scope = window;
  return scope.AudioContext ?? scope.webkitAudioContext ?? null;
}
var now = () => typeof performance !== "undefined" ? performance.now() : Date.now();
function arm() {
  if (armed || typeof window === "undefined") return;
  armed = true;
  const wake = () => {
    if (!blocked || !enabled || !context || context.state === "running") return;
    context.resume().then(
      () => {
        if (context?.state === "running") {
          blocked = false;
          hasRun = true;
        }
      },
      () => {
      }
    );
  };
  for (const type of ["pointerdown", "keydown", "touchend"]) {
    window.addEventListener(type, wake, { capture: true, passive: true });
  }
}
function getContext() {
  if (context && context.state !== "closed") return context;
  const Constructor = audioConstructor();
  if (!Constructor) return null;
  try {
    context = new Constructor({ latencyHint: "interactive" });
  } catch {
    return null;
  }
  bus = null;
  active.clear();
  latest.clear();
  blocked = false;
  hasRun = false;
  arm();
  return context;
}
function getBus(audio) {
  if (!bus) bus = createBus(audio, volume);
  return bus;
}
function whenRunning(audio, timeout = hasRun ? SLOW_RESUME_TIMEOUT : RESUME_TIMEOUT) {
  if (audio.state === "running") {
    hasRun = true;
    return Promise.resolve(true);
  }
  return new Promise((resolve) => {
    let settled = false;
    const settle = (running) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (running) {
        hasRun = true;
      } else {
        blocked = true;
      }
      resolve(running);
    };
    const timer = setTimeout(() => settle(false), timeout);
    audio.resume().then(
      () => settle(audio.state === "running"),
      () => settle(false)
    );
  });
}
function clearIdle() {
  if (idleTimer !== void 0) clearTimeout(idleTimer);
  idleTimer = void 0;
}
function scheduleIdle() {
  clearIdle();
  const audio = context;
  if (!audio || active.size > 0) return;
  const wait = Math.max(IDLE_MIN, (tailUntil - audio.currentTime + 0.5) * 1e3);
  idleTimer = setTimeout(() => {
    idleTimer = void 0;
    if (active.size === 0 && audio.state === "running") {
      hasRun = true;
      audio.suspend().catch(() => {
      });
    }
  }, wait);
}
function finish(voice) {
  if (voice.ended) return;
  voice.ended = true;
  if (voice.timer !== void 0) clearTimeout(voice.timer);
  voice.rendered.disconnect();
  active.delete(voice);
  if (latest.get(voice.key) === voice) latest.delete(voice.key);
  if (active.size === 0) scheduleIdle();
}
function finishAt(voice, end) {
  const audio = context;
  if (!audio || !Number.isFinite(end)) return;
  if (voice.timer !== void 0) clearTimeout(voice.timer);
  const { tail, linger } = voice.rendered;
  tailUntil = Math.max(tailUntil, end + tail);
  voice.timer = setTimeout(() => finish(voice), Math.max(0, end + linger - audio.currentTime + CLEANUP_PADDING) * 1e3);
}
function fadeVoice(voice, at, duration) {
  if (voice.ended) return;
  voice.fading = true;
  voice.rendered.fade(at, duration);
  finishAt(voice, at + duration);
}
function startVoice(audio, resolved, options, held) {
  clearIdle();
  const output = getBus(audio);
  const at = audio.currentTime + LEAD + Math.max(0, finite(options.delay, 0));
  if (resolved.cue.retrigger === "replace") {
    const previous = latest.get(resolved.key);
    if (previous) fadeVoice(previous, at, REPLACE_FADE);
  }
  let oldest;
  let sounding = 0;
  for (const voice2 of active) {
    if (voice2.fading) continue;
    oldest ??= voice2;
    sounding++;
  }
  if (oldest && sounding >= MAX_VOICES) fadeVoice(oldest, at, STEAL_FADE);
  const rendered = renderCue(audio, output, resolved.cue, resolved.theme, options, held, at);
  if (!rendered) return null;
  const voice = { key: resolved.key, rendered, ended: false };
  active.add(voice);
  latest.set(resolved.key, voice);
  finishAt(voice, rendered.end);
  return voice;
}
var VoiceHandle = class {
  voice = null;
  releasedEarly = false;
  cancelled = false;
  get playing() {
    if (this.cancelled) return false;
    return this.voice ? !this.voice.ended : true;
  }
  attach(voice) {
    if (!voice) {
      this.cancelled = true;
      return;
    }
    this.voice = voice;
    if (this.releasedEarly) this.release();
  }
  get isCancelled() {
    return this.cancelled;
  }
  release() {
    const voice = this.voice;
    if (!voice) {
      this.releasedEarly = true;
      return;
    }
    if (voice.ended || !context) return;
    finishAt(voice, voice.rendered.release(context.currentTime + LEAD));
  }
  stop() {
    this.cancelled = true;
    const voice = this.voice;
    if (!voice || voice.ended || !context) return;
    fadeVoice(voice, context.currentTime, STEAL_FADE);
  }
};
var silent = Object.freeze({ playing: false, release() {
}, stop() {
} });
function trigger(cue, options, held) {
  if (!enabled) return silent;
  const resolved = resolveCue(cue, options.theme);
  if (!resolved) return silent;
  const audio = getContext();
  if (!audio) return silent;
  if (!held && resolved.cue.minInterval > 0) {
    const gap = resolved.cue.minInterval * 1e3;
    const time = now();
    const due = time + Math.max(0, finite(options.delay, 0)) * 1e3;
    const recent = (lastPlayed.get(resolved.key) ?? []).filter((at) => time - at < gap);
    if (recent.some((at) => Math.abs(due - at) < gap)) return silent;
    lastPlayed.set(resolved.key, [...recent, due]);
  }
  const handle = new VoiceHandle();
  const go = (running = true) => {
    if (handle.isCancelled) return;
    handle.attach(running && enabled ? startVoice(audio, resolved, options, held) : null);
  };
  if (audio.state === "running") {
    hasRun = true;
    go();
  } else void whenRunning(audio).then(go);
  return handle;
}
function play(cue = "tap", options = {}) {
  return trigger(cue, options, false);
}
function start(cue, options = {}) {
  return trigger(cue, options, true);
}
function stopAll() {
  const audio = context;
  if (!audio) return;
  for (const voice of [...active]) fadeVoice(voice, audio.currentTime, STEAL_FADE);
}
function setEnabled(value) {
  enabled = Boolean(value);
  if (!enabled) stopAll();
}
function isEnabled() {
  return enabled;
}
function setVolume(value) {
  if (!Number.isFinite(value)) return;
  volume = clamp(value, 0, 1);
  if (context && bus) bus.level.gain.setTargetAtTime(volume, context.currentTime, 0.02);
}
function getVolume() {
  return volume;
}
async function unlock() {
  const audio = getContext();
  if (!audio) return false;
  const running = await whenRunning(audio, 2e3);
  if (!running) return false;
  blocked = false;
  const output = getBus(audio);
  getNoise(audio, "white");
  getNoise(audio, "pink");
  const { space } = getTheme();
  if (space) sharedSend(audio, space, output.input);
  return true;
}

// src/core/bind.ts
var TRIGGERS = ["click", "press", "change", "key", "hover", "focus"];
var SELECTOR = "[data-ruido]";
var TEXT_TYPES = /* @__PURE__ */ new Set(["", "text", "search", "email", "url", "tel", "number"]);
var CHOICE_TYPES = /* @__PURE__ */ new Set(["radio", "checkbox", "range", "color", "date", "time", "datetime-local", "month", "week", "file"]);
function isPassword(element) {
  return element instanceof HTMLInputElement && element.type === "password";
}
function isTextEntry(element) {
  if (element instanceof HTMLTextAreaElement) return true;
  if (element instanceof HTMLInputElement) return TEXT_TYPES.has(element.type) || element.type === "password";
  return element instanceof HTMLElement && element.isContentEditable;
}
function isChoice(element) {
  if (element instanceof HTMLSelectElement) return true;
  return element instanceof HTMLInputElement && CHOICE_TYPES.has(element.type);
}
function triggerOf(element) {
  const explicit = element.getAttribute("data-ruido-on");
  if (explicit && TRIGGERS.includes(explicit)) return explicit;
  if (isTextEntry(element)) return "key";
  if (isChoice(element)) return "change";
  return element.hasAttribute("data-ruido-release") ? "press" : "click";
}
function isEmptyField(element) {
  if (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement) {
    return element.value.length === 0 || element.selectionStart === 0 && element.selectionEnd === 0;
  }
  return element instanceof HTMLElement && element.textContent === "";
}
function keyKind(event, element) {
  if (event.isComposing || event.key === "Process" || event.key === "Dead") return null;
  const deleting = event.key === "Backspace" || event.key === "Delete";
  if ((event.metaKey || event.ctrlKey) && !deleting) return null;
  if (event.repeat && !deleting) return null;
  if (deleting) return event.key === "Backspace" && isEmptyField(element) ? null : "delete";
  if (event.key === " ") return "space";
  if (event.key === "Enter") return "enter";
  return event.key.length === 1 ? "printable" : null;
}
var KEY_SHAPES = {
  printable: {},
  space: { pitch: -1.5 },
  delete: { pitch: -3 },
  enter: { emphasis: "strong", pitch: -1 }
};
function keyNames(key) {
  if (key === " ") return [key, "Space"];
  if (key === "Delete") return [key, "Backspace"];
  return key.length === 1 ? [key, key.toLowerCase()] : [key];
}
function keySound(cue, key, theme) {
  const keys = resolveCue(cue, theme)?.cue.keys;
  if (!keys) return void 0;
  const name = keyNames(key).find((candidate) => Object.prototype.hasOwnProperty.call(keys, candidate));
  return name === void 0 ? void 0 : keys[name];
}
function inherited(element, attribute) {
  return element.closest(`[${attribute}]`)?.getAttribute(attribute) ?? null;
}
function optionsFor(element) {
  const options = {};
  const emphasis = inherited(element, "data-ruido-emphasis");
  if (emphasis) options.emphasis = emphasis;
  const theme = inherited(element, "data-ruido-theme");
  if (theme) options.theme = theme;
  const volume2 = Number.parseFloat(element.getAttribute("data-ruido-volume") ?? "");
  if (Number.isFinite(volume2)) options.volume = volume2;
  const pitch = Number.parseFloat(element.getAttribute("data-ruido-pitch") ?? "");
  if (Number.isFinite(pitch)) options.pitch = pitch;
  return options;
}
function isDisabled(element) {
  return element.matches(":disabled") || element.closest('[aria-disabled="true"]') !== null;
}
var UNSET = /* @__PURE__ */ new Set(["", "true"]);
function cueOf(value, fallback, theme) {
  if (UNSET.has(value)) return fallback;
  return resolveCue(value, theme) ? value : fallback;
}
var DEFAULT_CUE = {
  click: "tap",
  press: "tap",
  change: "select",
  key: "type",
  hover: "select",
  focus: "select"
};
var PRESS_PITCH = -2;
var RELEASE_PITCH = 3;
function pressId(event) {
  return "key" in event ? event.key : event.pointerId;
}
var pending = /* @__PURE__ */ new WeakMap();
function prepare(event, root, trigger2, extra, held, key) {
  if (pending.has(event)) return;
  const target = event.target;
  if (!(target instanceof Element)) return;
  const element = target.closest(SELECTOR);
  if (!element || !root.contains(element)) return;
  if (triggerOf(element) !== trigger2 || isDisabled(element) || isPassword(element)) return;
  const preset = extra ? extra(element) : {};
  if (preset === null) return;
  const name = element.getAttribute("data-ruido")?.trim() ?? "";
  const base = optionsFor(element);
  const cue = cueOf(name, DEFAULT_CUE[trigger2], base.theme);
  const own = key === void 0 ? void 0 : keySound(cue, key, base.theme);
  if (isCue(own)) {
    pending.set(event, () => play(own, base));
    return;
  }
  const shape = { ...preset, ...own };
  const merged = { ...shape, ...base };
  if (shape.emphasis && base.emphasis !== "subtle") merged.emphasis = shape.emphasis;
  if (shape.pitch !== void 0) merged.pitch = shape.pitch + (base.pitch ?? 0);
  if (shape.volume !== void 0) merged.volume = shape.volume * (base.volume ?? 1);
  const release = held ? element.getAttribute("data-ruido-release")?.trim() : void 0;
  if (!held || release === void 0) {
    pending.set(event, () => play(cue, merged));
    return;
  }
  const pitch = merged.pitch ?? 0;
  const named = !UNSET.has(release) && resolveCue(release, merged.theme) !== null;
  const designed = named ? void 0 : resolveCue(cue, merged.theme)?.cue.release;
  const shifted = !named && !designed;
  const down = shifted ? { ...merged, pitch: pitch + PRESS_PITCH } : merged;
  const up = shifted ? { ...merged, emphasis: "subtle", pitch: pitch + RELEASE_PITCH } : merged;
  pending.set(event, () => {
    held.set(pressId(event), () => play(named ? release : designed ?? cue, up));
    play(cue, down);
  });
}
function listen(root) {
  const target = root;
  const page = root.ownerDocument ?? target;
  const held = /* @__PURE__ */ new Map();
  const flush = (event) => {
    const run = pending.get(event);
    if (!run) return;
    pending.delete(event);
    run();
  };
  const press = (event) => {
    held.delete(pressId(event));
    prepare(event, root, "press", null, held);
  };
  const cancel = (event) => {
    held.delete(pressId(event));
  };
  const release = (event) => {
    const run = held.get(pressId(event));
    cancel(event);
    run?.();
  };
  const endings = [
    ["pointerup", release],
    ["pointercancel", cancel],
    ["keyup", release]
  ];
  const listeners = [
    ["click", (event) => prepare(event, root, "click")],
    ["pointerdown", press],
    [
      "keydown",
      (event) => {
        const keyboard = event;
        const shape = (element) => {
          const kind = keyKind(keyboard, element);
          return kind ? KEY_SHAPES[kind] : null;
        };
        prepare(keyboard, root, "key", shape, void 0, keyboard.key);
        if ((keyboard.key === "Enter" || keyboard.key === " ") && !keyboard.repeat) press(keyboard);
      }
    ],
    ["change", (event) => prepare(event, root, "change")],
    ["focusin", (event) => prepare(event, root, "focus")],
    [
      "pointerover",
      (event) => {
        const pointer = event;
        if (pointer.pointerType && pointer.pointerType !== "mouse") return;
        prepare(pointer, root, "hover", (element) => {
          const from = pointer.relatedTarget;
          return from instanceof Node && element.contains(from) ? null : {};
        });
      }
    ]
  ];
  for (const [type, listener] of listeners) {
    target.addEventListener(type, listener, { capture: true, passive: true });
    target.addEventListener(type, flush, { passive: true });
  }
  for (const [type, listener] of endings) page.addEventListener(type, listener, { capture: true, passive: true });
  return () => {
    for (const [type, listener] of listeners) target.removeEventListener(type, listener, { capture: true });
    setTimeout(() => {
      for (const [type] of listeners) target.removeEventListener(type, flush);
    });
    for (const [type, listener] of endings) page.removeEventListener(type, listener, { capture: true });
    held.clear();
  };
}
var bound = /* @__PURE__ */ new WeakMap();
function bind(root) {
  const scope = root ?? (typeof document !== "undefined" ? document : void 0);
  if (!scope) return () => {
  };
  const existing = bound.get(scope);
  if (existing) existing.count++;
  else bound.set(scope, { count: 1, teardown: listen(scope) });
  let done = false;
  return () => {
    if (done) return;
    done = true;
    const entry = bound.get(scope);
    if (!entry) return;
    entry.count--;
    if (entry.count === 0) {
      entry.teardown();
      bound.delete(scope);
    }
  };
}
function attrs(param = "tap") {
  const value = typeof param === "string" ? { cue: param } : param;
  const result = { "data-ruido": value.cue ?? "" };
  if (value.on) result["data-ruido-on"] = value.on;
  if (value.release) result["data-ruido-release"] = value.release === true ? "" : value.release;
  if (value.emphasis) result["data-ruido-emphasis"] = value.emphasis;
  if (value.theme) result["data-ruido-theme"] = value.theme;
  if (value.volume !== void 0) result["data-ruido-volume"] = String(value.volume);
  if (value.pitch !== void 0) result["data-ruido-pitch"] = String(value.pitch);
  return result;
}
var ATTRIBUTES = ["data-ruido", "data-ruido-on", "data-ruido-release", "data-ruido-emphasis", "data-ruido-theme", "data-ruido-volume", "data-ruido-pitch"];
function attach(element, param = "tap") {
  const apply = (next) => {
    for (const name of ATTRIBUTES) element.removeAttribute(name);
    for (const [name, value] of Object.entries(attrs(next))) element.setAttribute(name, value);
  };
  apply(param);
  const unbind = bind();
  return {
    update: apply,
    destroy() {
      unbind();
      for (const name of ATTRIBUTES) element.removeAttribute(name);
    }
  };
}

export { attach, attrs, bind, createBus, getTheme, getVolume, isEnabled, listThemes, play, registerTheme, renderCue, resolveCue, setEnabled, setTheme, setVolume, start, stopAll, toEmphasis, unlock };
