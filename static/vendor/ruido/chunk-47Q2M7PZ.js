// src/core/effect.ts
function defineEffect(definition) {
  return {
    kind: definition.kind,
    mode: definition.mode,
    mix: Math.min(1, Math.max(0, definition.mix ?? (definition.mode === "send" ? 0.25 : 1))),
    tail: Math.max(0, definition.tail ?? 0),
    build: definition.build
  };
}
var SEND_LINGER = 0.5;
var sends = /* @__PURE__ */ new WeakMap();
function entry(context, effect, destination) {
  let cache = sends.get(context);
  if (!cache) sends.set(context, cache = /* @__PURE__ */ new Map());
  const existing = cache.get(effect);
  if (existing) return existing;
  const nodes = effect.build(context);
  nodes.output.connect(destination);
  const created = { nodes, users: 0 };
  cache.set(effect, created);
  return created;
}
function sharedSend(context, effect, destination) {
  return entry(context, effect, destination).nodes;
}
function acquireSend(context, effect, destination) {
  const send = entry(context, effect, destination);
  if (send.timer !== void 0) clearTimeout(send.timer);
  send.timer = void 0;
  send.users += 1;
  return send.nodes;
}
function releaseSend(context, effect) {
  const cache = sends.get(context);
  const send = cache?.get(effect);
  if (!cache || !send || send.users === 0) return;
  send.users -= 1;
  if (send.users > 0) return;
  send.timer = setTimeout(() => {
    if (send.users > 0 || cache.get(effect) !== send) return;
    cache.delete(effect);
    send.nodes.output.disconnect();
  }, (effect.tail + SEND_LINGER) * 1e3);
}
function insert(context, effect, source) {
  const nodes = effect.build(context);
  const output = context.createGain();
  if (effect.mix >= 1) {
    source.connect(nodes.input);
    nodes.output.connect(output);
    return output;
  }
  const dry = context.createGain();
  dry.gain.value = 1 - effect.mix;
  const wet = context.createGain();
  wet.gain.value = effect.mix;
  source.connect(dry).connect(output);
  source.connect(nodes.input);
  nodes.output.connect(wet).connect(output);
  return output;
}

export { acquireSend, defineEffect, insert, releaseSend, sharedSend };
