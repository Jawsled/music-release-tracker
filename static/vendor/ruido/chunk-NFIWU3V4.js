import { defineTheme } from './chunk-DIKASXDS.js';
import { struck } from './chunk-PUM6UFEA.js';
import { thud, air, knock, tick } from './chunk-IW3UUCOJ.js';
import { noise } from './chunk-QZWYYKJX.js';
import { reverb } from './chunk-L7I56JRA.js';
import { tone } from './chunk-X6EYWDFJ.js';

// src/themes/wood.ts
var wood = defineTheme({
  name: "wood",
  space: reverb({ decay: 0.55, predelay: 0.012, damping: 0.75, tone: 2800, mix: 0.1 }),
  cues: {
    tap: {
      gain: 1.04,
      vary: { pitch: 0.015, level: 0.12 },
      layers: [
        struck({ frequency: 523.25, material: "wood", decay: 0.09, peak: 0.12, hardness: 1600, contact: 0.07 }),
        knock(240, { decay: 0.03, peak: 0.16, from: "normal" }),
        struck({ frequency: 261.63, material: "wood", decay: 0.14, peak: 0.1, hardness: 0, from: "strong" })
      ]
    },
    type: {
      gain: 0.85,
      minInterval: 0.035,
      vary: { pitch: 0.08, level: 0.22 },
      layers: [
        noise({ type: "bandpass", frequency: 2400, q: 1.2, attack: 8e-4, decay: 6e-3, peak: 0.16, from: "normal" }),
        noise({ color: "pink", type: "bandpass", frequency: 700, q: 3, attack: 12e-4, decay: 0.022, peak: 0.6 }),
        knock(190, { decay: 0.025, peak: 0.18 }),
        thud(160, { decay: 0.04, peak: 0.5, from: "strong" })
      ]
    },
    select: {
      gain: 1.88,
      vary: { pitch: 0.01, level: 0.08 },
      layers: [
        struck({ frequency: 783.99, material: "wood", decay: 0.05, peak: 0.1, hardness: 1400, contact: 0.06 }),
        tick(1900, { q: 3, decay: 6e-3, peak: 0.12, from: "normal" }),
        knock(196, { decay: 0.03, peak: 0.14, from: "strong" })
      ]
    },
    toggle: {
      gain: 0.81,
      layers: [
        knock(280, { decay: 0.04, peak: 0.28 }),
        tick(1400, { q: 2, decay: 0.014, peak: 0.22 }),
        knock(420, { decay: 0.03, peak: 0.16, offset: 0.035, from: "normal" }),
        thud(140, { decay: 0.05, peak: 0.3, from: "strong" })
      ]
    },
    open: {
      gain: 1.01,
      room: 1.4,
      layers: [
        air(400, 1600, { attack: 0.04, decay: 0.2, peak: 0.13, color: "brown" }),
        struck({ frequency: 587.33, material: "marimba", decay: 0.35, peak: 0.08, offset: 0.06, hardness: 1200, contact: 0.05 }),
        struck({ frequency: 880, material: "marimba", decay: 0.35, peak: 0.05, offset: 0.12, hardness: 0, from: "strong" })
      ]
    },
    close: {
      gain: 1.05,
      layers: [
        air(1500, 350, { attack: 0.01, decay: 0.18, peak: 0.12, color: "brown" }),
        struck({ frequency: 392, material: "marimba", decay: 0.2, peak: 0.09, offset: 0.03, hardness: 900, contact: 0.05 }),
        thud(180, { decay: 0.07, peak: 0.3, offset: 0.03, from: "strong" })
      ]
    },
    success: {
      gain: 1.02,
      room: 1.8,
      retrigger: "stack",
      layers: [
        struck({ frequency: 523.25, material: "marimba", decay: 0.8, peak: 0.1, hardness: 1300, contact: 0.06 }),
        struck({ frequency: 659.25, material: "marimba", decay: 0.8, peak: 0.08, offset: 0.07, hardness: 1300, contact: 0.05 }),
        struck({ frequency: 783.99, material: "marimba", decay: 0.9, peak: 0.08, offset: 0.14, hardness: 1300, contact: 0.05, from: "normal" }),
        struck({ frequency: 1046.5, material: "marimba", decay: 1, peak: 0.06, offset: 0.21, hardness: 0, from: "strong" })
      ]
    },
    warning: {
      gain: 0.94,
      room: 1.4,
      layers: [
        struck({ frequency: 440, material: "marimba", decay: 0.5, peak: 0.1, hardness: 1200, contact: 0.06 }),
        struck({ frequency: 659.25, material: "marimba", decay: 0.5, peak: 0.07, hardness: 0, from: "normal" }),
        struck({ frequency: 220, material: "marimba", decay: 0.6, peak: 0.08, hardness: 0, from: "strong" })
      ]
    },
    error: {
      gain: 0.79,
      layers: [
        struck({ frequency: 233.08, material: "wood", decay: 0.22, peak: 0.16, hardness: 900, contact: 0.08 }),
        struck({ frequency: 196, material: "wood", decay: 0.3, peak: 0.16, offset: 0.1, hardness: 900, contact: 0.08 }),
        thud(260, { decay: 0.06, peak: 0.3, from: "normal" }),
        thud(120, { decay: 0.12, peak: 0.4, offset: 0.1, from: "strong" })
      ]
    },
    notify: {
      gain: 1.45,
      room: 2.2,
      retrigger: "stack",
      layers: [
        struck({ frequency: 1046.5, material: "marimba", decay: 0.9, peak: 0.07, hardness: 1800, contact: 0.05 }),
        struck({ frequency: 1567.98, material: "marimba", decay: 0.9, peak: 0.05, offset: 0.11, hardness: 1800, contact: 0.04, from: "normal" }),
        struck({ frequency: 523.25, material: "marimba", decay: 1.1, peak: 0.05, hardness: 0, from: "strong" })
      ]
    },
    loading: {
      gain: 1.32,
      room: 1.4,
      minInterval: 0,
      layers: [
        tone({ frequency: 196, waveform: "triangle", attack: 0.35, decay: 0.4, sustain: 0.7, release: 0.6, hold: 1.2, peak: 0.05, tremolo: { rate: 2.8, depth: 0.3 }, filter: { frequency: 900, q: 0.5 } }),
        tone({ frequency: 293.66, waveform: "triangle", detune: -5, attack: 0.45, decay: 0.4, sustain: 0.6, release: 0.7, hold: 1.2, peak: 0.035, tremolo: { rate: 2.1, depth: 0.35 }, filter: { frequency: 1100, q: 0.5 } }),
        noise({ color: "brown", type: "lowpass", frequency: 600, attack: 0.5, decay: 0.3, sustain: 0.8, release: 0.6, hold: 1.2, peak: 0.05, from: "normal" }),
        tone({ frequency: 98, attack: 0.6, decay: 0.5, sustain: 0.7, release: 0.8, hold: 1.2, peak: 0.04, from: "strong" })
      ]
    }
  }
});

export { wood };
