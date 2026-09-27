// Node + Playwright/Chromium in the invoking environment; no runtime/plugin imports.
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright');
const { SOURCE, SAFE, SURFACES, visibleSource, measureComposition, assertCatalogLayout } = require('./catalog-layout.cjs');

const root = path.resolve(__dirname, '../..');
const media = path.join(root, 'docs/media');
const EXPORTS = [
  { selector: '#hero', filename: 'remarkable-hermes-header.png', group: 'readme' },
  { selector: '#requests', filename: 'remarkable-requests.png', group: 'readme' },
  { selector: '#catalog', filename: 'remarkable-hermes-catalog.png', group: 'catalog' },
];

async function loadArtboards(page) {
  await page.goto(pathToFileURL(path.join(media, 'source/artboards.html')).href);
  await page.evaluate(() => document.fonts.ready);
  await page.waitForFunction(() => [...document.images].every(image => image.complete && image.naturalWidth > 0), null, { timeout: 10000 });
}

async function verifyFonts(page) {
  const session = await page.context().newCDPSession(page);
  try {
    await session.send('DOM.enable');
    await session.send('CSS.enable');
    const { root: doc } = await session.send('DOM.getDocument');
    const fonts = {};
    for (const prefix of ['#hero', '#catalog']) {
      for (const [element, family] of [['h1', /Courier New/], ['.copy p', /Courier New/], ['.maker', /Oxanium/], ['.eyebrow', /Departure/]]) {
        const selector = `${prefix} ${element}`;
        const { nodeId } = await session.send('DOM.querySelector', { nodeId: doc.nodeId, selector });
        fonts[selector] = (await session.send('CSS.getPlatformFontsForNode', { nodeId })).fonts;
        if (!fonts[selector].some(font => family.test(font.familyName) && font.glyphCount > 0)) {
          throw Error(`Expected rendered ${family} glyphs at ${selector}; install the documented fonts`);
        }
      }
    }
    return fonts;
  } finally {
    await session.detach();
  }
}

// Local CSS fixtures, not screenshots of the public website. Use the same helper
// on the old shared header and the candidate for comparable before/after evidence.
async function renderPreviews(page, imagePath, outDir) {
  fs.mkdirSync(outDir, { recursive: true });
  const image = `data:image/png;base64,${fs.readFileSync(imagePath).toString('base64')}`;
  const report = [];
  for (const surface of [{ name: 'source', ...SOURCE }, ...SURFACES]) {
    const border = surface.name.endsWith('hero') ? 1 : 0;
    await page.setViewportSize({ width: Math.max(surface.width, 390), height: Math.max(surface.height + border, 600) });
    await page.setContent(`<!doctype html><html><head><meta charset="utf-8"><title>Local catalog crop fixture</title><style>
      body{margin:0;background:#080909}img{display:block;box-sizing:border-box;width:${surface.width}px;height:${surface.height + border}px;object-fit:cover;object-position:50% 50%;border-bottom:${border}px solid #34332f}
      </style></head><body><img alt="Local crop proof"></body></html>`);
    await page.locator('img').evaluate(async (element, src) => { element.src = src; await element.decode(); }, image);
    const geometry = await page.locator('img').evaluate(element => {
      const bounds = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      return {
        naturalWidth: element.naturalWidth, naturalHeight: element.naturalHeight,
        width: bounds.width, height: bounds.height, borderBottom: parseFloat(style.borderBottomWidth),
        objectFit: style.objectFit, objectPosition: style.objectPosition,
      };
    });
    const filename = `${surface.name}.png`;
    await page.locator('img').screenshot({ path: path.join(outDir, filename) });
    report.push({ name: surface.name, filename, ...geometry, visibleSource: visibleSource({ width: geometry.naturalWidth, height: geometry.naturalHeight }, surface) });
  }
  fs.writeFileSync(path.join(outDir, 'geometry.json'), `${JSON.stringify({ kind: 'local CSS fixtures, not live website', imagePath, safeBand: SAFE, surfaces: report }, null, 2)}\n`);
  return report;
}

function options(args) {
  const result = { only: 'all', outDir: media };
  const names = { '--only': 'only', '--out-dir': 'outDir', '--evidence-dir': 'evidenceDir', '--preview-image': 'previewImage' };
  for (let index = 0; index < args.length; index += 2) {
    if (!names[args[index]] || !args[index + 1] || args[index + 1].startsWith('--')) throw Error(`Unknown or incomplete option: ${args[index]}`);
    result[names[args[index]]] = args[index + 1];
  }
  if (!['all', 'catalog', 'readme'].includes(result.only)) throw Error('--only must be all, catalog or readme');
  if (result.previewImage && !result.evidenceDir) throw Error('--preview-image requires --evidence-dir');
  if (!result.previewImage && result.evidenceDir && result.only === 'readme') throw Error('Catalog evidence requires --only catalog or all');
  return result;
}

async function main(args) {
  const config = options(args);
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1200, height: 700 }, deviceScaleFactor: 1 });
    const errors = [];
    page.on('pageerror', error => errors.push(String(error)));
    page.on('requestfailed', request => {
      // CDP CSS.enable may issue an extra file:// source-inspection request of
      // type "other" rejected with "origin". Check real document/assets here;
      // rendered glyph checks below separately verify font usage.
      if (['document', 'image', 'font', 'stylesheet'].includes(request.resourceType())) {
        errors.push(`${request.url()}: ${request.failure()?.errorText}`);
      }
    });
    if (config.previewImage) {
      const previews = await renderPreviews(page, path.resolve(config.previewImage), path.resolve(config.evidenceDir));
      if (errors.length) throw Error(errors.join('\n'));
      console.log(JSON.stringify({ previews }, null, 2));
      return;
    }
    await loadArtboards(page);
    const fonts = await verifyFonts(page);
    const layout = await measureComposition(page, '#catalog');
    // Fail before overwriting any exports if important content no longer fits.
    assertCatalogLayout(layout);
    if (errors.length) throw Error(errors.join('\n'));
    const outDir = path.resolve(config.outDir);
    fs.mkdirSync(outDir, { recursive: true });
    const exports = EXPORTS.filter(item => config.only === 'all' || item.group === config.only);
    for (const item of exports) {
      await page.locator(item.selector).screenshot({ path: path.join(outDir, item.filename) });
    }
    if (config.evidenceDir) {
      await renderPreviews(page, path.join(outDir, 'remarkable-hermes-catalog.png'), path.resolve(config.evidenceDir));
      fs.writeFileSync(path.join(config.evidenceDir, 'layout.json'), `${JSON.stringify({ safeBand: SAFE, layout, fonts }, null, 2)}\n`);
    }
    if (errors.length) throw Error(errors.join('\n'));
    console.log(JSON.stringify({ images: exports.map(item => path.join(outDir, item.filename)), safeBand: SAFE, layout, fonts, errors }, null, 2));
  } finally {
    await browser.close();
  }
}

module.exports = { EXPORTS, loadArtboards, verifyFonts, renderPreviews, options, main };
if (require.main === module) main(process.argv.slice(2)).catch(error => { console.error(error); process.exitCode = 1; });
