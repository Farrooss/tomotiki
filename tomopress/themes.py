"""Built-in looks, chosen with `theme:` in config/site.yml.

A theme is a set of colours (dark and light, both kept: visitors can still switch), fonts and
a few shape tweaks. `pulse` is the original tomotiki look and needs no extra CSS; every other
theme has `static/themes/<name>.css`, which the build copies to the site as `theme.css` and
loads after `style.css`. Accent colours in site.yml still win over the theme's own.
"""

from __future__ import annotations

from dataclasses import dataclass, field

DEFAULT_THEME = "pulse"


@dataclass(frozen=True)
class Theme:
    name: str
    description: str
    # default accent colours (site.yml `accent:` overrides any of them)
    accent: dict[str, str]
    # Google Fonts css2 families, e.g. "Inter:wght@400;600"
    fonts: tuple[str, ...]
    # page background in each mode: <meta name="theme-color"> and the favicon tile
    ink_dark: str
    ink_light: str
    favicon_bg: str
    favicon_ink: str
    favicon_font: str
    extra_css: bool = field(default=True)  # has static/themes/<name>.css

    @property
    def fonts_url(self) -> str:
        families = "&".join("family=" + f.replace(" ", "+") for f in self.fonts)
        return f"https://fonts.googleapis.com/css2?{families}&display=swap"


THEMES: dict[str, Theme] = {
    "pulse": Theme(
        name="pulse",
        description="Warm dark newsroom, orange and amber, serif headlines (the original look).",
        accent={"hot": "#ff6a3d", "warm": "#ffb347", "hot_light": "#d4451a", "warm_light": "#b86e05"},
        fonts=("Fraunces:ital,opsz,wght@0,9..144,400;0,9..144,600;0,9..144,800;1,9..144,500;1,9..144,700",
               "Space Grotesk:wght@700", "Inter:wght@400;500;600", "JetBrains Mono:wght@400;600"),
        ink_dark="#0d0e11", ink_light="#f6f2ea",
        favicon_bg="#16171b", favicon_ink="#efe9dd",
        favicon_font="Space Grotesk,Inter,Segoe UI,Helvetica Neue,Arial,Noto Sans,system-ui,sans-serif",
        extra_css=False,
    ),
    "paper": Theme(
        name="paper",
        description="A printed broadsheet: cream paper, ink-black serif type, deep red accent.",
        accent={"hot": "#e0604f", "warm": "#d9a441", "hot_light": "#b3261e", "warm_light": "#8a5a00"},
        fonts=("Newsreader:ital,opsz,wght@0,6..72,400;0,6..72,600;0,6..72,800;1,6..72,500",
               "Source Sans 3:wght@400;500;600", "IBM Plex Mono:wght@400;600"),
        ink_dark="#1a1815", ink_light="#f4efe4",
        favicon_bg="#f4efe4", favicon_ink="#1b1a17",
        favicon_font="Newsreader,Georgia,Times New Roman,serif",
    ),
    "slate": Theme(
        name="slate",
        description="Cool and crisp: blue-grey, sans-serif headlines, blue and teal accents.",
        accent={"hot": "#5b9dff", "warm": "#39c5bb", "hot_light": "#1f63d6", "warm_light": "#0b7a71"},
        fonts=("Inter Tight:wght@600;700;800", "Inter:wght@400;500;600", "IBM Plex Mono:wght@400;600"),
        ink_dark="#0e1117", ink_light="#f5f7fa",
        favicon_bg="#161b22", favicon_ink="#e6edf3",
        favicon_font="Inter Tight,Inter,Segoe UI,Helvetica Neue,Arial,system-ui,sans-serif",
    ),
    "terminal": Theme(
        name="terminal",
        description="A calm green-on-black terminal: monospace everywhere, square corners.",
        accent={"hot": "#4ade80", "warm": "#facc15", "hot_light": "#15803d", "warm_light": "#8a5a00"},
        fonts=("JetBrains Mono:ital,wght@0,400;0,600;0,800;1,500",),
        ink_dark="#0a0f0b", ink_light="#f3f6ef",
        favicon_bg="#0a0f0b", favicon_ink="#d6f5d6",
        favicon_font="JetBrains Mono,ui-monospace,SFMono-Regular,Menlo,Consolas,monospace",
    ),
    "dusk": Theme(
        name="dusk",
        description="Evening violet: plum dark, rose and lavender accents, display serif.",
        accent={"hot": "#ff6b9d", "warm": "#b28dff", "hot_light": "#c2185b", "warm_light": "#6d4fc7"},
        fonts=("Playfair Display:ital,wght@0,400;0,600;0,800;1,500", "DM Sans:wght@400;500;600;700",
               "DM Mono:wght@400;500"),
        ink_dark="#120f1a", ink_light="#faf6fb",
        favicon_bg="#191524", favicon_ink="#ede8f5",
        favicon_font="Playfair Display,Georgia,serif",
    ),
}


def get(name: str) -> Theme:
    return THEMES[name]
