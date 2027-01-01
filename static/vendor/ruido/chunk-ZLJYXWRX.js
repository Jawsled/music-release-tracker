import { defineLayer, buildChain, glide, timeConstant, modulate } from './chunk-EV4Y4ZG2.js';

// src/layers/fm.ts
function fm(options) {
  const ratio = options.ratio ?? 2;
  const index = options.index ?? 2;
  return defineLayer("fm", options, {}, (rc, baseEnv) => {
    const chain = buildChain(rc, options, baseEnv);
    const { context, time } = rc;
    const frequency = options.frequency * rc.pitch;
    const glideTo = options.glideTo === void 0 ? void 0 : options.glideTo * rc.pitch;
    const glideTime = options.glideTime === void 0 ? chain.env.attack + chain.env.decay : options.glideTime * rc.stretch;
    const carrier = context.createOscillator();
    carrier.type = options.waveform ?? "sine";
    glide(context, carrier.frequency, frequency, glideTo, glideTime, time);
    const modulator = context.createOscillator();
    modulator.type = options.modulatorWaveform ?? "sine";
    glide(context, modulator.frequency, frequency * ratio, glideTo === void 0 ? void 0 : glideTo * ratio, glideTime, time);
    const deviation = context.createGain();
    const brightness = Math.sqrt(rc.force);
    const peakDeviation = index * frequency * ratio * brightness;
    deviation.gain.setValueAtTime(peakDeviation, time);
    if (options.indexTo !== void 0) {
      const indexTime = (options.indexTime ?? chain.env.decay) * rc.stretch;
      deviation.gain.setTargetAtTime(options.indexTo * frequency * ratio * brightness, time, timeConstant(indexTime));
    }
    modulator.connect(deviation).connect(carrier.frequency);
    const sources = [carrier, modulator];
    if (options.vibrato && options.vibrato.depth > 0) {
      sources.push(modulate(rc, options.vibrato, carrier.detune, options.vibrato.depth));
      sources.push(modulate(rc, options.vibrato, modulator.detune, options.vibrato.depth));
    }
    carrier.connect(chain.input);
    carrier.start(time);
    modulator.start(time);
    return chain.voice(sources);
  });
}

export { fm };
