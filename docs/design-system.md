# Design system (Zure style)

The Learning section follows the visual rules of [zure.com](https://zure.com/). They were extracted in December 2026 from:
- the site's public theme CSS (HubSpot theme "zure-2025-theme"),
- these pages: home, services, a customer case, a blog post, careers and contact.

Reference screenshots and CSS were kept in a gitignored local folder and are **not** committed (third-party content). The pages are described below instead.

All values live in CSS custom properties (design tokens) in [`frontend/src/styles.css`](../frontend/src/styles.css). The portal can override them; see [Overriding tokens](#overriding-tokens-portal).

## What the reference pages look like

- **Header:** a floating, rounded, light-grey translucent bar (frosted blur) across the top.
  - The logo sits on the left, separated by a dotted vertical divider.
  - Bold nav links have thin "+" icons.
  - A black "Contact" button sits on the right.
- **Heroes:** very large, tight-set, sans-serif display headlines.
  - Many sections are near-black (#1A1A1A) blocks with white text and a white CTA button.
  - Others are plain white with lots of whitespace.
- **Cards** (blog/case/job listings):
  - Light-grey (#F3F3F2) surface, 4px corners, no shadow, image on top.
  - A small uppercase label ("BLOG", "CASE"), then a bold title, with meta at the bottom.
- **Tags/chips:** small, solid fills in the accent palette (frozen blue, lime yellow, pink) with black text. On hover they invert to black.
- **Footer:** a big tagline, small column labels, bold links and an oversized logo wordmark.
- **Imagery and icons:**
  - Candid, natural-light photos of people.
  - Icons are thin line glyphs with square ends ("+", arrows "→").
- **Tone:** confident, direct, minimal. Generous whitespace, very few colours at a time, and black and white carry most of the page.

## Rules

| Area | Zure rule | Learning section implementation |
|---|---|---|
| Colour: neutrals | White, grey 100 `#F3F3F2`, grey 200 `#D9D9D6`, grey 600 `#666`, grey 800 `#333`, black `#1A1A1A` | Page `#fff`, surfaces `#F3F3F2`, text `#1A1A1A`, muted text `#666` |
| Colour: brand | Frozen blue 100 `#BEF6FE` / 500 `#70CAD1` / 700 `#037F91`; yellow `#C5DE05`; pink `#FBC1D4`; fierce red 300 `#FC8C7D` / 500 `#DE1E05` | Topic tags blue, content-type tags yellow, level tags pink, search highlights yellow, errors red |
| Borders | `rgba(0,0,0,.2)` hairlines, often dashed/dotted separators | Dashed card/section dividers; form controls use `#666` |
| Typography | Neue Haas Grotesk Display (headings, 600, line-height ~1.05, slightly negative tracking) and Text (body, 400, 1.5) | Same families by name, then Inter (free fallback), then Helvetica/Arial |
| Type scale | Fluid `clamp()` sizes; very large H1s; bold card titles | `--mcl-heading-l/m/s` are fluid; H1 up to 4rem |
| Labels | Small uppercase labels with letter spacing | Card meta, filter legends, table headers and "Matches in the transcript" |
| Spacing | Fluid spacing scale; wide container; gutter ≈ 1rem | `--mcl-space-3xs … xl`, max width 75rem |
| Radius | 0.25rem brand radius; 0.5rem "rounded"; pills 999rem | `--mcl-radius`, `--mcl-radius-rounded`, `--mcl-radius-full` |
| Buttons | Black fill, white text, display font 600, padding ≈ .9em 1.3em, letter-spacing .02em; hover = frozen-blue fill with black text | Primary buttons; white variant inside the dark hero; outlined secondary buttons |
| Links | Black, underlined; bold for navigation | Underlined text links; bold nav with an underline indicator for the current page |
| Cards | Grey surface, 4px radius, no shadow, label → title → meta | Minicode cards: uppercase meta eyebrow, bold title, 4-line summary, tags on a dashed separator. Hover adds a thin black outline |
| Tags | Solid fill, 4px radius, small text, hover inverts to black | `.mcl-tag--topic/type/level` |
| Header | Floating translucent rounded bar, logo + dotted divider | `.mcl-app__bar` with a `.mcl-app__logo` slot (standalone app only) |
| Hero | Near-black block, white text, white CTA | The listing header with the search box |
| Focus | Solid outline in the text colour | 2px solid outline with an offset; white inside the dark hero |
| Motion | 400ms `cubic-bezier(.6,.11,.4,.98)` | `--mcl-transition`; disabled under `prefers-reduced-motion` |

## Accessibility adjustments (WCAG AA)

- **Frozen blue `#70CAD1`** fails as text on white (≈1.8:1). It is used only as a fill behind black text (≈10:1).
- **Accent text** (timestamps, links in transcript hits) uses `#026A79`. Zure's own blue 700 `#037F91` is only ≈4.3:1 on the grey surface, so it is darkened slightly to ≈5.7:1.
- **Muted text `#666`** on white is ≈5.7:1. Red `#DE1E05` on white is ≈4.9:1.
- **Form-control borders** use `#666` (not the 20% black hairline), to meet the 3:1 non-text contrast rule.
- **Focus:** always visible. The focus colour flips to white on the dark hero.
- **Unchanged:** keyboard flow, aria labels and ESLint jsx-a11y rules. The layout collapses to one column below 50rem.

## Fonts and assets (licensing)

- **Neue Haas Grotesk** is a commercial font that Zure serves through Adobe Fonts. It is **not** bundled. The stack names it first, so it is used automatically if the portal page already loads it (for example, through the company's Adobe Fonts kit).
- **Inter** is the free fallback, under the SIL Open Font License, via the `@fontsource-variable/inter` npm package.
  - It is imported only by the standalone app (`src/main.tsx`). The embeddable library ships no font files and inherits whatever the portal loads.
  - It is self-hosted, so no Google Fonts CDN call is made (GDPR).
- **Logo:** the Zure logo is not embedded.
  - The standalone header has a `.mcl-app__logo` slot that shows an image when `VITE_LOGO_URL` (and `VITE_LOGO_ALT`) is set.
  - In the portal, the portal's own header provides the logo.

## Tokens

The tokens are defined on `.mcl-root` (the embeddable component's root) and on `.mcl-app` (the standalone shell).

| Group | Tokens |
|---|---|
| Palette | `--mcl-color-black`, `-white`, `-grey-100`, `-grey-200`, `-grey-600`, `-grey-800`, `-blue`, `-blue-100`, `-blue-dark`, `-yellow`, `-pink`, `-red`, `-red-300` |
| Semantic colours | `--mcl-color-text`, `-text-muted`, `-bg`, `-surface`, `-surface-invert`, `-text-invert`, `-border`, `-border-strong`, `-link`, `-accent`, `-button`, `-button-text`, `-button-hover`, `-button-hover-text`, `-tag-topic`, `-tag-type`, `-tag-level`, `-tag-text`, `-mark`, `-focus`, `-error`, `-warn-bg`, `-danger-bg`, `-ok-bg`, `-edited-bg` |
| Typography | `--mcl-font-base`, `--mcl-font-heading`, `--mcl-font-weight-heading`, `--mcl-letter-spacing-heading`, `--mcl-text-xs/s/m`, `--mcl-heading-s/m/l` |
| Spacing | `--mcl-space-3xs`, `-2xs`, `-xs`, `-s`, `-m`, `-l`, `-xl`, `--mcl-max-width` |
| Shape and motion | `--mcl-radius`, `--mcl-radius-rounded`, `--mcl-radius-full`, `--mcl-stroke`, `--mcl-transition` |

### Overriding tokens (portal)

Override the **semantic** tokens first; the palette tokens only feed them. Load your overrides after `@minicode/learning-section/style.css`:

```css
.mcl-root {
  --mcl-font-base: "Portal Sans", system-ui, sans-serif;
  --mcl-font-heading: var(--mcl-font-base);
  --mcl-color-accent: #005a9e;      /* must stay ≥ 4.5:1 on white and on --mcl-color-surface */
  --mcl-color-tag-topic: #dbeafe;
  --mcl-radius: 0.5rem;
}
```

If you change colours, re-check the contrast of text tokens against `--mcl-color-bg` and `--mcl-color-surface`.
