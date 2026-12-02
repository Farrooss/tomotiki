# Design (approved by the owner, Dec 2026)

Reference files: `design/mockup-2.html` (the approved page, responsive), `design/mockup-2.png`,
`design/mockup-2-phone.png`. Logo explorations: `design/logos.html`, `design/logo-iterations/`.

## Logo — "Pulse v1, orange t, O1"
- Wordmark: lowercase `tomotiki`, Space Grotesk 700, letter-spacing -.04em, cream #efe9dd.
- First `t` orange #ff6a3d. Both i's are dotless `ı` with CSS dots (0.2em circles):
  first dot orange with a slow pulse ring (3.6s, respects prefers-reduced-motion), second amber #ffb347.
- Favicon: orange `t` followed by the two dots on its baseline (`t··`), dark #16171b rounded tile. Static.
- Tagline (with a small pulsing orange dot before it):
  "Tech news with a pulse. / What's hot rises to the top. What's not fades away."

## Page
- Dark theme: ink #0d0e11, panels #14161b/#1b1e25, rules #262a33, paper text #efe9dd,
  accents hot #ff6a3d, amber #ffb347, cool #6fd3c1, violet #b9a8ff.
- Fonts: Fraunces (headlines), Inter (body), JetBrains Mono (meta/numbers), Space Grotesk (logo).
- Sections: LIVE ticker strip → masthead (logo, tagline, stats) → topic nav →
  "Biggest story right now" card (headline, description, source, coverage count + pulse bar chart,
  outlet chips) → "Also big" ranked list (number, source badge letter, age, topic chip, headline,
  description, outlet count + heat dots) → right rail "Just in" timeline + "Heating up today".
- Must work at phone width (no horizontal scroll), see the media queries in mockup-2.html.

## Headline rules
- Rewrite only clickbait (teasers, vague "this", "you won't believe", withheld subject).
- Rewrites must be MORE specific: name people, companies, products, numbers. 1–2 lines max.
- Description adds new facts (who said it, how much, what's next) — never restate the headline.
- When rewritten, show the original under it in grey italics with a small REWRITTEN tag.
  Unchanged headlines get no tag.
- No self-referential boxes ("how this works", page weight, % rewritten counters).
