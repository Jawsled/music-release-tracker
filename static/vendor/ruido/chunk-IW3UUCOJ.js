import { noise } from './chunk-QZWYYKJX.js';
import { tone } from './chunk-X6EYWDFJ.js';

// src/layers/kit.ts
var KNOCK_DROP = 1.6;
var KNOCK_DROP_TIME = 0.018;
function knock(frequency, options = {}) {
  return tone({
    attack: 1e-3,
    decay: 0.03,
    peak: 0.2,
    ...options,
    frequency: frequency * KNOCK_DROP,
    glideTo: frequency,
    glideTime: KNOCK_DROP_TIME
  });
}
function tick(frequency, options = {}) {
  return noise({ type: "bandpass", q: 1.2, attack: 8e-4, decay: 5e-3, peak: 0.25, ...options, frequency });
}
function click(frequency, options = {}) {
  const peak = options.peak ?? 0.3;
  return [
    noise({ type: "bandpass", q: 8, attack: 8e-4, decay: 6e-3, ...options, peak, frequency }),
    noise({ type: "bandpass", q: 2, attack: 8e-4, decay: 6e-3, ...options, peak: peak * 0.5, frequency: frequency * 0.66 })
  ];
}
function air(from, to, options = {}) {
  const decay = options.decay ?? 0.2;
  return noise({
    type: "bandpass",
    q: 1.4,
    attack: 0.012,
    peak: 0.2,
    color: "pink",
    ...options,
    decay,
    frequency: from,
    glideTo: to,
    glideTime: options.attack !== void 0 ? options.attack + decay : 0.012 + decay
  });
}
function thud(frequency, options = {}) {
  return noise({ type: "lowpass", q: 0.7, attack: 1e-3, decay: 0.05, peak: 0.3, color: "brown", ...options, frequency });
}

export { air, click, knock, thud, tick };
