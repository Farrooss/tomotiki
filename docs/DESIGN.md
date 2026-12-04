# Design (approved by the owner, Dec 2026)

**Where it lives now (2026-12-04):** tomotiki runs on the tomopress engine. The page design below is
tomopress's default `pulse` theme (`static/style.css`, engine-owned: change it in tomopress-template).
tomotiki's logo is in `config/logo.html` + `config/custom.css`, its favicon in `config/favicon.svg`.

Reference files: `design/mockup-2.html` (the approved page, responsive), `design/mockup-2.png`,
`design/mockup-2-phone.png`. Logo explorations: `design/logos.html`, `design/logo-iterations/`.

## Logo — "Pulse v1, orange t, O1"
- Wordmark: lowercase `tomotiki`, Space Grotesk 700, letter-spacing -.04em, cream #efe9dd.
- First `t` orange #ff6a3d. Both i's are dotless `ı` with CSS dots (0.2em circles):
  first dot orange with a slow pulse ring (3.6s, respects prefers-reduced-motion), second amber #ffb347.
- Favicon: orange `t` followed by the two dots on its baseline (`t··`), dark #16171b rounded tile. Static.
- Tagline (plain text, no dot — owner removed it 2026-12-03):
  "Tech news with a pulse. / What's hot rises to the top. What's not fades away."

## Page
- Dark theme: ink #0d0e11, panels #14161b/#1b1e25, rules #262a33, paper text #efe9dd,
  accents hot #ff6a3d, amber #ffb347, cool #6fd3c1, violet #b9a8ff.
- Fonts: Fraunces (headlines), Inter (body), JetBrains Mono (meta/numbers), Space Grotesk (logo).
- LIVE strip: the 8 newest headlines scroll slowly right-to-left (~35 px/s, 16s per item, rendered twice
  for a seamless loop); hovering/focusing ANYWHERE on the strip pauses it; static with prefers-reduced-motion.
- The word LIVE has no dot; a soft, slightly tilted (110deg) light sweeps across its letters left-to-right
  only, then rests: 6s loop, sweep in the first 45% (owner found a faster 1.9s sweep too distracting).
  Background-clip text gradient, `--scan` colour per theme; static with reduced motion.
- Sections: LIVE ticker strip → masthead (logo, tagline, stats) → topic nav →
  "Biggest story right now" card (headline, description, source, coverage count + pulse bar chart,
  outlet chips) → "Also big" ranked list (number, source badge letter, age, topic chip, headline,
  description, outlet count + heat dots) → right rail "Just in" timeline + "Heating up today".
- Must work at phone width (no horizontal scroll), see the media queries in mockup-2.html.

## Light / dark theme
- Default follows the visitor's system setting (`prefers-color-scheme`); the site is dark when unknown.
- A toggle at the end of the topic nav cycles **Auto → Light → Dark**; the choice is saved in
  `localStorage` ("theme") and applied by a tiny inline script in `<head>` before first paint (no flash).
- Light palette (warm paper): ink #f6f2ea, panels #fffdf8/#f1ebe0, rules #e2dacb, text #1a1b1f/#45423b/#6b665c,
  accents darkened for contrast: hot #d4451a, amber #b86e05, cool #0f7f71, violet #6a52d4, green #3d8a2e.
- All colours are CSS variables in the engine's `static/style.css` (`:root` = dark, light in the media query and
  `[data-theme="light"]`). Never hard-code a colour in a rule; add a variable to both palettes.
- Known gap: on phones the toggle sits at the end of the horizontally scrolling nav.

## Density (text size and spacing)
- A `− <level> +` control sits before the theme toggle and steps **Compact ← Comfortable → Big**.
  Comfortable is the default (the approved look, no attribute). Saved in `localStorage` ("density"),
  applied as `data-density` on `<html>` by the same pre-paint `<head>` script (no flash).
- Compact: smaller type, tighter rows, row descriptions clamped to 1 line (lead: 3). Big: larger type, more air.
  Same fonts and colours in every level. Rules are the `:root[data-density=…]` blocks in `style.css`,
  with phone-specific values inside the 760px media query.
- On phones it shares the nav's known gap (owner accepted 2026-12-03).

## Headline rules
- Rewrite only clickbait (teasers, vague "this", "you won't believe", withheld subject).
- Rewrites must be MORE specific: name people, companies, products, numbers. 1–2 lines max.
- Description adds new facts (who said it, how much, what's next) — never restate the headline.
- When rewritten, show the original under it in grey italics with a small REWRITTEN tag.
  Unchanged headlines get no tag.
- No self-referential boxes ("how this works", page weight, % rewritten counters).
