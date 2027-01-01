import { room } from './chunk-L7I56JRA.js';

// src/core/cue.ts
var EMPHASIS_GAIN = { subtle: 0.8, normal: 1, strong: 1.12 };
var RANK = { subtle: 0, normal: 1, strong: 2 };
var defaultSpace = room();
function flatten(inputs, into = []) {
  for (const input of inputs) {
    if (Array.isArray(input)) flatten(input, into);
    else into.push(input);
  }
  return into;
}
function isCue(value) {
  return typeof value === "object" && value !== null && value.__ruido === "cue";
}
function isTheme(value) {
  return typeof value === "object" && value !== null && value.__ruido === "theme";
}
function isDefinition(sound) {
  return "layers" in sound;
}
function defineKeys(keys) {
  return Object.fromEntries(Object.entries(keys).map(([key, sound]) => [key, isDefinition(sound) ? defineCue(sound) : sound]));
}
function isFinished(cue) {
  if (cue.release && !isCue(cue.release)) return false;
  return Object.values(cue.keys ?? {}).every((sound) => !isDefinition(sound) || isCue(sound));
}
function defineCue(definition) {
  if (isCue(definition) && isFinished(definition)) return definition;
  return {
    layers: flatten(definition.layers),
    gain: definition.gain ?? 1,
    ...definition.vary ? { vary: definition.vary } : {},
    room: definition.room ?? 1,
    retrigger: definition.retrigger ?? "replace",
    minInterval: definition.minInterval ?? 0.02,
    effects: definition.effects ?? [],
    ...definition.keys ? { keys: defineKeys(definition.keys) } : {},
    ...definition.release ? { release: defineCue(definition.release) } : {},
    __ruido: "cue"
  };
}
function arrange(layers, emphasis) {
  const rank = RANK[emphasis] ?? RANK.normal;
  return layers.filter((layer) => !layer.from || RANK[layer.from] <= rank);
}
function cueLength(cue, emphasis = "strong", stretch = 1) {
  const layers = arrange(cue.layers, emphasis);
  if (layers.length === 0) return 0;
  return Math.max(...layers.map((layer) => (layer.offset + layer.length) * stretch));
}
function defineTheme(definition) {
  const base = definition.extends;
  const cues = { ...base?.cues ?? {} };
  for (const [name, cue] of Object.entries(definition.cues)) cues[name] = defineCue(cue);
  return {
    name: definition.name,
    cues,
    gain: definition.gain ?? base?.gain ?? 1,
    room: definition.room ?? base?.room ?? 1,
    space: definition.space !== void 0 ? definition.space : base?.space ?? defaultSpace,
    __ruido: "theme"
  };
}
function chainTails(effects, start) {
  let linger = start;
  let tail = start;
  for (const effect of effects) {
    if (effect.mode === "insert") linger += effect.tail;
    else if (effect.mix > 0) tail = Math.max(tail, linger + effect.tail);
  }
  return { tail: Math.max(tail, linger), linger };
}
function activeSpace(cue, theme) {
  return theme.space && theme.space.mix * cue.room * theme.room > 0 ? theme.space : null;
}
function effectTails(cue, layers, space) {
  let tail = 0;
  let groups = 0;
  const seen = /* @__PURE__ */ new Set();
  for (const layer of layers) {
    if (!layer.effects?.length || seen.has(layer.effects)) continue;
    seen.add(layer.effects);
    const group = chainTails(layer.effects, 0);
    tail = Math.max(tail, group.tail);
    groups = Math.max(groups, group.linger);
  }
  const chain = chainTails(cue.effects, groups);
  tail = Math.max(tail, chain.tail, space ? chain.linger + space.tail : 0);
  return { tail, linger: chain.linger };
}
function cueTail(cue, emphasis, space) {
  return effectTails(cue, arrange(cue.layers, emphasis), space).tail;
}

export { EMPHASIS_GAIN, activeSpace, arrange, cueLength, cueTail, defineCue, defineTheme, effectTails, isCue, isTheme };
