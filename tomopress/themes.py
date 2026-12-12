"""Built-in looks, chosen with `theme:` in config/site.yml.

Every theme is data: `static/themes/<name>.yml` holds its design tokens (colours for the dark and
the light mode, font stacks, corner shapes, favicon colours) and an optional
`static/themes/<name>.css` adds structural touches (a red masthead bar, a centred wordmark...).
The engine turns the tokens into CSS custom properties (`render_css`), so a new theme is a small
YAML file, never a copy of style.css. docs/THEMES.md explains the format.

`pulse` is the original tomotiki look. style.css carries its tokens as the base, so a pulse site
with no colour changes in site.yml needs no theme.css at all and looks exactly as before.

Owners change a theme from config/site.yml only: `accent:` (the two accent colours),
`palette:` (any token, per mode) and `fonts:` (font stacks and Google Fonts families).
Every built-in theme passes WCAG 2.2 AA contrast (`contrast_report`, tests/test_themes.py) and
`tomopress check` warns when an owner's colours fall below it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_THEME = "pulse"
THEME_DIR = Path(__file__).resolve().parent.parent / "static" / "themes"

KINDS = {
    "classic": "The original tomopress looks",
    "news": "Inspired by the colours and type of big news sites",
    "original": "Original looks",
    "scifi": "Inspired by science fiction: the colours and mood of famous screen worlds",
    "moonshot": "Moonshots: unusual ideas, still calm and readable",
}

# token name in YAML (and in site.yml `palette:`) -> CSS custom property
TOKENS: dict[str, str] = {
    "ink": "--ink",            # page background
    "ink2": "--ink2",          # cards
    "ink3": "--ink3",          # lead card gradient
    "rule": "--rule",          # lines and borders
    "paper": "--paper",        # main text
    "soft": "--soft",          # secondary text (descriptions)
    "mute": "--mute",          # small print (times, labels)
    "hot": "--hot",            # biggest stories, hover underlines, kicker, focus ring
    "warm": "--hot2",          # rising stories, second accent
    "cool": "--cool",          # topic chip colours ...
    "violet": "--violet",
    "green": "--green",
    "strong": "--strong",      # headline hover
    "orig": "--orig",          # original (pre-rewrite) headline
    "num_stroke": "--num-stroke",  # outlined rank numbers
    "num_fill": "--num-fill",      # rank numbers on phones
    "on_accent": "--on-accent",    # text on an accent background
    "tint": "--tint",          # faint fills
    "tint2": "--tint2",
    "strip": "--strip",        # the LIVE strip background
    "glow1": "--glow1",        # background glows (transparent for flat themes)
    "glow2": "--glow2",
    "scan": "--scan",          # the light sweeping over LIVE
    "focus": "--focus",        # keyboard focus ring (default: hot)
}
TEXT_TOKENS = ("paper", "soft", "mute")
ACCENT_TOKENS = ("hot", "warm", "cool", "violet", "green")
# Rank numbers (outlined on wide screens, filled on phones): large bold figures, so 3:1 in light mode.
# Dark mode keeps them deliberately quiet, as in tomotiki's original design.
NUMBER_TOKENS = ("num_stroke", "num_fill")
# Source letter badges: dark letters on the dark-mode accents plus these fixed colours, in both modes.
BADGE_INK = "#0d0e11"
BADGE_FIXED = ("#b9a8ff", "#6fd3c1", "#efe9dd", "#9edc8c")
REQUIRED = ("ink", "ink2", "ink3", "rule", "paper", "soft", "mute", "hot", "warm")
FONT_ROLES = {"headline": "--serif", "body": "--sans", "mono": "--mono", "brand": "--brand"}  # role -> CSS variable
SHAPES = {"card": "--r-card", "chip": "--r-chip", "pill": "--r-pill"}

COLOUR_RE = re.compile(r"#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3}|(rgba?|hsla?|color-mix|oklch)\([^;{}<>]*\)|transparent")
HEX_RE = re.compile(r"#[0-9a-fA-F]{6}")
EXTRA_RE = re.compile(r"x_[a-z0-9_]+")   # theme-specific extra tokens: x_cold -> --x-cold
STACK_RE = re.compile(r"[A-Za-z0-9 ,\"'\-]+")
SHAPE_RE = re.compile(r"\d+(\.\d+)?(px|em|rem)|0")
FAMILY_RE = re.compile(r"[A-Za-z0-9 ]+(:[a-z,]+@[0-9.;,]+)?")


class ThemeError(ValueError):
    pass


def check_colour(key: str, value) -> str:
    v = str(value).strip()
    if not COLOUR_RE.fullmatch(v):
        raise ThemeError(f"{key}: {value!r} is not a colour (use #rrggbb, rgba(...), color-mix(...) or transparent)")
    return v.lower() if v.startswith("#") else v


def check_stack(key: str, value) -> str:
    v = str(value).strip()
    if not STACK_RE.fullmatch(v):
        raise ThemeError(f"{key}: {value!r} is not a font list (names, quotes and commas only)")
    return v


def check_family(value) -> str:
    v = str(value).strip()
    if not FAMILY_RE.fullmatch(v):
        raise ThemeError(f"fonts: {value!r} is not a Google Fonts family like \"Merriweather:wght@400;700\"")
    return v


@dataclass(frozen=True)
class Theme:
    name: str
    label: str
    kind: str
    description: str
    dark: dict[str, str]
    light: dict[str, str]
    fonts: tuple[str, ...]                  # Google Fonts css2 families, e.g. "Inter:wght@400;600"
    stacks: dict[str, str]                  # role -> CSS font-family stack
    shape: dict[str, str] = field(default_factory=dict)
    favicon_bg: str = "#16171b"
    favicon_ink: str = "#efe9dd"
    inspired_by: str = ""                   # news and scifi themes: what it nods to, never a name (docs only)
    color_mode: str = "auto"                # suggested default mode; site.yml color_mode wins
    extra_css: str = ""                     # static/themes/<name>.css

    # ---- the first theme API (brand.py, init.py, templates)
    @property
    def accent(self) -> dict[str, str]:
        return {"hot": self.dark["hot"], "warm": self.dark["warm"],
                "hot_light": self.light["hot"], "warm_light": self.light["warm"]}

    @property
    def ink_dark(self) -> str:
        return self.dark["ink"]

    @property
    def ink_light(self) -> str:
        return self.light["ink"]

    @property
    def favicon_font(self) -> str:
        return self.stacks.get("brand", "system-ui,sans-serif").replace('"', "").replace("'", "")

    @property
    def fonts_url(self) -> str:
        return fonts_url(self.fonts)

    @property
    def is_base(self) -> bool:
        """pulse: style.css already carries these tokens."""
        return self.name == DEFAULT_THEME


def fonts_url(families) -> str:
    if not families:
        return ""
    joined = "&".join("family=" + f.replace(" ", "+") for f in families)
    return f"https://fonts.googleapis.com/css2?{joined}&display=swap"


def check_modes(raw: dict, where: str, required: bool = True) -> dict[str, dict[str, str]]:
    modes = {}
    for mode in ("dark", "light"):
        m = raw.get(mode) or {}
        if not isinstance(m, dict):
            raise ThemeError(f"{where}{mode}: expected token: colour pairs")
        missing = [k for k in REQUIRED if k not in m] if required else []
        if missing:
            raise ThemeError(f"{where}{mode} is missing {missing}")
        out = {}
        for k, v in m.items():
            if k not in TOKENS and not EXTRA_RE.fullmatch(str(k)):
                raise ThemeError(f"{where}{mode}: unknown colour {k!r}; known: {', '.join(TOKENS)}")
            out[k] = check_colour(f"{where}{mode}.{k}", v)
        for k in ("hot", "warm"):
            if k in out and not HEX_RE.fullmatch(out[k]):
                raise ThemeError(f"{where}{mode}.{k} must be #rrggbb")
        modes[mode] = out
    return modes


def _load(path: Path) -> Theme:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    name = path.stem
    try:
        if not re.fullmatch(r"[a-z][a-z0-9-]*", name):
            raise ThemeError("theme file names are lower-case letters, digits and dashes")
        modes = check_modes(raw, "")
        kind = raw.get("kind", "original")
        if kind not in KINDS:
            raise ThemeError(f"kind must be one of {list(KINDS)}")
        stacks = raw.get("stacks") or {}
        unknown = set(stacks) - set(FONT_ROLES)
        if unknown:
            raise ThemeError(f"stacks: unknown role(s) {sorted(unknown)}; use {list(FONT_ROLES)}")
        shape = {k: str(v) for k, v in (raw.get("shape") or {}).items()}
        if set(shape) - set(SHAPES) or not all(SHAPE_RE.fullmatch(v) for v in shape.values()):
            raise ThemeError(f"shape: use {list(SHAPES)} with sizes like 4px")
        fav = raw.get("favicon") or {}
        mode = raw.get("color_mode", "auto")
        if mode not in ("auto", "light", "dark"):
            raise ThemeError("color_mode must be auto, light or dark")
        css_path = path.with_suffix(".css")
        return Theme(
            name=name, label=str(raw.get("label", name.title())), kind=kind,
            description=" ".join(str(raw.get("description", "")).split()),
            dark=modes["dark"], light=modes["light"],
            fonts=tuple(check_family(f) for f in raw.get("fonts") or ()),
            stacks={k: check_stack(f"stacks.{k}", v) for k, v in stacks.items()},
            shape=shape,
            favicon_bg=check_colour("favicon.bg", fav.get("bg", modes["dark"]["ink2"])),
            favicon_ink=check_colour("favicon.ink", fav.get("ink", modes["dark"]["paper"])),
            inspired_by=str(raw.get("inspired_by", "")), color_mode=mode,
            extra_css=css_path.read_text(encoding="utf-8") if css_path.is_file() else "",
        )
    except ThemeError as e:
        raise ThemeError(f"static/themes/{path.name}: {e}") from None


def load_all() -> dict[str, Theme]:
    found = [_load(p) for p in sorted(THEME_DIR.glob("*.yml"))]
    order = list(KINDS)
    found.sort(key=lambda t: (t.name != DEFAULT_THEME, order.index(t.kind), t.label.lower()))
    return {t.name: t for t in found}


THEMES: dict[str, Theme] = load_all()


def get(name: str) -> Theme:
    return THEMES[name]


# --------------------------------------------------------------------------- CSS


def _decl(tokens: dict[str, str]) -> str:
    return ";".join(f"{TOKENS.get(k) or ('--' + k.replace('_', '-'))}:{v}" for k, v in tokens.items())


def merged(theme: Theme, palette: dict | None = None, accent: dict[str, str] | None = None
           ) -> tuple[dict[str, str], dict[str, str]]:
    """The dark and light tokens in use: theme, then site.yml `palette:`, then site.yml `accent:`."""
    dark, light = dict(theme.dark), dict(theme.light)
    palette = palette or {}
    dark.update(palette.get("dark") or {})
    light.update(palette.get("light") or {})
    for k, v in (accent or {}).items():
        if k.endswith("_light"):
            light[k[:-6]] = v
        else:
            dark[k] = v
    return dark, light


def mode_css(dark: dict[str, str], light: dict[str, str], scope: str = ":root") -> str:
    """Tokens for both colour modes: dark is the base; light follows the system setting unless
    the visitor picked a mode with the toggle (data-theme on <html>). Source badges keep the
    dark-mode accents and the dark-mode on_accent letter colour in both modes."""
    badges = (f"--badge-hot:{dark['hot']};--badge-warm:{dark['warm']};--badge-ink:{dark.get('on_accent', BADGE_INK)}"
              if "hot" in dark and "warm" in dark else "")
    d = ";".join(x for x in (_decl(dark), badges) if x)
    lt = _decl(light)
    out = f"{scope}{{{d};color-scheme:dark}}\n" if d else ""
    if lt:
        out += (f"@media (prefers-color-scheme: light){{{scope}:not([data-theme=\"dark\"]){{{lt};color-scheme:light}}}}\n"
                f"{scope}[data-theme=\"light\"]{{{lt};color-scheme:light}}\n")
    return out


def type_css(stacks: dict[str, str], shape: dict[str, str] | None = None, scope: str = ":root") -> str:
    parts = [f"{var}:{stacks[role]}" for role, var in FONT_ROLES.items() if stacks.get(role)]
    parts += [f"{SHAPES[k]}:{v}" for k, v in (shape or {}).items()]
    return f"{scope}{{{';'.join(parts)}}}\n" if parts else ""


def render_css(theme: Theme, with_fonts_import: bool = False) -> str:
    """A theme's whole stylesheet: tokens for both modes, font stacks and shapes, then the
    theme's own structural CSS. with_fonts_import starts it with an @import of its fonts (the
    ?theme= preview files: the page head only links the site's own theme fonts)."""
    imp = ""
    if with_fonts_import and theme.fonts:
        imp = f'@import url("{fonts_url(theme.fonts)}");\n'
    head = f"/* tomopress theme \"{theme.name}\" ({theme.label}), generated from static/themes/{theme.name}.yml */\n"
    body = "" if theme.is_base else mode_css(theme.dark, theme.light) + type_css(theme.stacks, theme.shape)
    extra = theme.extra_css.strip()
    return imp + head + body + (extra + "\n" if extra else "")


def swatch_css(theme: Theme) -> str:
    """The theme's tokens scoped to .sw-<name> (dark) and .sw-<name>.lt (light), for the gallery."""
    sc = f".sw-{theme.name}"
    return (f"{sc}{{{_decl(theme.dark)};--badge-hot:{theme.dark['hot']};--badge-warm:{theme.dark['warm']};"
            + ";".join(f"{var}:{theme.stacks[r]}" for r, var in FONT_ROLES.items() if theme.stacks.get(r))
            + f"}}\n{sc}.lt{{{_decl(theme.light)}}}\n")


# --------------------------------------------------------------------------- contrast


def _rgb(hex_colour: str) -> tuple[float, float, float]:
    h = hex_colour.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def luminance(hex_colour: str) -> float:
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in _rgb(hex_colour))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# WCAG 2.2 AA: 4.5:1 for text (1.4.3), 3:1 for large or bold text and UI parts (1.4.11).
# Accents colour bold kickers, chips, hover underlines, rank dots and focus rings.
TEXT_MIN = 4.5
ACCENT_MIN = 3.0


@dataclass
class Check:
    mode: str
    fg: str
    bg: str
    ratio: float
    need: float

    @property
    def ok(self) -> bool:
        return self.ratio + 1e-9 >= self.need


def contrast_report(dark: dict[str, str], light: dict[str, str]) -> list[Check]:
    out = []
    for mode, t in (("dark", dark), ("light", light)):
        for bg in ("ink", "ink2"):
            if not HEX_RE.fullmatch(t.get(bg, "")):
                continue
            for fg in TEXT_TOKENS + ACCENT_TOKENS:
                if HEX_RE.fullmatch(t.get(fg, "")):
                    need = TEXT_MIN if fg in TEXT_TOKENS else ACCENT_MIN
                    out.append(Check(mode, fg, bg, contrast(t[fg], t[bg]), need))
            if mode == "light":
                for fg in NUMBER_TOKENS:
                    if HEX_RE.fullmatch(t.get(fg, "")):
                        out.append(Check(mode, fg, bg, contrast(t[fg], t[bg]), ACCENT_MIN))
    ink = dark.get("on_accent", BADGE_INK)
    if HEX_RE.fullmatch(ink):
        for key in ("hot", "warm"):
            if HEX_RE.fullmatch(dark.get(key, "")):
                out.append(Check("badge", "on_accent", key, contrast(ink, dark[key]), TEXT_MIN))
        for colour in BADGE_FIXED:
            out.append(Check("badge", "on_accent", colour, contrast(ink, colour), TEXT_MIN))
    return out


def problems(dark: dict[str, str], light: dict[str, str]) -> list[str]:
    return [f"{c.mode} mode: {c.fg} on {c.bg} is {c.ratio:.2f}:1 (needs {c.need:g}:1)"
            for c in contrast_report(dark, light) if not c.ok]


def weakest_text(theme: Theme) -> float:
    """The weakest text contrast in either mode (for listings)."""
    return min(c.ratio for c in contrast_report(theme.dark, theme.light) if c.fg in TEXT_TOKENS)
