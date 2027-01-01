import { seeded } from './chunk-FQ7SDB3Y.js';
import { clamp } from './chunk-EV4Y4ZG2.js';

// src/layers/impact.ts
var STOP_FADE = 6e-3;
var RING_OUT = 1.1;
var LONGEST = 0.5;
var SILENT = -80;
var DB_PER_DECAY = Math.log(1e3);
function lengthOf(hits) {
  let longest = 0;
  for (const hit of hits) {
    for (const [, level, decay] of hit.bands) {
      if (level > SILENT) longest = Math.max(longest, (hit.at ?? 0) + decay * RING_OUT);
    }
  }
  return Math.min(LONGEST, longest);
}
function layout(hit, tune, ceiling, density, random) {
  const partials = [];
  hit.bands.forEach(([start], band) => {
    const from = start * tune;
    const to = (hit.bands[band + 1]?.[0] ?? ceiling) * tune;
    if (to <= from) return;
    const count = Math.max(2, Math.round(density * Math.log2(to / from)));
    for (let i = 0; i < count; i++) {
      const position = (i + 0.15 + random() * 0.7) / count;
      partials.push({ band, frequency: from * (to / from) ** position, share: 1 / Math.sqrt(count) });
    }
  });
  return partials;
}
function renderImpact(options, sampleRate) {
  const length = Math.max(1, Math.ceil(lengthOf(options.hits) * sampleRate));
  const layouts = options.hits.map((hit, index) => layout(hit, options.tune, options.ceiling, options.density, seeded(options.seed * 97 + index)));
  const takes = [];
  let loudest = 0;
  for (let take = 0; take < options.takes; take++) {
    const out = new Float32Array(length);
    options.hits.forEach((hit, index) => {
      const random = seeded(options.seed * 7919 + index * 131 + take * 17 + 1);
      const start = Math.round((hit.at ?? 0) * sampleRate);
      const fade = Math.max(1, Math.round(options.contact * sampleRate));
      for (const partial of layouts[index]) {
        const [, level, decay] = hit.bands[partial.band];
        const nudge = (random() * 2 - 1) * options.spread;
        const phase = (random() * 2 - 1) * Math.PI * (1 - options.coherence);
        const turn = 2 * Math.PI * partial.frequency / sampleRate;
        if (level <= SILENT || turn >= Math.PI) continue;
        const amplitude = 10 ** ((level + nudge) / 20) * partial.share;
        const damp = Math.exp(-DB_PER_DECAY / (decay * sampleRate));
        const cos = Math.cos(turn) * damp;
        const sin = Math.sin(turn) * damp;
        let re = amplitude * Math.cos(phase);
        let im = amplitude * Math.sin(phase);
        const samples = Math.min(length - start, Math.ceil(decay * sampleRate * RING_OUT));
        for (let n = 0; n < samples; n++) {
          out[start + n] += n < fade ? re * (n + 0.5) / fade : re;
          const next = re * cos - im * sin;
          im = re * sin + im * cos;
          re = next;
        }
      }
    });
    for (let i = 0; i < length; i++) loudest = Math.max(loudest, Math.abs(out[i]));
    takes.push(out);
  }
  if (loudest > 0) for (const take of takes) for (let i = 0; i < length; i++) take[i] /= loudest;
  return takes;
}
var cache = /* @__PURE__ */ new WeakMap();
function buffersFor(context, options) {
  let made = cache.get(context);
  if (!made) cache.set(context, made = /* @__PURE__ */ new WeakMap());
  const cached = made.get(options);
  if (cached) return cached;
  const buffers = renderImpact(options, context.sampleRate).map((take) => {
    const buffer = context.createBuffer(1, take.length, context.sampleRate);
    buffer.getChannelData(0).set(take);
    return buffer;
  });
  made.set(options, buffers);
  return buffers;
}
function impact(options) {
  const resolved = {
    hits: options.hits,
    tune: 2 ** ((options.pitch ?? 0) / 12),
    ceiling: options.ceiling ?? 16e3,
    density: options.density ?? 9,
    takes: Math.max(1, Math.round(options.takes ?? 4)),
    spread: options.spread ?? 3,
    coherence: clamp(options.coherence ?? 0.35, 0, 1),
    contact: Math.max(0, options.contact ?? 25e-5),
    seed: options.seed ?? 1
  };
  const peak = Math.max(0, options.peak ?? 0.2);
  return {
    kind: "impact",
    offset: Math.max(0, options.offset ?? 0),
    length: lengthOf(options.hits),
    ...options.from ? { from: options.from } : {},
    ...options.effects?.length ? { effects: options.effects } : {},
    render(rc) {
      const { context, time } = rc;
      const buffers = buffersFor(context, resolved);
      const buffer = buffers[Math.min(buffers.length - 1, Math.floor(rc.random() * buffers.length))];
      const source = context.createBufferSource();
      source.buffer = buffer;
      source.playbackRate.value = rc.pitch;
      const amp = context.createGain();
      amp.gain.value = peak * rc.force;
      source.connect(amp);
      if (options.pan) {
        const panner = context.createStereoPanner();
        panner.pan.value = clamp(options.pan, -1, 1);
        amp.connect(panner).connect(rc.destination);
      } else {
        amp.connect(rc.destination);
      }
      source.start(time);
      const end = time + buffer.duration / rc.pitch;
      return {
        end,
        release: () => end,
        stop(at) {
          amp.gain.setTargetAtTime(0, at, STOP_FADE);
          try {
            source.stop(at + STOP_FADE * 8);
          } catch {
          }
        }
      };
    }
  };
}

export { impact, renderImpact };
