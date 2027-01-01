import { resolveCue, toEmphasis, createBus, renderCue } from './chunk-572FCWIH.js';
export { attach, attrs, bind, getTheme, getVolume, isEnabled, listThemes, play, registerTheme, setEnabled, setTheme, setVolume, start, stopAll, unlock } from './chunk-572FCWIH.js';
export { glass } from './chunk-QFB6L2RC.js';
import { cueTail, activeSpace, cueLength } from './chunk-DIKASXDS.js';
export { cueLength, defineCue, defineTheme, isCue, isTheme } from './chunk-DIKASXDS.js';
import './chunk-PUM6UFEA.js';
import './chunk-IW3UUCOJ.js';
import './chunk-QZWYYKJX.js';
import './chunk-L7I56JRA.js';
export { defineEffect } from './chunk-47Q2M7PZ.js';
import './chunk-FQ7SDB3Y.js';
import './chunk-X6EYWDFJ.js';
import { finite } from './chunk-EV4Y4ZG2.js';
export { buildChain, defineLayer } from './chunk-EV4Y4ZG2.js';

// src/core/offline.ts
async function renderToBuffer(cue, options = {}) {
  const resolved = resolveCue(cue, options.theme);
  if (!resolved) throw new Error(`ruido: unknown cue "${String(cue)}"`);
  const Offline = globalThis.OfflineAudioContext;
  if (!Offline) throw new Error("ruido: OfflineAudioContext is not available here");
  const sampleRate = options.sampleRate ?? 48e3;
  const stretch = Math.max(0.1, finite(options.stretch, 1)) * (1 + (resolved.cue.vary?.time ?? 0));
  const emphasis = toEmphasis(options.emphasis);
  const tail = options.tail === false ? 0 : cueTail(resolved.cue, emphasis, activeSpace(resolved.cue, resolved.theme));
  const delay = Math.max(0, finite(options.delay, 0));
  const seconds = delay + cueLength(resolved.cue, emphasis, stretch) + tail + 0.05;
  const context = new Offline(2, Math.max(1, Math.ceil(seconds * sampleRate)), sampleRate);
  const bus = createBus(context);
  renderCue(context, bus, resolved.cue, resolved.theme, options, false, delay);
  return context.startRendering();
}

// src/index.ts
var cues = [
  "tap",
  "type",
  "select",
  "toggle",
  "open",
  "close",
  "success",
  "warning",
  "error",
  "notify",
  "loading"
];

export { cues, renderToBuffer };
