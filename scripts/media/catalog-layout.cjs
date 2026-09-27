// Observed Hermes website geometry, not a guarantee about future site revisions.
const assert = require('node:assert/strict');

const SOURCE = { width: 1200, height: 600 };
const SAFE = { left: 60, top: 130, right: 1140, bottom: 470 };
const SURFACES = [
  { name: 'card', width: 360, height: 180 },
  // 1134×360 border box, minus the 1px bottom border.
  { name: 'wide-hero', width: 1134, height: 359 },
  { name: 'medium-hero', width: 900, height: 359 },
  { name: 'narrow-hero', width: 390, height: 194 },
];
// Manually identified source-art region containing the tablet, pen and paper.
// Coordinates refer to remarkable-editorial-original.png (1774×887).
const ILLUSTRATION = { left: 870, top: 120, right: 1640, bottom: 800 };

function visibleSource(source, frame) {
  const scale = Math.max(frame.width / source.width, frame.height / source.height);
  const width = frame.width / scale;
  const height = frame.height / scale;
  return {
    left: (source.width - width) / 2,
    top: (source.height - height) / 2,
    right: (source.width + width) / 2,
    bottom: (source.height + height) / 2,
  };
}

function contains(outer, inner) {
  const epsilon = 0.01;
  return inner.left >= outer.left - epsilon && inner.top >= outer.top - epsilon &&
    inner.right <= outer.right + epsilon && inner.bottom <= outer.bottom + epsilon;
}

async function measureComposition(page, selector) {
  return page.locator(selector).evaluate((art, illustration) => {
    const origin = art.getBoundingClientRect();
    const rect = (box) => ({
      left: box.left - origin.left, top: box.top - origin.top,
      right: box.right - origin.left, bottom: box.bottom - origin.top,
    });
    const content = [];
    for (const [name, query] of [
      ['community label', '.eyebrow'], ['title', 'h1'],
      ['benefit', '.copy p'], ['maker', '.maker'],
    ]) {
      const element = art.querySelector(query);
      if (!element) throw Error(`Missing ${name}`);
      const style = getComputedStyle(element);
      if (style.display === 'none' || style.visibility !== 'visible' || Number(style.opacity) === 0) {
        throw Error(`Hidden ${name}`);
      }
      content.push({ name, text: element.textContent, bounds: rect(element.getBoundingClientRect()),
        clientWidth: element.clientWidth, scrollWidth: element.scrollWidth });
      // Detect text spilling outside a fixed-size parent as well as container moves.
      const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
      while (walker.nextNode()) {
        if (!walker.currentNode.textContent.trim()) continue;
        const range = document.createRange();
        range.selectNodeContents(walker.currentNode);
        for (const fragment of range.getClientRects()) {
          content.push({ name: `${name} text`, bounds: rect(fragment) });
        }
      }
    }
    const image = art.querySelector('.plate');
    if (!image || !image.complete || image.naturalWidth !== 1774 || image.naturalHeight !== 887) {
      throw Error('Original editorial plate missing or changed; recheck its content region');
    }
    const box = image.getBoundingClientRect();
    const scale = Math.min(box.width / image.naturalWidth, box.height / image.naturalHeight);
    const left = box.left - origin.left + (box.width - image.naturalWidth * scale) / 2;
    const top = box.top - origin.top + (box.height - image.naturalHeight * scale) / 2;
    content.push({ name: 'tablet, pen and sketches', bounds: {
      left: left + illustration.left * scale, top: top + illustration.top * scale,
      right: left + illustration.right * scale, bottom: top + illustration.bottom * scale,
    } });
    return { width: origin.width, height: origin.height, content };
  }, ILLUSTRATION);
}

function assertCatalogLayout(layout) {
  assert.equal(layout.width, SOURCE.width, 'Catalog width');
  assert.equal(layout.height, SOURCE.height, 'Catalog height');
  for (const surface of SURFACES) {
    assert.ok(contains(visibleSource(SOURCE, surface), SAFE), `${surface.name}: safe band was cropped`);
  }
  for (const item of layout.content) {
    if (item.scrollWidth !== undefined) {
      assert.ok(item.scrollWidth <= item.clientWidth + 1,
        `${item.name} overflows its own width: ${item.scrollWidth} > ${item.clientWidth}`);
    }
    assert.ok(contains(SAFE, item.bounds), `${item.name} outside safe band: ${JSON.stringify(item.bounds)}`);
  }
}

module.exports = { SOURCE, SAFE, SURFACES, ILLUSTRATION, visibleSource, contains, measureComposition, assertCatalogLayout };
