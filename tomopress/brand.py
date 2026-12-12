"""Site branding generated from config/site.yml: favicon, accent colours, wordmark.

No image files to edit: the favicon is the site name's first letter with an accent dot and
accent bar (the wordmark's look, without tomotiki's own logo), drawn in the theme's colours
and font (tomopress/themes.py), and the accent colours
override the CSS variables --hot, --hot2 and the --badge-* pair.
"""

from __future__ import annotations

import unicodedata
from html import escape

from .config import SiteConfig


def initial(name: str) -> str:
    for c in name:
        if c.isalnum():
            return c.upper() if not c.isupper() else c
    return "•"


def _is_wide(c: str) -> bool:
    return c in "MWmwŒÆ" or unicodedata.east_asian_width(c) in ("W", "F")


def favicon_svg(site: SiteConfig) -> str:
    """The wordmark in miniature: the initial in light ink, one accent dot, and the
    accent-to-warm bar the lead story card carries. Checked in Chromium at 16 and 32 px.

    Favicons can't load web fonts, so the letter uses a system sans stack, centred on its
    middle (dominant-baseline: central) so Latin, Arabic and CJK initials all sit right.
    Wide letters get a smaller size so they never touch the dot."""
    a = site.colours
    t = site.theme_info
    ch = initial(site.name)
    size = 38 if _is_wide(ch) else 46
    # Arabic-script letters hang low on the central line; lift them a little
    y = 29 if unicodedata.name(ch, "").startswith("ARABIC") else 36
    letter = escape(ch)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <defs>
    <clipPath id="r"><rect width="64" height="64" rx="14"/></clipPath>
    <linearGradient id="g" x1="0" x2="1"><stop offset="0" stop-color="{a.hot}"/><stop offset="1" stop-color="{a.warm}"/></linearGradient>
  </defs>
  <g clip-path="url(#r)">
    <rect width="64" height="64" fill="{t.favicon_bg}"/>
    <rect width="64" height="6" fill="url(#g)"/>
  </g>
  <text x="28" y="{y}" text-anchor="middle" dominant-baseline="central" font-family="{escape(t.favicon_font)}" font-weight="700" font-size="{size}" fill="{t.favicon_ink}">{letter}</text>
  <circle cx="52" cy="50" r="6" fill="{a.hot}"/>
</svg>
"""


def accent_css(site: SiteConfig) -> str:
    """CSS that sets the accent colours for both colour modes (theme defaults + site.yml)."""
    a = site.colours
    # --badge-* (source letter badges, background glow) keep the bright accents in both themes;
    # everything else in style.css derives from --hot/--hot2 (chips, sparkline, LIVE sweep).
    dark = f"--hot:{a.hot};--hot2:{a.warm};--badge-hot:{a.hot};--badge-warm:{a.warm}"
    light = f"--hot:{a.hot_light};--hot2:{a.warm_light}"
    return (
        f":root{{{dark}}}"
        f"@media (prefers-color-scheme: light){{:root:not([data-theme=\"dark\"]){{{light}}}}}"
        f":root[data-theme=\"light\"]{{{light}}}"
    )


def owner_css(site: SiteConfig) -> str:
    """Only what config/site.yml changes on top of the theme: `palette:`, `accent:` and `fonts:`.
    Inlined in every page after theme.css (empty when site.yml changes nothing). The ?theme=
    preview and the visitor picker switch it off, so a previewed theme shows its own colours."""
    from . import themes

    d = dict(site.palette.get("dark") or {})
    lt = dict(site.palette.get("light") or {})
    for k, v in site.owner_accent.items():
        (lt if k.endswith("_light") else d)[k.removesuffix("_light")] = v
    full_dark, _ = site.tokens
    css = ""
    if d or lt:
        dark = themes._decl(d)
        if "hot" in d or "warm" in d or "on_accent" in d:   # source badges keep the dark accents in both modes
            badges = f"--badge-hot:{full_dark['hot']};--badge-warm:{full_dark['warm']};--badge-ink:{full_dark.get('on_accent', themes.BADGE_INK)}"
            dark = ";".join(x for x in (dark, badges) if x)
        if dark:
            css += f":root{{{dark}}}"
        if lt:
            light = themes._decl(lt)
            css += (f"@media (prefers-color-scheme: light){{:root:not([data-theme=\"dark\"]){{{light}}}}}"
                    f":root[data-theme=\"light\"]{{{light}}}")
    stacks = site.font_stacks
    roles = [r for r in themes.FONT_ROLES if r in site.fonts]
    if roles:
        css += ":root{" + ";".join(f"{themes.FONT_ROLES[r]}:{stacks[r]}" for r in roles) + "}"
    return css
