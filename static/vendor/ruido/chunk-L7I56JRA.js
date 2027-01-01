import { defineEffect } from './chunk-47Q2M7PZ.js';
import { seeded } from './chunk-FQ7SDB3Y.js';

// src/effects/reverb.ts
var EARLY_TAPS = 10;
var EARLY_WINDOW = 0.045;
function fillImpulse(left, right, rate, { decay = 1.2, predelay = 0.01, damping = 0.5, width = 1, seed = 7 }) {
  const fall = Math.log(1e3) / Math.max(0.05, decay);
  const darken = 1 + damping * 12;
  const start = Math.floor(predelay * rate);
  const channels = [left, right];
  channels.forEach((data, channel) => {
    const random = seeded(seed + channel * 7919);
    let low = 0;
    let energy = 0;
    for (let i = start; i < data.length; i++) {
      const t = (i - start) / rate;
      const coefficient = Math.exp(-darken * t / Math.max(0.05, decay));
      low += coefficient * (random() * 2 - 1 - low);
      data[i] = low * Math.exp(-fall * t);
    }
    for (let tap = 0; tap < EARLY_TAPS; tap++) {
      const at = start + Math.floor(random() * EARLY_WINDOW * rate);
      if (at < data.length) data[at] = (data[at] ?? 0) + (random() * 2 - 1) * 0.6 * (1 - tap / EARLY_TAPS);
    }
    for (let i = 0; i < data.length; i++) energy += (data[i] ?? 0) ** 2;
    const scale = energy > 0 ? 1 / Math.sqrt(energy) : 0;
    for (let i = 0; i < data.length; i++) data[i] = (data[i] ?? 0) * scale;
  });
  const blend = Math.min(1, Math.max(0, width));
  for (let i = 0; i < right.length; i++) {
    const l = left[i] ?? 0;
    const r = right[i] ?? 0;
    const mid = (l + r) / 2;
    left[i] = mid + (l - mid) * blend;
    right[i] = mid + (r - mid) * blend;
  }
}
function reverb(options = {}) {
  const decay = options.decay ?? 1.2;
  const predelay = options.predelay ?? 0.01;
  return defineEffect({
    kind: "reverb",
    mode: "send",
    mix: options.mix ?? 0.25,
    tail: decay + predelay,
    build(context) {
      const rate = context.sampleRate;
      const length = Math.max(1, Math.ceil((decay + predelay) * rate));
      const impulse = context.createBuffer(2, length, rate);
      fillImpulse(impulse.getChannelData(0), impulse.getChannelData(1), rate, options);
      const tone = context.createBiquadFilter();
      tone.type = "lowpass";
      tone.frequency.value = options.tone ?? 6e3;
      tone.Q.value = 0.5;
      const convolver = context.createConvolver();
      convolver.normalize = false;
      convolver.buffer = impulse;
      tone.connect(convolver);
      return { input: tone, output: convolver };
    }
  });
}
function room(options = {}) {
  return reverb({ decay: 0.32, predelay: 8e-3, damping: 0.6, tone: 3800, mix: 0.08, ...options });
}
function hall(options = {}) {
  return reverb({ decay: 2.4, predelay: 0.025, damping: 0.45, tone: 5e3, mix: 0.22, ...options });
}

export { fillImpulse, hall, reverb, room };
