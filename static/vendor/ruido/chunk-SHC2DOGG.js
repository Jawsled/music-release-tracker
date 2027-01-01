import { defineEffect } from './chunk-47Q2M7PZ.js';

// src/effects/echo.ts
function echo(options = {}) {
  const time = Math.min(2, Math.max(0.01, options.time ?? 0.16));
  const feedback = Math.min(0.9, Math.max(0, options.feedback ?? 0.35));
  const repeats = feedback > 0 ? Math.log(1e-3) / Math.log(feedback) : 1;
  return defineEffect({
    kind: "echo",
    mode: "send",
    mix: options.mix ?? 0.2,
    tail: time * (repeats + 1),
    build(context) {
      const input = context.createGain();
      const output = context.createGain();
      const tone = context.createBiquadFilter();
      tone.type = "lowpass";
      tone.frequency.value = options.tone ?? 3e3;
      const left = context.createDelay(2);
      const right = context.createDelay(2);
      left.delayTime.value = time;
      right.delayTime.value = time;
      const loopLeft = context.createGain();
      const loopRight = context.createGain();
      loopLeft.gain.value = feedback;
      loopRight.gain.value = feedback;
      const merger = context.createChannelMerger(2);
      input.connect(tone).connect(left);
      if (options.spread === false) {
        left.connect(loopLeft).connect(left);
        left.connect(merger, 0, 0);
        left.connect(merger, 0, 1);
      } else {
        left.connect(loopLeft).connect(right);
        right.connect(loopRight).connect(left);
        left.connect(merger, 0, 0);
        right.connect(merger, 0, 1);
      }
      merger.connect(output);
      return { input, output };
    }
  });
}

export { echo };
