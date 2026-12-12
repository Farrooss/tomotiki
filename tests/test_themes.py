"""Themes: static/themes/<name>.yml (+ .css), tomopress/themes.py, and the site.yml theme options."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tomopress import brand, build, config, themes
from tests.conftest import use_config
from tests.test_build import load_fixture_articles, load_fixture_stories

NOW = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)
STATIC = Path(build.STATIC)
SITE = "name: Test\nsubject: testing\n"
ALL = list(themes.THEMES)
STYLED = [n for n, t in themes.THEMES.items() if not t.is_base]


def _build(monkeypatch, tmp_path, extra: str = "") -> Path:
    use_config(monkeypatch, tmp_path / "c", SITE + extra)
    out = tmp_path / "site"
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW)
    return out


# ---------------------------------------------------------------- the theme files

def test_the_catalogue():
    assert ALL[0] == themes.DEFAULT_THEME == "pulse"
    kinds = [t.kind for t in themes.THEMES.values()]
    assert kinds.count("news") >= 5 and kinds.count("moonshot") == 2 and kinds.count("original") >= 3
    assert kinds.count("scifi") >= 4
    # every YAML file is a theme, every CSS file belongs to one
    assert {p.stem for p in (STATIC / "themes").glob("*.yml")} == set(ALL)
    assert {p.stem for p in (STATIC / "themes").glob("*.css")} <= set(ALL)


@pytest.mark.parametrize("name", ALL)
def test_theme_is_complete(name):
    t = themes.THEMES[name]
    assert t.label and t.description and t.kind in themes.KINDS
    for mode in (t.dark, t.light):
        for key in themes.REQUIRED:
            assert key in mode, (name, key)
        for key in ("ink", "ink2", "paper", "soft", "mute", "hot", "warm"):
            assert re.fullmatch(r"#[0-9a-f]{6}", mode[key]), (name, key, mode[key])
    assert set(t.stacks) == set(themes.FONT_ROLES), name
    for colour in (t.favicon_bg, t.favicon_ink):
        assert re.fullmatch(r"#[0-9a-f]{6}", colour)
    assert t.fonts_url.startswith("https://fonts.googleapis.com/css2?family=") and t.fonts_url.endswith("display=swap")
    if t.kind in ("news", "scifi"):   # these nod to a kind of outlet or story, never name one
        assert t.inspired_by


@pytest.mark.parametrize("name", ALL)
def test_theme_meets_wcag_aa_contrast(name):
    """Text 4.5:1 and accents 3:1 against the page and the cards, in both modes."""
    t = themes.THEMES[name]
    assert themes.problems(t.dark, t.light) == []
    assert themes.weakest_text(t) >= themes.TEXT_MIN


def test_contrast_maths():
    assert themes.contrast("#000000", "#ffffff") == pytest.approx(21)
    assert themes.contrast("#777777", "#ffffff") == pytest.approx(4.48, abs=0.01)
    assert themes.problems({"ink": "#ffffff", "ink2": "#ffffff", "paper": "#999999"}, {}) == [
        "dark mode: paper on ink is 2.85:1 (needs 4.5:1)", "dark mode: paper on ink2 is 2.85:1 (needs 4.5:1)"]


def _block(css: str, start: str) -> dict[str, str]:
    body = css.split(start, 1)[1].split("}", 1)[0]
    return dict(re.findall(r"(--[a-z0-9-]+):\s*([^;]+?)\s*(?:;|$)", body))


def test_pulse_yml_matches_style_css():
    """pulse is style.css's own tokens: the YAML (used by previews and the gallery) must not drift."""
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    pulse = themes.THEMES["pulse"]
    dark = _block(css, ":root{")
    light = _block(css, ':root[data-theme="light"]{')
    for key, value in pulse.dark.items():
        assert dark[themes.TOKENS[key]] == value, key
    for key, value in pulse.light.items():
        assert light[themes.TOKENS[key]] == value, key
    for role, var in themes.FONT_ROLES.items():
        assert dark[var] == pulse.stacks[role]


@pytest.mark.parametrize("name", STYLED)
def test_generated_css_sets_both_modes(name):
    t = themes.THEMES[name]
    css = themes.render_css(t)
    assert css.count("{") == css.count("}")
    assert ":root{" in css and "prefers-color-scheme: light" in css and ':root[data-theme="light"]' in css
    assert css.count("--ink:") == 3 and css.count("--hot:") == 3
    assert f"--badge-hot:{t.dark['hot']}" in css
    if t.extra_css:
        assert css.rstrip().endswith(t.extra_css.strip())
    # theme CSS stays structural: colours live in the YAML, so they can be checked
    assert "--ink:" not in t.extra_css and "--paper:" not in t.extra_css


def test_pulse_needs_no_stylesheet():
    css = themes.render_css(themes.THEMES["pulse"])
    assert "--ink" not in css


def test_preview_css_imports_its_fonts():
    t = themes.THEMES["record"]
    assert themes.render_css(t, with_fonts_import=True).startswith(f'@import url("{t.fonts_url}");')


def test_bad_theme_file_is_a_clear_error(tmp_path):
    bad = tmp_path / "nosuchtheme.yml"
    bad.write_text("label: Neon\ndark: {ink: '#000000'}\nlight: {}\n")
    with pytest.raises(themes.ThemeError, match="nosuchtheme.yml: dark is missing"):
        themes._load(bad)
    good = (STATIC / "themes" / "slate.yml").read_text().replace('hot: "#', 'hot: "red #', 1)
    bad.write_text(good)
    with pytest.raises(themes.ThemeError, match="not a colour"):
        themes._load(bad)


# ---------------------------------------------------------------- site.yml

def test_unknown_theme_is_a_clear_error(monkeypatch, tmp_path):
    use_config(monkeypatch, tmp_path / "c", SITE + "theme: nosuchtheme\n")
    with pytest.raises(config.ConfigError, match="pulse, "):
        config.load()


def test_accent_overrides_part_of_a_theme(monkeypatch, tmp_path):
    use_config(monkeypatch, tmp_path / "c", SITE + 'theme: slate\naccent:\n  hot: "#123456"\n')
    site = config.load().site
    assert site.colours.hot == "#123456"
    assert site.colours.warm == themes.THEMES["slate"].accent["warm"]
    css = brand.owner_css(site)
    assert css.startswith(":root{--hot:#123456;--badge-hot:#123456;") and "prefers-color-scheme" not in css


def test_palette_and_fonts(monkeypatch, tmp_path):
    use_config(monkeypatch, tmp_path / "c", SITE + 'palette:\n  dark: {paper: "#fafafa"}\n  light: {ink: "#ffffff"}\n'
               'fonts:\n  headline: "Merriweather:wght@400;700"\n')
    site = config.load().site
    assert site.tokens[0]["paper"] == "#fafafa" and site.tokens[1]["ink"] == "#ffffff"
    css = brand.owner_css(site)
    assert ":root{--paper:#fafafa}" in css and ':root[data-theme="light"]{--ink:#ffffff}' in css
    assert '--serif:"Merriweather","Fraunces"' in css
    assert "family=Merriweather:wght@400;700" in themes.fonts_url(site.font_families)


@pytest.mark.parametrize("yml, match", [
    ('palette:\n  dark: {glow: "#000000"}\n', "unknown colour 'glow'"),
    ('palette:\n  dusk: {ink: "#000000"}\n', "palette takes dark: and light:"),
    ('palette:\n  dark: {ink: "url(x)"}\n', "not a colour"),
    ('fonts:\n  title: Inter\n', "fonts takes headline"),
    ('fonts:\n  body: "Inter; }"\n', "Google Fonts family"),
    ("theme_picker: [paper, nosuchtheme]\n", "unknown theme"),
])
def test_bad_theme_options(monkeypatch, tmp_path, yml, match):
    use_config(monkeypatch, tmp_path / "c", SITE + yml)
    with pytest.raises(config.ConfigError, match=re.escape(match)):
        config.load()


def test_contrast_warning_for_owner_colours(monkeypatch, tmp_path):
    use_config(monkeypatch, tmp_path / "c", SITE + 'palette:\n  light: {mute: "#bbbbbb"}\n')
    site = config.load().site
    assert any(p.startswith("light mode: mute on ink") for p in themes.problems(*site.tokens))


# ---------------------------------------------------------------- built pages

def test_default_theme_keeps_the_original_look(monkeypatch, tmp_path):
    out = _build(monkeypatch, tmp_path)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert 'href="./theme.css' not in html and not (out / "theme.css").exists()
    assert 'id="tp-owner"' not in html and "data-theme=" not in html.split(">", 2)[1]
    assert "family=Fraunces" in html and 'content="#0d0e11"' in html
    assert re.search(r'<article class="lead[^"]*" style="--heat:1(\.0)?"', html)


@pytest.mark.parametrize("name", STYLED)
def test_theme_builds(monkeypatch, tmp_path, name):
    t = themes.THEMES[name]
    out = _build(monkeypatch, tmp_path, f"theme: {name}\n")
    html = (out / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<link id="tp-theme" rel="stylesheet" href="\./theme\.css\?v=[0-9a-f]{8}">', html)
    assert (out / "theme.css").read_text() == themes.render_css(t)
    assert f'content="{t.ink_dark}"' in html and t.fonts_url.replace("&", "&amp;") in html
    assert t.favicon_bg in (out / "favicon.svg").read_text()
    if t.color_mode != "auto":
        assert f'<html lang="en" dir="ltr" data-theme="{t.color_mode}">' in html
    # back to the default theme: the old theme.css goes
    _build(monkeypatch, tmp_path)
    assert not (out / "theme.css").exists()


def test_color_mode_from_site_yml(monkeypatch, tmp_path):
    out = _build(monkeypatch, tmp_path, "theme: record\ncolor_mode: auto\n")
    assert '<html lang="en" dir="ltr">' in (out / "index.html").read_text()
    out = _build(monkeypatch, tmp_path, "color_mode: light\n")
    assert '<html lang="en" dir="ltr" data-theme="light">' in (out / "index.html").read_text()


def test_every_theme_is_built_for_previews(monkeypatch, tmp_path):
    out = _build(monkeypatch, tmp_path)
    (out / "themes" / "gone.css").write_text("old")
    _build(monkeypatch, tmp_path)
    assert {p.stem for p in (out / "themes").glob("*.css")} == set(ALL)
    html = (out / "index.html").read_text()
    assert '"themes/"' in html and '"breaking"' in html     # the ?theme= preview script knows them all
    assert not (out / "themes" / "index.html").exists()      # no gallery unless asked


def test_gallery(monkeypatch, tmp_path):
    out = _build(monkeypatch, tmp_path, "theme: harbor\ntheme_gallery: true\n")
    page = (out / "themes" / "index.html").read_text(encoding="utf-8")
    assert '<meta name="robots" content="noindex">' in page and 'rel="canonical"' not in page
    for t in themes.THEMES.values():
        assert f'href="../?theme={t.name}"' in page and f">{t.label}" in page and f".sw-{t.name}{{" in page
    assert page.count('class="tg-on"') == 1
    assert "themes/" not in (out / "sitemap.xml").read_text()
    _build(monkeypatch, tmp_path, "theme: harbor\n")
    assert not (out / "themes" / "index.html").exists()


def test_visitor_picker(monkeypatch, tmp_path):
    out = _build(monkeypatch, tmp_path, "theme: paper\ntheme_picker: [slate, paper, teletext]\n")
    html = (out / "index.html").read_text(encoding="utf-8")
    opts = re.findall(r'<option value="([a-z-]+)">', html)
    assert opts == ["paper", "slate", "teletext"]
    assert 'aria-label="Look of this site"' in html
    out = _build(monkeypatch, tmp_path)
    assert "<select" not in (out / "index.html").read_text()


def test_heat_runs_from_cold_to_hot():
    stories = load_fixture_stories()
    top = max(s.score for s in stories)
    values = [build.heat(s, top) for s in stories]
    assert max(values) == 1.0 and min(values) >= 0 and len(set(values)) > 3
    assert build.heat(stories[0], 0) == 0.0


def test_preview_steps_through_themes_with_their_modes(monkeypatch, tmp_path):
    out = _build(monkeypatch, tmp_path)
    html = (out / "index.html").read_text()
    assert "window.tomopressThemes" in html
    assert '"teletext":"dark"' in html.replace(" ", "") or '"teletext": "dark"' in html
    assert "e.key === ']'" in html and "history.replaceState" in html
    assert 'get("mode")' in html


def test_theme_css_only_uses_variables_that_exist():
    base = (Path(__file__).parent.parent / "static" / "style.css").read_text()
    defined = set(re.findall(r"(--[\w-]+)\s*:", base))
    for name, theme in themes.THEMES.items():
        css = themes.render_css(theme) or ""
        have = defined | set(re.findall(r"(--[\w-]+)\s*:", css))
        used = set(re.findall(r"var\((--[\w-]+)\s*\)", css))  # var(--x, fallback) is fine
        assert used <= have, f"{name}: {sorted(used - have)}"


def test_light_rank_numbers_and_badge_letters_are_checked():
    """Faint outlined rank numbers in light mode, and white letters on pale badges, fail the check."""
    ok = {"ink": "#ffffff", "ink2": "#ffffff", "paper": "#111111", "num_stroke": "#e0e0e0"}
    assert "light mode: num_stroke on ink is 1.32:1 (needs 3:1)" in themes.problems({}, ok)
    assert any(p.startswith("badge mode: on_accent on hot")
               for p in themes.problems({"hot": "#ff8a65", "warm": "#ffd54f", "on_accent": "#ffffff"}, {}))


def test_badges_use_their_own_dark_letter_colour():
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert "color:var(--badge-ink)" in css.split(".mono{", 1)[1].split("}", 1)[0]
    for name, t in themes.THEMES.items():
        if "hot" in t.dark and "warm" in t.dark:
            assert "--badge-ink:" in themes.mode_css(t.dark, t.light), name


def test_setup_offers_every_theme():
    """The Set up my site form lists every built-in theme, pulse first."""
    import yaml
    form = STATIC.parent / ".github" / "workflows" / "setup.yml"
    if not form.exists():   # sites made from the template drop the setup form after first use
        pytest.skip("no setup form in this repository")
    wf = yaml.safe_load(form.read_text())
    on = wf.get("on", wf.get(True))
    options = on["workflow_dispatch"]["inputs"]["theme"]["options"]
    assert options[0] == "pulse" and sorted(options) == sorted(ALL)


def test_scifi_themes_name_no_franchise():
    """Sci-fi looks borrow a mood, not a name: no film or series titles in what visitors see."""
    banned = ("star trek", "star wars", "terminator", "blade runner", "tron", "2001", "hal ", "lcars",
              "jedi", "sith", "skynet", "arrakis", "dune")
    for t in themes.THEMES.values():
        if t.kind != "scifi":
            continue
        text = " ".join((t.label, t.description, t.inspired_by)).lower()
        assert not any(b in text for b in banned), (t.name, text)
