import { defineTheme } from './chunk-DIKASXDS.js';
import { fm } from './chunk-ZLJYXWRX.js';
import { tick } from './chunk-IW3UUCOJ.js';
import { noise } from './chunk-QZWYYKJX.js';
import { echo } from './chunk-SHC2DOGG.js';
import { saturate } from './chunk-JJCQZQNV.js';
import { reverb } from './chunk-L7I56JRA.js';
import { tone } from './chunk-X6EYWDFJ.js';

// src/themes/synth.ts
var shimmer = echo({ time: 0.14, feedback: 0.3, tone: 2600, mix: 0.12 });
var grit = saturate({ drive: 3, tone: 3200 });
var synth = defineTheme({
  name: "synth",
  space: reverb({ decay: 0.9, predelay: 0.02, damping: 0.4, tone: 5e3, mix: 0.12 }),
  cues: {
    tap: {
      gain: 1.72,
      vary: { pitch: 0.01, level: 0.1 },
      layers: [
        fm({ frequency: 880, ratio: 2, index: 2.5, indexTo: 0.1, indexTime: 0.04, attack: 1e-3, decay: 0.09, peak: 0.08 }),
        tick(5e3, { decay: 3e-3, peak: 0.08, from: "normal" }),
        fm({ frequency: 440, ratio: 1, index: 1.5, indexTo: 0, indexTime: 0.05, attack: 1e-3, decay: 0.14, peak: 0.07, from: "strong" })
      ]
    },
    type: {
      gain: 1.77,
      minInterval: 0.035,
      vary: { pitch: 0.05, level: 0.2 },
      layers: [
        fm({ frequency: 900, ratio: 2, index: 2, indexTo: 0, indexTime: 0.01, attack: 15e-4, decay: 0.022, peak: 0.07 }),
        tone({ frequency: 260, glideTo: 170, glideTime: 0.015, attack: 15e-4, decay: 0.022, peak: 0.06 }),
        noise({ type: "bandpass", frequency: 4200, q: 1, attack: 15e-4, decay: 3e-3, peak: 0.04, from: "normal" }),
        tone({ frequency: 180, glideTo: 90, glideTime: 0.02, attack: 1e-3, decay: 0.03, peak: 0.12, from: "strong" })
      ]
    },
    select: {
      gain: 3.24,
      vary: { pitch: 8e-3, level: 0.08 },
      layers: [
        fm({ frequency: 1320, ratio: 1, index: 1.2, indexTo: 0, indexTime: 0.02, attack: 1e-3, decay: 0.045, peak: 0.07 }),
        fm({ frequency: 660, ratio: 2, index: 1, indexTo: 0, indexTime: 0.03, attack: 1e-3, decay: 0.06, peak: 0.05, from: "strong" })
      ]
    },
    toggle: {
      gain: 5.48,
      layers: [
        tone({ frequency: 600, glideTo: 900, glideTime: 0.04, waveform: "square", attack: 1e-3, decay: 0.05, peak: 0.03, filter: { frequency: 2400, q: 2 } }),
        fm({ frequency: 1200, ratio: 2, index: 1, indexTo: 0, indexTime: 0.02, attack: 1e-3, decay: 0.04, peak: 0.04, offset: 0.03, from: "normal" }),
        tone({ frequency: 150, attack: 1e-3, decay: 0.06, peak: 0.1, from: "strong" })
      ]
    },
    open: {
      gain: 2.17,
      effects: [shimmer],
      layers: [
        tone({ frequency: 330, glideTo: 990, glideTime: 0.18, waveform: "sawtooth", attack: 0.02, decay: 0.22, peak: 0.03, filter: { frequency: 600, glideTo: 4e3, glideTime: 0.2, q: 4 } }),
        fm({ frequency: 1318.5, ratio: 2, index: 1.5, indexTo: 0, indexTime: 0.2, attack: 2e-3, decay: 0.3, peak: 0.04, offset: 0.12, from: "normal" }),
        tone({ frequency: 165, glideTo: 330, glideTime: 0.18, attack: 0.02, decay: 0.25, peak: 0.06, from: "strong" })
      ]
    },
    close: {
      gain: 4.19,
      layers: [
        tone({ frequency: 990, glideTo: 330, glideTime: 0.16, waveform: "sawtooth", attack: 5e-3, decay: 0.2, peak: 0.03, filter: { frequency: 4e3, glideTo: 500, glideTime: 0.18, q: 4 } }),
        fm({ frequency: 220, ratio: 1, index: 2, indexTo: 0, indexTime: 0.06, attack: 1e-3, decay: 0.12, peak: 0.07, offset: 0.1, from: "strong" })
      ]
    },
    success: {
      gain: 2.23,
      retrigger: "stack",
      room: 1.4,
      effects: [shimmer],
      layers: [
        fm({ frequency: 1046.5, ratio: 3.5, index: 3, indexTo: 0.2, indexTime: 0.25, attack: 2e-3, decay: 0.6, peak: 0.05 }),
        fm({ frequency: 1567.98, ratio: 3.5, index: 3, indexTo: 0.2, indexTime: 0.25, attack: 2e-3, decay: 0.7, peak: 0.045, offset: 0.08 }),
        fm({ frequency: 2093, ratio: 3.5, index: 2.5, indexTo: 0.1, indexTime: 0.3, attack: 2e-3, decay: 0.8, peak: 0.035, offset: 0.16, from: "normal" }),
        tone({ frequency: 523.25, waveform: "triangle", attack: 0.03, decay: 0.8, peak: 0.04, vibrato: { rate: 5, depth: 8, delay: 0.2 }, from: "strong" })
      ]
    },
    warning: {
      gain: 2.23,
      effects: [shimmer],
      layers: [
        fm({ frequency: 740, ratio: 1.41, index: 2, indexTo: 0.3, indexTime: 0.2, attack: 2e-3, decay: 0.35, peak: 0.06 }),
        fm({ frequency: 740, ratio: 1.41, index: 2, indexTo: 0.3, indexTime: 0.2, attack: 2e-3, decay: 0.4, peak: 0.05, offset: 0.15, from: "normal" }),
        tone({ frequency: 185, waveform: "triangle", attack: 0.01, decay: 0.5, peak: 0.06, from: "strong" })
      ]
    },
    error: {
      gain: 1.3,
      effects: [grit],
      layers: [
        tone({ frequency: 196, glideTo: 174.6, glideTime: 0.1, waveform: "square", attack: 2e-3, decay: 0.16, peak: 0.05, filter: { frequency: 1400, q: 1 } }),
        tone({ frequency: 146.8, glideTo: 130.8, glideTime: 0.15, waveform: "square", attack: 2e-3, decay: 0.24, peak: 0.05, offset: 0.1, filter: { frequency: 1200, q: 1 } }),
        noise({ type: "lowpass", frequency: 500, attack: 1e-3, decay: 0.05, peak: 0.12, from: "normal" }),
        tone({ frequency: 73.4, attack: 5e-3, decay: 0.35, peak: 0.1, offset: 0.1, from: "strong" })
      ]
    },
    notify: {
      gain: 2.37,
      retrigger: "stack",
      room: 1.6,
      effects: [shimmer],
      layers: [
        fm({ frequency: 1760, ratio: 1.4, index: 3, indexTo: 0.1, indexTime: 0.4, attack: 2e-3, decay: 1, peak: 0.045 }),
        fm({ frequency: 2637, ratio: 1.4, index: 2, indexTo: 0.1, indexTime: 0.4, attack: 2e-3, decay: 1, peak: 0.03, offset: 0.1, from: "normal" }),
        fm({ frequency: 880, ratio: 2, index: 1, indexTo: 0, indexTime: 0.5, attack: 2e-3, decay: 1.2, peak: 0.035, from: "strong" })
      ]
    },
    loading: {
      gain: 1.98,
      minInterval: 0,
      layers: [
        tone({ frequency: 220, waveform: "sawtooth", attack: 0.4, decay: 0.4, sustain: 0.7, release: 0.6, hold: 1.2, peak: 0.025, vibrato: { rate: 0.3, depth: 7 }, filter: { frequency: 700, q: 3 } }),
        tone({ frequency: 220, waveform: "sawtooth", detune: 9, attack: 0.4, decay: 0.4, sustain: 0.7, release: 0.6, hold: 1.2, peak: 0.025, vibrato: { rate: 0.23, depth: 7 }, filter: { frequency: 700, q: 3 } }),
        tone({ frequency: 330, waveform: "triangle", attack: 0.6, decay: 0.4, sustain: 0.6, release: 0.7, hold: 1.2, peak: 0.03, tremolo: { rate: 5, depth: 0.5 }, from: "normal" }),
        tone({ frequency: 110, attack: 0.5, decay: 0.5, sustain: 0.7, release: 0.8, hold: 1.2, peak: 0.04, from: "strong" })
      ]
    }
  }
});

export { synth };
