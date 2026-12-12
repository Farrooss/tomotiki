# Themes

A theme is the look of the site: colours, fonts and corner shapes, for a dark and a light mode.
Pick one in `config/site.yml`:

```yaml
theme: harbor
```

Every theme has a dark and a light mode. A first visit follows the visitor's system setting (or
the theme's own default, see `color_mode` below), and the Auto / Light / Dark switch in the menu
lets them choose. The browser remembers the choice and applies it before the page appears, so
the page never flashes the wrong colours.

## Try them on your own site

- **One theme, today's stories:** add `?theme=<name>` to your site's address, for example
  `https://news.example.com/?theme=teletext`. Only your browser sees it, nothing is saved, and
  links inside the site keep the preview while you click around. A small "Preview" tag shows in
  the corner. A preview opens in the theme's own colour mode unless you've picked one; add
  `&mode=light` or `&mode=dark` to force it. Press `]` and `[` to step to the next or previous
  theme without reloading.
- **All of them at once:** set `theme_gallery: true`. The next build adds `/themes/`, a page with a
  dark and a light swatch of every theme and a preview link for each. Search engines are asked
  not to index it, and it isn't in the sitemap.
- **In a terminal:** `uv run tomopress themes` lists them with their contrast.

## The themes

| Theme | Kind | Look |
|---|---|---|
| `pulse` | classic | Warm dark newsroom, orange and amber, serif headlines. The original tomotiki look and the default. |
| `dusk` | classic | Evening violet: plum dark, rose and lavender accents, display serif. |
| `paper` | classic | A printed broadsheet: cream paper, ink-black serif type, deep red accent. |
| `slate` | classic | Cool and crisp: blue-grey, sans-serif headlines, blue and teal accents. |
| `terminal` | classic | A calm green-on-black terminal: monospace everywhere, square corners. |
| `breaking` | news | Breaking-news red on crisp white, heavy sans headlines and a red live bar. |
| `dispatch` | news | Weekly-magazine red flag over clean white, serif headlines with a red pip on every section. |
| `ensign` | news | Broadsheet navy and sunshine yellow, slab-serif headlines, a navy masthead strip. |
| `gold` | news | Global-network gold on charcoal or warm white, sturdy sans that also reads well in Arabic. |
| `public` | news | Public-broadcaster calm: black and white, square blocks, one confident red. |
| `record` | news | Newspaper of record: black serif type on white, a centred masthead, quiet blue links. |
| `salmon` | news | Financial-paper salmon with claret and teal, display serif, figures in tidy columns. |
| `ticker` | news | Markets-desk black with amber and electric blue, tight grotesque type, big tabular figures. |
| `wire` | news | Wire-service clarity: orange on white, plain sans, timestamps first. |
| `clarity` | original | Built for easy reading: very high contrast, Atkinson Hyperlegible, bigger text, bold focus rings, no animation. |
| `dune` | original | Desert at golden hour: ochre and terracotta, a sculpted serif, sand-coloured light mode. |
| `forest` | original | Evergreen, moss and rust: slab headlines, field-notebook paper in light mode. |
| `harbor` | original | Sea glass and sand: deep harbour teal, a warm buoy orange, softly rounded cards. |
| `teletext` | moonshot | A news page from 1985: black screen, seven bright colours, blocky type, coloured section bars and page numbers (P101, P102 …). |
| `thermal` | moonshot | An infrared camera on the news: every story glows from cold blue to white-hot by how hard it is trending. |

The **news** themes nod to the colours and typography of a kind of outlet (cable news, public
broadcasters, newspapers of record, financial papers, wires). They use only open Google Fonts and
their own names; no logos, wordmarks or brand fonts are copied.

The two **moonshots** try something no news site does:

- `teletext` turns the front page into a teletext page: section names sit in coloured bars, every
  story gets a page number, and the type is blocky. It still passes every contrast check.
- `thermal` uses `--heat`, a number from 0 to 1 that the build sets on every story (its score next
  to the top story's). The theme mixes a cold and a hot colour by that amount, so rank numbers,
  a glowing edge and the outlet count show each story's temperature. Any theme can use `--heat`.

## Change a theme's colours and fonts

Everything below goes in `config/site.yml` and works with any theme.

```yaml
theme: paper

# the two accent colours (each optional)
accent:
  hot: "#1f7a45"         # the biggest stories, dark mode
  warm: "#b8860b"        # rising stories, dark mode
  hot_light: "#14532d"   # the same in light mode
  warm_light: "#8a5a00"

# any colour of the theme, per mode (each optional; names in the table below)
palette:
  dark:
    ink: "#101418"
  light:
    paper: "#111111"

# a Google Fonts family per role (each optional)
fonts:
  headline: "Merriweather:wght@400;700"
  body: "Inter:wght@400;600"

# what a first visit sees: theme (the theme's own default), auto (system), light or dark
color_mode: theme
```

`uv run tomopress check` warns when your colours make text hard to read (below the WCAG AA
contrast the built-in themes all meet).

### Colour names

| Name | Used for |
|---|---|
| `ink` | page background |
| `ink2` | cards |
| `ink3` | the lead card's gradient |
| `rule` | lines and borders |
| `paper` | main text |
| `soft` | descriptions |
| `mute` | small print: times, labels |
| `hot` | the biggest stories, the kicker, hover underlines, focus ring |
| `warm` | rising stories, the second accent |
| `cool`, `violet`, `green` | topic chips |
| `strong` | headline on hover |
| `orig` | the original headline, when a headline was rewritten |
| `num_stroke`, `num_fill` | rank numbers (outlined, and filled on phones) |
| `on_accent` | text on an accent background |
| `tint`, `tint2` | faint fills |
| `strip` | the live strip at the top |
| `glow1`, `glow2` | background glows (`transparent` for none) |
| `scan` | the light that sweeps over LIVE |
| `focus` | keyboard focus ring (default: `hot`) |

Colours are `#rrggbb`, `#rgb`, `rgba(...)`, `color-mix(...)` or `transparent`; `hot` and `warm`
must be `#rrggbb`.

## Visitors choose (optional)

```yaml
theme_picker: [harbor, record, clarity]   # or true for every theme
```

adds a small "Look" menu next to the light/dark switch. The site's own theme is always first.
A visitor's choice is remembered in their browser only. `clarity` is a good one to offer: it is
made for people who find small or low-contrast text hard to read.

## Made for reading, in every theme

These come with every theme, so a new theme gets them for free:

- WCAG 2.2 AA contrast in both modes: 4.5:1 for text, 3:1 for accents, against the page and the
  cards. In light mode the rank numbers (`num_stroke`, `num_fill`) need 3:1 too, and the source
  letter badges always use dark letters (the dark mode's `on_accent`) at 4.5:1 on every badge
  colour. The tests fail if a theme falls below it.
- No flash of the wrong colours: the saved mode and look are applied in the page head, before
  anything is drawn. The browser bar (`theme-color`) follows the mode in use.
- A visible keyboard focus ring on every link and control (`--focus`).
- `prefers-contrast: more` firms up lines and secondary text; Windows high-contrast mode keeps
  borders and the chart visible; `prefers-reduced-motion` stops the ticker and the LIVE sweep.
- Balanced headline line breaks, no lonely last words in descriptions, figures that line up
  (tabular numbers).
- A print style: one clean column of headlines on white, with each link written out.
- Fonts load with `display=swap`, so text shows at once in a fallback font.

## Add a theme

A theme is one YAML file, `static/themes/<name>.yml`, and optionally a CSS file with the same
name for structural touches (a coloured bar, a centred masthead). Start from a copy of a theme
you like:

```yaml
# tomopress theme: harbor. Format: docs/THEMES.md
label: Harbor
kind: original               # classic, news, original or moonshot (groups the gallery)
description: Sea glass and sand ...
color_mode: auto             # optional: light or dark for a first visit
fonts:                       # Google Fonts css2 families
- "Literata:ital,opsz,wght@0,7..72,400;0,7..72,700"
- "Nunito Sans:wght@400;600;700"
stacks:                      # font-family per role
  headline: '"Literata",Georgia,serif'
  body: '"Nunito Sans",system-ui,sans-serif'
  mono: '"DM Mono",ui-monospace,monospace'
  brand: '"Literata",Georgia,serif'      # the wordmark
shape:                       # corner radii: cards, chips, pills (buttons, menu)
  card: 20px
  chip: 6px
  pill: 999px
favicon: {bg: "#0b2a30", ink: "#7fe0d3"}
dark:                        # every colour name from the table above
  ink: "#0a1d22"
  ...
light:
  ink: "#f4f0e6"
  ...
```

Names starting with `x_` are your theme's own colours: `x_bar: "#b30000"` becomes `--x-bar`, for
use in the theme's CSS. Keep colours in the YAML and layout in the CSS, so the contrast checks
see every colour.

Then run `uv run pytest tests/test_themes.py`: it checks the file, the contrast in both modes and
the generated stylesheet, and builds a site with it. The engine turns the YAML into `theme.css`
(and, for previews, `themes/<name>.css`); `pulse` needs none, because `style.css` is pulse.
