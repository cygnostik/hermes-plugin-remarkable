# Promotional media

## Exports and consumers

| File | Dimensions | Consumer |
| --- | --- | --- |
| `remarkable-hermes-catalog.png` | 1200×600 | Candidate for the catalog's shared `image`: card, detail-page header and page Open Graph image. |
| `remarkable-hermes-header.png` | 1200×600 | Full editorial README composition; the root README still uses this file. |
| `remarkable-requests.png` | 1200×450 | README examples, not recorded tool output. |
| `remarkable-editorial-original.png` | 1774×887 | Preserved source plate, not a catalog export. |

`source/artboards.html` has separate `#catalog`, `#hero` (README) and `#requests` artboards. The catalog recomposes the same artwork: its tablet, pen and sketch sheet move inward, and its title/benefit are larger for the small card. It is not a same-ratio resize of the README header. The original README composition and request panel are preserved.

The catalog candidate is a local asset, not a published listing change. Updating it here does not change the reviewed catalog pin or the live image URL. Publication needs separate approval and a reviewed update to the pin and image URL. There is no separate detail-hero or focal-point field. This export does not configure GitHub's repository Social preview.

## Actual crop contract

The [catalog guide](https://hermes-agent.nousresearch.com/docs/user-guide/features/plugin-catalog) recommends 2:1 for the shared banner. The deployed [detail page](https://hermes-agent.nousresearch.com/docs/plugins/remarkable) instead uses full width, `max-height: 360px`, centered `object-fit: cover`. At its measured wide size, the 1134×360 border box has a 1px bottom border, leaving **1134×359 image content**. A 1200×600 source therefore retains approximately **y=110.05–489.95**. Merely exporting a different 2:1 resolution does not change that fractional crop.

`scripts/media/catalog-layout.cjs` records these content-box fixtures:

| Surface | Image content box | Visible source area |
| --- | --- | --- |
| Small card | 360×180 | Full 1200×600 image |
| Measured wide detail header | 1134×359 | x=0–1200, y≈110.05–489.95 |
| Representative medium header | 900×359 | x=0–1200, y≈60.67–539.33 |
| Representative narrow header | 390×194 | Centered cover; only the border's small vertical loss |

The medium/narrow rows are local fixtures, not claims about the site's layout at a particular viewport. A narrow page can overflow the browser viewport independently of image cropping; this media change does not repair upstream page layout.

For source `Iw×Ih` and image content box `W×H`, the generator uses:

```text
scale = max(W / Iw, H / Ih)
visibleWidth = W / scale
visibleHeight = H / scale
left = (Iw - visibleWidth) / 2
 top = (Ih - visibleHeight) / 2
```

The authoring safe band is **x=60–1140, y=130–470**, inside all four crops. The generator measures actual DOM text fragments and containers rather than trusting canvas dimensions. The community label, title, benefit and maker occupy x=60–640 and y≈146–464, including the title's font bounds. The tablet/pen/sketch region occupies x≈756.85–1125.79, y≈137.50–463.31.

The art-region assertion maps a manually identified rectangle, **x=870–1640, y=120–800**, from the 1774×887 original through the rendered image. Recheck that annotation visually if the underlying artwork changes. Bounds tests do not recognize image content or prove small-text legibility. Outer desk decoration may crop; the paper sheet, tablet and pen must remain visible.

The old shared header already kept its title and most of the tablet visible; its upper sketch sheet extended above the wide crop. The regression check initially rejected that illustration region at y≈92.29. This change preserves the whole chosen subject and increases the title/benefit size without flattening the README composition into a shallow banner.

Gallery thumbnails use a different, 16:10 crop; **do not reuse the catalog candidate as a gallery-fit guarantee**. Imported README images retain their proportions. Downstream social services can apply their own crops to the page's Open Graph image.

## Regenerate and test

Requirements: Node.js 22+, Playwright with its Chromium browser, and system **Courier New**. The verified rendering environment used Playwright **1.62.1**, Chromium from that package, macOS and device scale factor 1. Oxanium and Departure Mono load from the repository. The generator checks actual rendered glyph usage through Chromium's DevTools protocol and fails if the expected font families are missing; it does not silently bless a fallback font. Pixel-identical output across different OS/font/browser builds is not promised.

Use an existing Playwright install without adding a runtime dependency:

```sh
export NODE_PATH="/path/to/existing/node_modules${NODE_PATH:+:$NODE_PATH}"
```

If needed, prepare an isolated media-tool install outside the repository:

```sh
MEDIA_TOOLS="${TMPDIR:?}/remarkable-media-tools"
npm install --prefix "$MEDIA_TOOLS" --no-save --package-lock=false playwright@1.62.1
node "$MEDIA_TOOLS/node_modules/playwright/cli.js" install chromium
export NODE_PATH="$MEDIA_TOOLS/node_modules${NODE_PATH:+:$NODE_PATH}"
```

From the repository root:

```sh
# Render all three exports; validation runs before any image is overwritten.
node scripts/media/render-promo.cjs

# Or render only the catalog candidate, leaving README files untouched.
node scripts/media/render-promo.cjs --only catalog

# Focused geometry, rendered-font, content and export checks; no cloud/device calls.
node --test tests/media-catalog.test.cjs
```

`--only readme` renders the two README exports. `--out-dir DIR` redirects all selected outputs, useful for a non-destructive regeneration comparison. The focused tests include deliberately displaced title and artwork checks, text clipped inside a narrow container, PNG dimensions, and the README's separate image reference. Text must fit its own width as well as the outer safe band; text-fragment bounds alone can include hidden overflow. No plugin runtime or account integration is imported.

For reproducible before/after crop evidence:

```sh
EVIDENCE="${TMPDIR:?}/remarkable-catalog-proof"
node scripts/media/render-promo.cjs \
  --preview-image docs/media/remarkable-hermes-header.png \
  --evidence-dir "$EVIDENCE/before"
node scripts/media/render-promo.cjs --only catalog \
  --evidence-dir "$EVIDENCE/after"
```

Each evidence directory receives `source.png`, `card.png`, `wide-hero.png`, `medium-hero.png`, `narrow-hero.png` and `geometry.json`. The candidate render also writes `layout.json` with measured content bounds and font usage. These are **local CSS fixture screenshots**, not live website screenshots. Inspect the images at actual size, especially the small card and widest header. Before publication, substitute the candidate into an isolated copy of the live website at wide/narrow viewports and check light/dark themes; record viewport overflow separately. Repeat the live check after any approved publication.

The full generator was exercised into a separate output directory: the catalog export reproduced byte-for-byte, and both README exports remained byte-identical to their existing files. The focused tests passed. No cloud/device requests or plugin runtime tests were needed for this media-only change.

## Artwork, identity and licensing

The preserved source plate depicts a reMarkable-inspired e-paper tablet and scientific sketches. It was created through OpenAI image generation using ChatGPT OAuth. It is editorial artwork, not a device photograph or live plugin result.

The visual direction combines the paper/engraving and dark editorial families studied in [Nous's design booklet](https://nousresearch.com/wp-content/uploads/2024/03/NOUS-BRAND-BOOKLET-firstedition_1.pdf), without claiming official status or using Nous logos. The catalog composition retains this approved direction, existing colors, typography and maker signature.

Courier New is resolved from the rendering system, not distributed. Oxanium and Departure Mono are distributed with their SIL Open Font License notices in `source/`. The small ProDyn.ai maker signature uses the owner's supplied mark with approval. Brand marks remain their owners' property; the code license does not grant endorsement or impersonation rights.

The notebook capabilities and rendering limits are documented in [GUIDE.md](../../GUIDE.md) and the [acceptance record](../../ACCEPTANCE.md). Artwork does not expand that compatibility contract.
