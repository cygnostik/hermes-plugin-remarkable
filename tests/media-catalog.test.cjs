const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');
const { loadArtboards, verifyFonts } = require('../scripts/media/render-promo.cjs');
const {
  SOURCE, SAFE, SURFACES, visibleSource, contains, measureComposition, assertCatalogLayout,
} = require('../scripts/media/catalog-layout.cjs');
const root = path.resolve(__dirname, '..');

test('centered cover uses the content box, not the bordered frame', () => {
  assert.deepEqual(visibleSource(SOURCE, SURFACES[0]), { left: 0, top: 0, right: 1200, bottom: 600 });
  const crop = visibleSource(SOURCE, SURFACES[1]);
  assert.ok(Math.abs(crop.top - 110.05291005291008) < 0.001);
  assert.ok(Math.abs(crop.bottom - 489.9470899470899) < 0.001);
  assert.ok(contains(crop, SAFE));
  // A 2:1 resize retains the same fractional crop: dimensions alone cannot fix it.
  assert.ok(Math.abs(visibleSource({ width: 1440, height: 720 }, SURFACES[1]).top / 720 - crop.top / 600) < 1e-10);
});

test('real catalog composition keeps text and editorial subject in the safe band', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1200, height: 700 }, deviceScaleFactor: 1 });
    await loadArtboards(page);
    assert.equal(await page.locator('#catalog').count(), 1, 'Keep a dedicated catalog artboard, separate from the README');
    await verifyFonts(page);
    const layout = await measureComposition(page, '#catalog');
    assertCatalogLayout(layout);
    assert.match(layout.content.find(item => item.name === 'title').text, /reMarkable\s*for Hermes\./);
    assert.match(layout.content.find(item => item.name === 'benefit').text, /Send documents\.\s*Bring notes back\./);
    // A moved title must be rejected even if its container remains the right size.
    await page.locator('#catalog h1').evaluate(element => { element.style.transform = 'translateY(-100px)'; });
    const moved = await measureComposition(page, '#catalog');
    assert.throws(() => assertCatalogLayout(moved), /title.*outside safe band/);
    await page.locator('#catalog h1').evaluate(element => element.style.removeProperty('transform'));
    await page.locator('#catalog .plate').evaluate(element => { element.style.top = '26px'; });
    const shiftedArtwork = await measureComposition(page, '#catalog');
    assert.throws(() => assertCatalogLayout(shiftedArtwork), /tablet, pen and sketches outside safe band/);
  } finally {
    await browser.close();
  }
});

test('reject a title clipped inside its own narrow container', async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1200, height: 700 }, deviceScaleFactor: 1 });
    await loadArtboards(page);
    assertCatalogLayout(await measureComposition(page, '#catalog'));
    const overflow = await page.locator('#catalog h1').evaluate(element => {
      Object.assign(element.style, { width: '100px', whiteSpace: 'nowrap', overflow: 'hidden' });
      return { client: element.clientWidth, scroll: element.scrollWidth };
    });
    assert.ok(overflow.scroll > overflow.client, 'Reproduce actual clipped text, not only a moved box');
    const clipped = await measureComposition(page, '#catalog');
    assert.throws(() => assertCatalogLayout(clipped), /title.*overflows its own width/);
  } finally {
    await browser.close();
  }
});

test('catalog and README exports retain separate consumers and dimensions', () => {
  for (const [name, width, height] of [
    ['remarkable-hermes-catalog.png', 1200, 600],
    ['remarkable-hermes-header.png', 1200, 600],
    ['remarkable-requests.png', 1200, 450],
  ]) {
    const png = fs.readFileSync(path.join(root, 'docs/media', name));
    assert.equal(png.toString('ascii', 1, 4), 'PNG');
    assert.equal(png.readUInt32BE(16), width, name);
    assert.equal(png.readUInt32BE(20), height, name);
  }
  const readme = fs.readFileSync(path.join(root, 'README.md'), 'utf8');
  assert.match(readme, /\]\(docs\/media\/remarkable-hermes-header\.png\)/);
  assert.doesNotMatch(readme, /\]\(docs\/media\/remarkable-hermes-catalog\.png\)/);
});
