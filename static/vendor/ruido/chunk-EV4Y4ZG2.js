// src/core/envelope.ts
var LN_1000 = Math.log(1e3);
var timeConstant = (seconds) => Math.max(seconds, 1e-4) / LN_1000;
var clamp = (value, min, max) => Math.min(max, Math.max(min, value));
function resolveEnvelope(options, defaults = {}) {
  const pick = (key, fallback) => options[key] ?? defaults[key] ?? fallback;
  return {
    attack: Math.max(5e-4, pick("attack", 2e-3)),
    decay: Math.max(1e-3, pick("decay", 0.2)),
    sustain: clamp(pick("sustain", 0), 0, 1),
    release: Math.max(5e-3, pick("release", 0.15)),
    hold: Math.max(0, pick("hold", 0.4)),
    peak: Math.max(0, pick("peak", 0.2))
  };
}
function stretchEnvelope(env, stretch) {
  if (stretch === 1) return env;
  return {
    ...env,
    attack: env.attack * stretch,
    decay: env.decay * stretch,
    release: env.release * stretch,
    hold: env.hold * stretch
  };
}
function envelopeLength(env) {
  return env.sustain > 0 ? env.attack + env.hold + env.release : env.attack + env.decay;
}
function envelopeValue(env, peak, elapsed) {
  if (elapsed <= 0) return 0;
  if (elapsed < env.attack) return peak * elapsed / env.attack;
  const target = env.sustain * peak;
  return target + (peak - target) * Math.exp(-(elapsed - env.attack) / timeConstant(env.decay));
}
function scheduleEnvelope(param, env, peak, start, held) {
  param.setValueAtTime(0, start);
  param.linearRampToValueAtTime(peak, start + env.attack);
  param.setTargetAtTime(env.sustain * peak, start + env.attack, timeConstant(env.decay));
  let end = env.sustain > 0 ? Infinity : start + env.attack + env.decay;
  let released = false;
  let rampEnd = start + env.attack;
  const cut = (at) => {
    param.cancelScheduledValues(at);
    if (at <= start || at >= rampEnd) return;
    param.linearRampToValueAtTime(envelopeValue(env, peak, at - start), at);
    rampEnd = at;
  };
  const release = (at) => {
    if (released || env.sustain === 0) return end;
    released = true;
    const time = Math.max(at, start);
    cut(time);
    param.setValueAtTime(envelopeValue(env, peak, time - start), time);
    param.setTargetAtTime(0, time, timeConstant(env.release));
    end = time + env.release;
    return end;
  };
  if (!held && env.sustain > 0) release(start + env.attack + env.hold);
  return {
    get end() {
      return end;
    },
    release,
    cut
  };
}

// src/core/layer.ts
var STOP_PADDING = 0.05;
var STOP_FADE = 6e-3;
var MODULATION_FADE_IN = 0.12;
var clamp2 = (value, min, max) => Math.min(max, Math.max(min, value));
var finite = (value, fallback) => value !== void 0 && Number.isFinite(value) ? value : fallback;
function clampFrequency(context, frequency) {
  return clamp2(frequency, 10, context.sampleRate / 2 * 0.95);
}
function glide(context, param, from, to, duration, start) {
  param.setValueAtTime(clampFrequency(context, from), start);
  if (to === void 0) return;
  param.exponentialRampToValueAtTime(clampFrequency(context, to), start + Math.max(1e-3, duration));
}
function modulate(rc, modulation, target, depth) {
  const { context, time } = rc;
  const lfo = context.createOscillator();
  lfo.frequency.value = modulation.rate;
  const amount = context.createGain();
  const onset = time + (modulation.delay ?? 0) * rc.stretch;
  amount.gain.setValueAtTime(0, time);
  amount.gain.setValueAtTime(0, onset);
  amount.gain.linearRampToValueAtTime(depth, onset + MODULATION_FADE_IN);
  lfo.connect(amount).connect(target);
  lfo.start(time);
  return lfo;
}
function createFilter(rc, filter, env) {
  const { context, time } = rc;
  const node = context.createBiquadFilter();
  node.type = filter.type ?? "lowpass";
  const scale = (filter.track === false ? 1 : rc.pitch) * rc.force;
  const glideTo = filter.glideTo === void 0 ? void 0 : filter.glideTo * scale;
  const glideTime = filter.glideTime === void 0 ? env.attack + env.decay : filter.glideTime * rc.stretch;
  glide(context, node.frequency, filter.frequency * scale, glideTo, glideTime, time);
  if (filter.q !== void 0) node.Q.value = filter.q;
  return node;
}
function buildChain(rc, options, baseEnv) {
  const { context, time } = rc;
  const env = stretchEnvelope(baseEnv, rc.stretch);
  const amp = context.createGain();
  const scheduled = scheduleEnvelope(amp.gain, env, env.peak * rc.force, time, rc.held);
  if (options.pan) {
    const panner = context.createStereoPanner();
    panner.pan.value = clamp2(options.pan, -1, 1);
    amp.connect(panner).connect(rc.destination);
  } else {
    amp.connect(rc.destination);
  }
  let input = amp;
  const modulators = [];
  if (options.tremolo && options.tremolo.depth > 0) {
    const depth = clamp2(options.tremolo.depth, 0, 1);
    const tremolo = context.createGain();
    tremolo.gain.value = 1 - depth / 2;
    modulators.push(modulate(rc, options.tremolo, tremolo.gain, depth / 2));
    tremolo.connect(input);
    input = tremolo;
  }
  if (options.filter) {
    const filter = createFilter(rc, options.filter, env);
    filter.connect(input);
    input = filter;
  }
  return {
    input,
    env,
    voice(sources) {
      const all = [...sources, ...modulators];
      const stopAt = (at) => {
        for (const source of all) {
          try {
            source.stop(at);
          } catch {
          }
        }
      };
      if (Number.isFinite(scheduled.end)) stopAt(scheduled.end + STOP_PADDING);
      return {
        get end() {
          return scheduled.end;
        },
        release(at) {
          const end = scheduled.release(at);
          if (Number.isFinite(end)) stopAt(end + STOP_PADDING);
          return end;
        },
        stop(at) {
          scheduled.cut(at);
          amp.gain.setTargetAtTime(0, at, STOP_FADE);
          stopAt(at + STOP_FADE * 8);
        }
      };
    }
  };
}
function defineLayer(kind, options, defaults, render) {
  const env = resolveEnvelope(options, defaults);
  return {
    kind,
    offset: Math.max(0, options.offset ?? 0),
    length: envelopeLength(env),
    ...options.from ? { from: options.from } : {},
    ...options.effects?.length ? { effects: options.effects } : {},
    render: (rc) => render(rc, env)
  };
}

export { buildChain, clamp2 as clamp, defineLayer, finite, glide, modulate, timeConstant };
