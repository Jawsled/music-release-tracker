import { defineTheme } from './chunk-DIKASXDS.js';
import { struck } from './chunk-PUM6UFEA.js';
import { thud, air, tick, knock } from './chunk-IW3UUCOJ.js';
import { noise } from './chunk-QZWYYKJX.js';
import { tone } from './chunk-X6EYWDFJ.js';

// src/themes/glass.ts
var glass = defineTheme({
  name: "glass",
  cues: {
    tap: {
      gain: 0.94,
      vary: { pitch: 0.012, level: 0.12 },
      layers: [
        tick(4500, { peak: 0.12, from: "normal" }),
        struck({ frequency: 1174.66, material: "glass", decay: 0.18, peak: 0.07, shimmer: 9, hardness: 0 }),
        knock(300, { decay: 0.026, peak: 0.16, from: "normal" }),
        struck({ frequency: 587.33, material: "glass", decay: 0.26, peak: 0.06, hardness: 0, from: "strong" }),
        knock(150, { decay: 0.05, peak: 0.14, from: "strong" })
      ]
    },
    type: {
      gain: 2.7,
      minInterval: 0.035,
      vary: { pitch: 0.07, level: 0.2 },
      layers: [
        noise({ type: "bandpass", frequency: 3900, q: 1.4, attack: 15e-4, decay: 5e-3, peak: 0.09 }),
        noise({ type: "bandpass", frequency: 1550, q: 3.5, attack: 8e-4, decay: 0.014, peak: 0.42, from: "normal" }),
        noise({ type: "bandpass", frequency: 310, q: 2.5, attack: 15e-4, decay: 0.026, peak: 0.6 }),
        noise({ type: "bandpass", frequency: 140, q: 2, attack: 2e-3, decay: 0.04, peak: 0.7, from: "strong" })
      ]
    },
    select: {
      gain: 1.23,
      vary: { pitch: 0.01, level: 0.08 },
      layers: [
        tick(2800, { q: 2.2, decay: 75e-4, peak: 0.22, from: "normal" }),
        knock(415, { decay: 0.02, peak: 0.24 }),
        struck({ frequency: 1661, material: "glass", decay: 0.06, peak: 0.025, hardness: 0, from: "normal" }),
        knock(208, { decay: 0.032, peak: 0.2, from: "strong" })
      ]
    },
    toggle: {
      gain: 0.81,
      layers: [
        tick(1830, { q: 1.6, decay: 0.015, peak: 0.24 }),
        knock(330, { decay: 0.034, peak: 0.3 }),
        tick(3150, { q: 1.6, decay: 0.012, peak: 0.16, offset: 0.012, from: "normal" }),
        knock(165, { decay: 0.04, peak: 0.2, from: "strong" })
      ]
    },
    open: {
      gain: 1.48,
      room: 1.4,
      layers: [
        air(700, 2600, { attack: 0.03, decay: 0.2, peak: 0.16 }),
        struck({ frequency: 1318.5, material: "glass", decay: 0.32, peak: 0.05, offset: 0.05, hardness: 1800, contact: 0.04 }),
        struck({ frequency: 659.25, material: "glass", decay: 0.4, peak: 0.045, offset: 0.05, hardness: 0, from: "strong" })
      ]
    },
    close: {
      gain: 1.74,
      layers: [
        air(2400, 600, { attack: 0.01, decay: 0.18, peak: 0.15 }),
        struck({ frequency: 587.33, material: "glass", decay: 0.16, peak: 0.055, offset: 0.03, hardness: 1200, contact: 0.04 }),
        thud(220, { decay: 0.06, peak: 0.22, offset: 0.03, from: "strong" })
      ]
    },
    success: {
      gain: 0.99,
      room: 2,
      retrigger: "stack",
      layers: [
        struck({ frequency: 1046.5, material: "glass", decay: 0.7, peak: 0.07, shimmer: 6, hardness: 2200, contact: 0.05 }),
        struck({ frequency: 1567.98, material: "glass", decay: 0.8, peak: 0.06, offset: 0.075, hardness: 2200, contact: 0.04 }),
        struck({ frequency: 2093, material: "glass", decay: 0.9, peak: 0.04, offset: 0.15, hardness: 0, from: "strong" }),
        tone({ frequency: 523.25, attack: 0.04, decay: 0.9, peak: 0.03, from: "strong" })
      ]
    },
    warning: {
      gain: 1.67,
      room: 1.5,
      layers: [
        struck({ frequency: 880, material: "glass", decay: 0.45, peak: 0.07, hardness: 2e3, contact: 0.05 }),
        struck({ frequency: 880, material: "glass", decay: 0.5, peak: 0.055, offset: 0.14, hardness: 2e3, contact: 0.04, from: "normal" }),
        struck({ frequency: 659.25, material: "glass", decay: 0.5, peak: 0.04, offset: 0.14, hardness: 0, from: "strong" })
      ]
    },
    error: {
      gain: 1.04,
      layers: [
        struck({ frequency: 392, material: "marimba", decay: 0.24, peak: 0.12, hardness: 1200, contact: 0.06 }),
        struck({ frequency: 311.13, material: "marimba", decay: 0.32, peak: 0.12, offset: 0.09, hardness: 1200, contact: 0.06 }),
        thud(380, { decay: 0.05, peak: 0.18, from: "normal" }),
        struck({ frequency: 155.56, material: "marimba", decay: 0.4, peak: 0.1, offset: 0.09, hardness: 0, from: "strong" })
      ]
    },
    notify: {
      gain: 1.4,
      room: 2.4,
      retrigger: "stack",
      layers: [
        struck({ frequency: 1760, material: "glass", decay: 1.1, peak: 0.055, shimmer: 5, hardness: 3e3, contact: 0.04 }),
        struck({ frequency: 2637, material: "glass", decay: 1.2, peak: 0.04, offset: 0.09, hardness: 0, from: "normal" }),
        struck({ frequency: 880, material: "glass", decay: 1.3, peak: 0.04, hardness: 0, from: "strong" })
      ]
    },
    loading: {
      gain: 1.41,
      room: 1.5,
      minInterval: 0,
      layers: [
        tone({ frequency: 220, attack: 0.3, decay: 0.4, sustain: 0.7, release: 0.5, hold: 1.2, peak: 0.05, tremolo: { rate: 3.2, depth: 0.35 } }),
        tone({ frequency: 330, detune: 4, attack: 0.4, decay: 0.4, sustain: 0.6, release: 0.6, hold: 1.2, peak: 0.03, tremolo: { rate: 2.4, depth: 0.4, delay: 0.1 } }),
        noise({ color: "pink", type: "bandpass", frequency: 1200, q: 0.8, attack: 0.4, decay: 0.3, sustain: 0.8, release: 0.5, hold: 1.2, peak: 0.02, from: "normal" }),
        tone({ frequency: 110, attack: 0.5, decay: 0.5, sustain: 0.7, release: 0.7, hold: 1.2, peak: 0.04, from: "strong" })
      ]
    }
  }
});

export { glass };
