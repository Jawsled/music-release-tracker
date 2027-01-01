import { defineLayer, buildChain, glide, modulate } from './chunk-EV4Y4ZG2.js';

// src/layers/tone.ts
function tone(options) {
  return defineLayer("tone", options, {}, (rc, baseEnv) => {
    const chain = buildChain(rc, options, baseEnv);
    const { context, time } = rc;
    const oscillator = context.createOscillator();
    oscillator.type = options.waveform ?? "sine";
    const glideTime = options.glideTime === void 0 ? chain.env.attack + chain.env.decay : options.glideTime * rc.stretch;
    glide(
      context,
      oscillator.frequency,
      options.frequency * rc.pitch,
      options.glideTo === void 0 ? void 0 : options.glideTo * rc.pitch,
      glideTime,
      time
    );
    if (options.detune) oscillator.detune.value = options.detune;
    const sources = [oscillator];
    if (options.vibrato && options.vibrato.depth > 0) {
      sources.push(modulate(rc, options.vibrato, oscillator.detune, options.vibrato.depth));
    }
    oscillator.connect(chain.input);
    oscillator.start(time);
    return chain.voice(sources);
  });
}

export { tone };
