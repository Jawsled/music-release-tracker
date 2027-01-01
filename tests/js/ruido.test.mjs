import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import * as ruido from '../../static/vendor/ruido/index.js';

const template = await readFile(new URL('../../templates/index.html', import.meta.url), 'utf8');
const soundScript = await readFile(new URL('../../static/js/sound.js', import.meta.url), 'utf8');

// This check is intentionally dependency-free so `node tests/js/ruido.test.mjs`
// works under the Windows sandbox, which cannot spawn Node's test worker.
const oldEnabled = ruido.isEnabled();
const oldVolume = ruido.getVolume();
try {
  ruido.setEnabled(true);
  ruido.setVolume(0.4);
  assert.equal(ruido.isEnabled(), true);
  assert.equal(ruido.getVolume(), 0.4);
  ruido.setEnabled(false);
  assert.equal(ruido.isEnabled(), false);
  assert.equal(ruido.listThemes().includes('glass'), true);
} finally {
  ruido.setEnabled(oldEnabled);
  ruido.setVolume(oldVolume);
}

const start = template.indexOf('id="settings-theme-section"');
const end = template.indexOf('aria-label="Sources"');
assert.ok(start >= 0 && end > start);
const block = template.slice(start, end);
assert.match(block, /id="settings-interface-sounds"/);
assert.match(block, /id="interface-sounds-enabled" role="switch" aria-describedby="interface-sounds-status"/);
assert.match(block, /id="interface-sound-volume"[^>]*aria-valuetext="35%"/);
assert.match(block, /id="interface-sound-preview"/);
assert.match(block, /sounds for clicks, check results/i);
assert.match(block, /plays after you interact/i);
assert.match(block, /Changes save in this browser/i);
assert.match(soundScript, /import\("\/static\/vendor\/ruido\/index\.js"\)/);
assert.match(soundScript, /api\.setTheme\("glass"\)/);
const scriptFiles = [...template.matchAll(/<script src="([^"]+)"/g)].map(match => match[1].split('?')[0]);
assert.ok(scriptFiles.indexOf('/static/js/sound.js') > 0
  && scriptFiles.indexOf('/static/js/sound.js') < scriptFiles.indexOf('/static/js/init.js'),
  'sound.js must be parsed before init.js calls its setup');
assert.doesNotMatch(soundScript, /handle\.playing/);
assert.match(soundScript, /el\.dataset\.ruidoOn = "press"/);
assert.match(soundScript, /el\.dataset\.ruidoRelease = ""/);
console.log('ruido runtime and sound settings checks passed');
