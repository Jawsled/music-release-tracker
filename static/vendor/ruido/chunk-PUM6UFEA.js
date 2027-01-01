import { noise } from './chunk-QZWYYKJX.js';
import { tone } from './chunk-X6EYWDFJ.js';

// src/layers/struck.ts
var materials = {
  glass: [[1, 1], [2.756, 0.3], [5.404, 0.1]],
  marimba: [[1, 1], [3.99, 0.22], [9.85, 0.04]],
  bell: [[0.5, 0.3], [1, 1], [1.19, 0.4], [1.5, 0.22], [2, 0.3], [2.51, 0.14], [3.01, 0.08]],
  metal: [[1, 1], [1.594, 0.45], [2.136, 0.32], [2.296, 0.2], [2.653, 0.14]],
  wood: [[1, 1], [2.57, 0.18], [4.2, 0.05]]
};
var SHORTEST_MODE = 0.03;
var ORNAMENT_LEVEL = 0.5;
var STRIKE_ATTACK = 25e-4;
function struck(options) {
  const {
    frequency,
    material = "glass",
    hardness = 2500,
    contact,
    damping = 0.75,
    ceiling = 6e3,
    shimmer = 0,
    decay = 0.4,
    peak = 0.1,
    attack = STRIKE_ATTACK,
    from,
    offset,
    pan,
    effects
  } = options;
  const modes = typeof material === "string" ? materials[material] : material;
  const shared = {
    ...offset !== void 0 ? { offset } : {},
    ...pan !== void 0 ? { pan } : {},
    ...effects ? { effects } : {}
  };
  const layers = modes.filter(([ratio]) => frequency * ratio <= ceiling).map(([ratio, level]) => {
    const ornament = level < ORNAMENT_LEVEL;
    const layerFrom = ornament ? from ?? "normal" : from;
    return tone({
      ...shared,
      frequency: frequency * ratio,
      attack,
      decay: Math.max(SHORTEST_MODE, decay / Math.max(ratio, 1) ** damping),
      peak: peak * level,
      ...layerFrom ? { from: layerFrom } : {}
    });
  });
  if (shimmer > 0) {
    layers.push(
      tone({
        ...shared,
        frequency,
        detune: shimmer,
        attack,
        decay: decay * 0.9,
        peak: peak * 0.5,
        from: from ?? "normal"
      })
    );
  }
  if (hardness > 0) {
    layers.push(
      noise({
        ...shared,
        type: "lowpass",
        frequency: hardness,
        q: 0.5,
        track: false,
        attack: 8e-4,
        decay: 4e-3,
        peak: contact ?? peak * 1.2,
        ...from ? { from } : {}
      })
    );
  }
  return layers;
}

export { materials, struck };
