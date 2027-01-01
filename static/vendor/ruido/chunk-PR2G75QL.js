import { defineTheme } from './chunk-DIKASXDS.js';
import { impact } from './chunk-AB7Q5QQY.js';
import { thud, knock } from './chunk-IW3UUCOJ.js';
import { noise } from './chunk-QZWYYKJX.js';
import { reverb } from './chunk-L7I56JRA.js';
import { tone } from './chunk-X6EYWDFJ.js';

// src/themes/plastic.ts
var placed = ({ offset, from }) => ({ ...offset ? { offset } : {}, ...from ? { from } : {} });
function thump(frequency, { decay = 0.05, peak = 0.05, ...rest } = {}) {
  return knock(frequency, { ...placed(rest), attack: 4e-3, decay, peak });
}
function tok(frequency, { decay = 0.1, peak = 0.12, touch = 1, ...rest } = {}) {
  const at = placed(rest);
  return [
    tone({ ...at, frequency, attack: 1e-3, decay, peak }),
    tone({ ...at, frequency: frequency * 2.64, attack: 1e-3, decay: decay * 0.3, peak: peak * 0.22 }),
    noise({ ...at, type: "bandpass", frequency: frequency * 1.9, q: 1.6, attack: 5e-4, decay: 8e-3, peak: peak * 2.4 * touch })
  ];
}
var FROM = [90, 180, 280, 400, 560, 800, 1100, 1500, 2e3, 2700, 3600, 4800, 6400, 8500, 11500];
var hit = (at, levels, decays) => ({
  at: at / 1e3,
  bands: FROM.map((from, band) => [from, levels[band] ?? -80, (decays[band] ?? 10) / 1e3])
});
var KEY = [
  hit(0, [-29, -23, -25, -23, -18, -15, -10, 0, -5, -9, -11, -16, -21, -25, -29], [34, 24, 32, 18, 11, 6, 10, 6, 8, 6, 5, 4, 3, 5, 4]),
  hit(7.4, [-28, -27, -32, -34, -30, -25, -21, -16, -13, -18, -20, -24, -29, -34, -38], [45, 75, 48, 28, 16, 18, 14, 18, 11, 6, 8, 7, 9, 14, 13])
];
var SPACE = [
  hit(0, [-32, -33, -27, -24, -21, -16, -13, -8, -5, -11, -10, -11, -15, -15, -13], [83, 101, 71, 45, 27, 17, 10, 8, 9, 14, 24, 24, 15, 16, 12]),
  hit(14.4, [-26, -26, -22, -17, -14, -14, -9, -6, 0, -8, -6, -16, -21, -25, -28], [34, 37, 44, 71, 45, 26, 21, 16, 14, 22, 35, 30, 23, 34, 28])
];
var DEEP = [
  hit(0, [-25, -31, -29, -25, -25, -25, -25, -25, -29, -33, -29, -33, -36, -35, -39], [88, 65, 49, 48, 33, 30, 48, 81, 53, 58, 48, 75, 68, 56, 56]),
  hit(6, [-31, -26, -23, -24, -20, -16, -10, -6, 0, -4, -6, -10, -14, -19, -23], [78, 101, 57, 37, 31, 19, 23, 14, 19, 12, 16, 13, 18, 22, 21])
];
var TICK = [
  hit(0, [-44, -40, -38, -36, -32, -27, -21, -18, -13, -4, -10, 0, -1, -9, -14], [8, 14, 16, 10, 6, 8, 14, 8, 9, 10, 8, 7, 6, 7, 7])
];
var LEVER = [
  hit(0, [-34, -30, -29, -23, -18, -18, -12, -17, -11, -5, 0, -4, -9, -11, -12], [38, 47, 46, 30, 42, 42, 58, 35, 30, 24, 18, 17, 18, 16, 11])
];
var CLAP = [
  hit(0, [-39, -37, -35, -31, -28, -27, -23, -22, -14, -9, -5, -6, 0, -4, -8], [23, 23, 20, 29, 26, 37, 39, 23, 25, 15, 15, 10, 9, 9, 6]),
  hit(4, [-55, -53, -51, -47, -45, -42, -37, -33, -29, -32, -27, -32, -33, -36, -40], [51, 57, 88, 107, 109, 76, 84, 48, 68, 43, 60, 33, 58, 49, 42])
];
var SOFT = [
  hit(0, [-16, -12, -10, -15, -15, -10, -4, 0, -5, -9, -14, -13, -17, -23, -27], [17, 24, 19, 11, 7, 8, 14, 9, 9, 6, 10, 8, 7, 11, 13]),
  hit(6.4, [-26, -21, -26, -30, -29, -25, -28, -28, -32, -36, -40, -44, -43, -46, -47], [77, 100, 106, 61, 48, 80, 57, 89, 57, 37, 23, 24, 17, 12, 12])
];
var PAD = [
  hit(0, [-25, -29, -26, -21, -17, -19, -15, -12, -7, -3, 0, 0, -4, -8, -14], [121, 111, 113, 98, 73, 42, 54, 31, 29, 23, 17, 23, 20, 20, 22])
];
var THUNK = [
  hit(0, [0, -5, -8, -3, -5, -3, -10, -15, -24, -30, -34, -40, -45, -44, -45], [53, 32, 51, 49, 36, 36, 41, 32, 34, 55, 37, 21, 15, 15, 15])
];
var plastic = defineTheme({
  name: "plastic",
  space: reverb({ decay: 0.22, predelay: 4e-3, damping: 0.7, tone: 3600, mix: 0.05 }),
  cues: {
    tap: {
      gain: 1,
      room: 0,
      vary: { pitch: 0.03, level: 0.12 },
      layers: [
        impact({ hits: KEY, pitch: -3, peak: 0.3 }),
        thump(120, { peak: 0.03, from: "normal" }),
        thud(170, { decay: 0.05, peak: 0.18, from: "strong" })
      ],
      release: {
        gain: 1,
        room: 0,
        vary: { pitch: 0.03, level: 0.12 },
        layers: [impact({ hits: SOFT, pitch: -3, peak: 0.2 }), thump(150, { decay: 0.04, peak: 0.03, from: "strong" })]
      }
    },
    type: {
      gain: 1,
      room: 0,
      minInterval: 0.035,
      vary: { pitch: 0.05, level: 0.18 },
      layers: [impact({ hits: KEY, peak: 0.17 }), thump(150, { decay: 0.04, peak: 0.06, from: "strong" })],
      keys: {
        Space: {
          gain: 1,
          room: 0,
          minInterval: 0.035,
          vary: { pitch: 0.04, level: 0.14 },
          layers: [impact({ hits: SPACE, pitch: -14, peak: 0.16 }), thump(110, { decay: 0.05, peak: 0.03, from: "normal" })]
        },
        Backspace: {
          gain: 1,
          room: 0,
          minInterval: 0.035,
          vary: { pitch: 0.04, level: 0.14 },
          layers: [impact({ hits: DEEP, pitch: -16, peak: 0.16 })]
        },
        Enter: {
          gain: 1,
          room: 0,
          vary: { pitch: 0.03, level: 0.1 },
          layers: [impact({ hits: DEEP, pitch: -16, peak: 0.19 }), thump(110, { decay: 0.05, peak: 0.04 })]
        }
      }
    },
    select: {
      gain: 1,
      room: 0,
      vary: { pitch: 0.03, level: 0.1 },
      layers: [impact({ hits: TICK, peak: 0.3 }), thump(190, { decay: 0.035, peak: 0.05, from: "strong" })]
    },
    toggle: {
      gain: 1,
      room: 0,
      vary: { pitch: 0.025, level: 0.1 },
      layers: [
        impact({ hits: LEVER, peak: 0.11 }),
        impact({ hits: CLAP, peak: 0.32, offset: 0.028 }),
        thud(160, { decay: 0.05, peak: 0.3, offset: 0.028, from: "strong" })
      ]
    },
    open: {
      gain: 1,
      room: 0.6,
      vary: { pitch: 0.02, level: 0.08 },
      layers: [
        impact({ hits: SOFT, peak: 0.16 }),
        impact({ hits: PAD, peak: 0.3, offset: 0.055 }),
        thump(200, { decay: 0.04, peak: 0.05, from: "strong" })
      ]
    },
    close: {
      gain: 1,
      room: 0.4,
      vary: { pitch: 0.02, level: 0.08 },
      layers: [
        impact({ hits: PAD, peak: 0.2 }),
        impact({ hits: THUNK, peak: 0.26, offset: 0.045 }),
        thud(150, { decay: 0.06, peak: 0.2, offset: 0.045, from: "strong" })
      ]
    },
    success: {
      gain: 1.43,
      room: 1,
      retrigger: "stack",
      layers: [
        tok(783.99, { decay: 0.09 }),
        tok(1174.66, { decay: 0.14, peak: 0.11, offset: 0.085 }),
        tok(1567.98, { decay: 0.16, peak: 0.07, touch: 0.6, offset: 0.17, from: "strong" }),
        knock(196, { decay: 0.03, peak: 0.1, from: "strong" })
      ]
    },
    warning: {
      gain: 1.38,
      room: 0.6,
      layers: [
        tok(587.33, { decay: 0.1, peak: 0.13 }),
        tok(587.33, { decay: 0.12, peak: 0.11, offset: 0.14, from: "normal" }),
        knock(146.83, { decay: 0.04, peak: 0.12, from: "strong" })
      ]
    },
    error: {
      gain: 0.91,
      room: 0.3,
      layers: [
        tok(293.66, { decay: 0.1, peak: 0.18, touch: 0.5 }),
        tok(233.08, { decay: 0.15, peak: 0.18, touch: 0.5, offset: 0.1 }),
        thud(300, { decay: 0.04, peak: 0.3, from: "normal" }),
        thud(160, { decay: 0.08, peak: 0.4, offset: 0.1, from: "strong" })
      ]
    },
    notify: {
      gain: 1.55,
      room: 1.6,
      retrigger: "stack",
      layers: [
        tok(1174.66, { decay: 0.16, peak: 0.1 }),
        tok(1567.98, { decay: 0.24, peak: 0.08, touch: 0.7, offset: 0.1, from: "normal" }),
        tone({ frequency: 587.33, attack: 2e-3, decay: 0.2, peak: 0.05, from: "strong" })
      ]
    },
    loading: {
      gain: 1.25,
      room: 0.5,
      minInterval: 0,
      layers: [
        noise({ color: "pink", type: "bandpass", frequency: 520, q: 1, attack: 0.3, decay: 0.4, sustain: 0.75, release: 0.4, hold: 1.2, peak: 0.5, tremolo: { rate: 6.5, depth: 0.45 } }),
        tone({ frequency: 220, waveform: "triangle", attack: 0.4, decay: 0.4, sustain: 0.7, release: 0.5, hold: 1.2, peak: 0.02, filter: { frequency: 700, q: 0.5 } }),
        noise({ color: "pink", type: "bandpass", frequency: 1500, q: 1.6, attack: 0.5, decay: 0.3, sustain: 0.7, release: 0.4, hold: 1.2, peak: 0.12, tremolo: { rate: 3.25, depth: 0.5 }, from: "normal" }),
        tone({ frequency: 110, attack: 0.5, decay: 0.5, sustain: 0.7, release: 0.6, hold: 1.2, peak: 0.035, from: "strong" })
      ]
    }
  }
});

export { plastic };
