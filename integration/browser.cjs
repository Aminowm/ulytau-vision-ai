// Check the production UI against the same real worker records as the API assertions.
const {createRequire} = require('node:module');
const {resolve} = require('node:path');
const {chromium, expect} = createRequire(resolve('package.json'))('@playwright/test');
const [origin, apiPath, visit, ...evidence] = process.argv.slice(2);

async function check() {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({baseURL: origin});
    await page.goto('/login');
    await page.locator('input[autocomplete="username"]').fill('operator');
    await page.locator('input[type="password"]').fill('correct-horse-battery');
    await page.locator('button[type="submit"]').click();
    await expect(page.locator('.topbar')).toBeVisible();
    const cam = apiPath.includes('/yellow/') ? 'cam-y-01' : 'cam-p-01';
    const tile = page.locator('.cam-tile').filter({has: page.getByText(cam === 'cam-y-01' ? 'Камера Y1' : 'Камера P1', {exact:true})});
    const scene = tile.locator('.cv-scene');
    await expect(scene).toBeVisible();
    const initial = await scene.getAttribute('data-ms');
    await tile.getByRole('button').click();
    await expect.poll(() => scene.getAttribute('data-ms')).not.toBe(initial);
    await tile.getByRole('button').click();
    const path = '/api/v1/cameras/' + cam + '/preview';
    const indexPacket = await (await page.request.get(path)).json();
    const slider = tile.getByRole('slider');
    await slider.press('Home');
    let checked = false;
    for (const [i, ms] of indexPacket.frames.entries()) {
      const packet = await (await page.request.get(path + '/' + indexPacket.run + '/' + ms)).json();
      if (i) await slider.press('ArrowRight');
      const j = packet.tracks.findIndex(track => track.visits.length > 0);
      if (j < 0) continue;
      await expect(scene).toHaveAttribute('data-ms', String(ms));
      const box = scene.locator('rect.cv-box').nth(j);
      expect(Number(await box.getAttribute('x'))).toBeCloseTo(packet.tracks[j].bbox[0] * packet.width, 4);
      expect(await scene.locator('image').getAttribute('href') === 'data:image/jpeg;base64,' + packet.jpeg).toBe(true);
      checked = true;
      break;
    }
    expect(checked).toBe(true);
    const received = page.waitForResponse(r => new URL(r.url()).pathname === apiPath);
    await page.goto(apiPath.replace('/api/v1', ''));
    const journal = await (await received).json();
    const index = journal.items.findIndex(row => row.id === visit);
    expect(index).toBeGreaterThanOrEqual(0);
    await page.locator('tbody tr.clickable').nth(index).click();
    for (const url of evidence) {
      const image = page.locator(`.evidence img[src="${url}"]`);
      await image.scrollIntoViewIfNeeded();
      await expect.poll(() => image.evaluate(img => img.naturalWidth)).toBe(3840);
    }
  } finally {
    await browser.close();
  }
}
check().catch(err => { console.error(err); process.exitCode = 1; });
