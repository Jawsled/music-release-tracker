import { defineLayer, buildChain } from './chunk-EV4Y4ZG2.js';

// src/layers/noise.ts
function noise(options = {}) {
  const filter = options.frequency === void 0 ? void 0 : {
    type: options.type ?? "bandpass",
    frequency: options.frequency,
    ...options.q !== void 0 ? { q: options.q } : {},
    ...options.glideTo !== void 0 ? { glideTo: options.glideTo } : {},
    ...options.glideTime !== void 0 ? { glideTime: options.glideTime } : {},
    ...options.track !== void 0 ? { track: options.track } : {}
  };
  return defineLayer("noise", options, { decay: 0.02 }, (rc, baseEnv) => {
    const chain = buildChain(rc, { ...options, ...filter ? { filter } : {} }, baseEnv);
    const buffer = rc.noise(options.color ?? "white");
    const source = rc.context.createBufferSource();
    source.buffer = buffer;
    source.loop = true;
    source.connect(chain.input);
    source.start(rc.time, rc.random() * buffer.duration);
    return chain.voice([source]);
  });
}

export { noise };
