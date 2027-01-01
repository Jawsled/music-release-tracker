// Optional browser QA driver (needs Playwright and a Chromium-family browser):
// BRAVE_PATH=/path/to/brave APP_URL=http://127.0.0.1:7070 node tests/js/sound-loaded-in-browser.mjs
// Uses a throwaway browser profile and never persists test preferences.
import assert from 'node:assert/strict';
import { chromium } from 'playwright';

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.BRAVE_PATH || undefined,
  args: ['--autoplay-policy=no-user-gesture-required'],
});
const page = await browser.newPage({ viewport: { width: 1280, height: 820 } });
const errors = [];
page.on('pageerror', error => errors.push(error.message));
try {
  await page.addInitScript(() => {
    window.__soundProbe = [];
    const createOscillator = AudioContext.prototype.createOscillator;
    AudioContext.prototype.createOscillator = function () {
      const oscillator = createOscillator.call(this);
      const start = oscillator.start.bind(oscillator);
      oscillator.start = (...args) => {
        window.__soundProbe.push({ state: this.state, time: this.currentTime });
        return start(...args);
      };
      return oscillator;
    };
  });
  await page.goto((process.env.APP_URL || 'http://127.0.0.1:7070') + '/', { waitUntil: 'domcontentloaded', timeout: 10000 });
  await page.locator('#settings-btn').click();
  const switchEl = page.locator('#interface-sounds-enabled');
  const volume = page.locator('#interface-sound-volume');
  const preview = page.locator('#interface-sound-preview');
  const status = page.locator('#interface-sounds-status');
  await page.waitForFunction(() => document.querySelector('#interface-sound-preview').offsetParent !== null);
  assert.equal(await preview.isEnabled(), true, 'preview must become available after sound.js binds');
  assert.match(await status.innerText(), /^On at 35%/);
  await preview.click();
  await page.waitForFunction(() => document.querySelector('#interface-sounds-status').textContent.startsWith('Preview sent at 35%'));
  const startsAfterPreview = await page.evaluate(() => window.__soundProbe.length);
  assert.ok(startsAfterPreview >= 2, 'Preview creates audible shaping and synthesis voices');
  assert.equal((await page.evaluate(() => window.__soundProbe)).every(item => item.state === 'running'), true);
  await switchEl.uncheck();
  assert.equal(await preview.isDisabled(), true);
  assert.match(await status.innerText(), /^Off\./);
  const beforeMutedPreview = await page.evaluate(() => window.__soundProbe.length);
  await preview.evaluate(el => el.click());
  assert.equal(await page.evaluate(() => window.__soundProbe.length), beforeMutedPreview, 'Off suppresses preview');
  await switchEl.check();
  await volume.evaluate(el => {
    el.value = '60';
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  });
  await page.waitForFunction(() => document.querySelector('#interface-sounds-status').textContent.startsWith('Preview sent at 60%'));
  assert.deepEqual(await page.evaluate(() => JSON.parse(localStorage.getItem('mrt_interface_sound'))), { enabled: true, volume: 0.6 });
  assert.equal(await status.evaluate(el => el.classList.contains('error')), false);
  assert.deepEqual(errors, []);
  const oscillatorStarts = await page.evaluate(() => window.__soundProbe.length);
  console.log(`PASS: Preview starts running Web Audio voices; Off suppresses them; On and volume previews persist (${oscillatorStarts} oscillator starts).`);
} finally {
  await browser.close();
  assert.equal(errors.length, 0, errors.join('\n'));
}
