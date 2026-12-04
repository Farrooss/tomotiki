"""Built-in themes (tomopress/themes.py + static/themes/) and translations (tomopress/locales/)."""

from __future__ import annotations

import re
import string
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from tomopress import brand, build, config, themes
from tests.conftest import use_config
from tests.test_build import load_fixture_articles, load_fixture_stories

NOW = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)
STATIC = Path(build.STATIC)
SITE = "name: Test\nsubject: testing\n"


def _fields(text: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(text) if f}


# ---------------------------------------------------------------- languages

LOCALE_FILES = sorted(config.LOCALES.glob("*.yml"))


def test_some_languages_are_built_in():
    assert {"de", "fr", "es", "it", "pt", "nl", "pl", "sv"} <= set(config.builtin_languages())


@pytest.mark.parametrize("path", LOCALE_FILES, ids=lambda p: p.stem)
def test_locale_pack_is_complete(path):
    pack = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert pack["name"] and isinstance(pack.get("thousands", ","), str)
    labels = pack["labels"]
    assert set(labels) == set(config.DEFAULT_LABELS), "every label translated, no unknown keys"
    for key, text in labels.items():
        assert isinstance(text, str) and text.strip(), key
        assert _fields(text) == _fields(config.DEFAULT_LABELS[key]), f"{path.stem}.{key} placeholders"
    # the pack also passes the same check as labels written in site.yml
    config.SiteConfig(name="x", subject="y", labels=labels)


def test_language_picks_pack_and_site_labels_win(monkeypatch, tmp_path):
    use_config(monkeypatch, tmp_path / "c", SITE + "language: pt-BR\nlabels:\n  top: Manchetes\n")
    site = config.load().site
    L = site.all_labels
    assert L["latest"] == "Últimas"          # pt-BR falls back to pt.yml
    assert L["top"] == "Manchetes"           # site.yml wins
    assert site.thousands_sep == "."


def test_unknown_language_is_english(monkeypatch, tmp_path):
    use_config(monkeypatch, tmp_path / "c", SITE + "language: fi\n")
    site = config.load().site
    assert site.all_labels == config.DEFAULT_LABELS and site.thousands_sep == ","


def test_french_site_builds_translated(monkeypatch, tmp_path):
    use_config(monkeypatch, tmp_path / "c", SITE + "language: fr\n")
    out = tmp_path / "site"
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert '<html lang="fr" dir="ltr">' in html
    assert "À la une" in html and "Dernières" in html and "Top</a>" not in html
    assert (out / "latest" / "index.html").read_text(encoding="utf-8").count("Dernières") >= 1


def test_thousands_separator(monkeypatch, tmp_path):
    use_config(monkeypatch, tmp_path / "c", SITE + "language: de\n")
    env = build._env()
    sep = config.load().site.thousands_sep
    env.filters["thousands"] = lambda n: f"{n:,}".replace(",", sep)
    assert env.from_string("{{ 1234567 | thousands }}").render() == "1.234.567"


# ---------------------------------------------------------------- themes

def test_every_theme_has_its_css():
    assert themes.DEFAULT_THEME in themes.THEMES
    for t in themes.THEMES.values():
        css = STATIC / "themes" / f"{t.name}.css"
        assert css.is_file() == t.extra_css, t.name
        for colour in (*t.accent.values(), t.ink_dark, t.ink_light, t.favicon_bg, t.favicon_ink):
            assert re.fullmatch(r"#[0-9a-f]{6}", colour), (t.name, colour)
        assert t.fonts_url.startswith("https://fonts.googleapis.com/css2?family=")


@pytest.mark.parametrize("name", [n for n, t in themes.THEMES.items() if t.extra_css])
def test_theme_css_overrides_both_modes(name):
    css = (STATIC / "themes" / f"{name}.css").read_text()
    assert css.count("{") == css.count("}")
    # dark default, system light and the toggle's light all set the page colours
    assert ":root{" in css and 'prefers-color-scheme: light' in css and ':root[data-theme="light"]' in css
    assert css.count("--ink:") == 3
    # accents belong to site.yml / themes.py (brand.accent_css), never to a theme's CSS
    assert "--hot:" not in css and "--hot2:" not in css


def test_unknown_theme_is_a_clear_error(monkeypatch, tmp_path):
    use_config(monkeypatch, tmp_path / "c", SITE + "theme: neon\n")
    with pytest.raises(config.ConfigError, match="pulse, paper"):
        config.load()


def test_theme_accent_and_partial_override(monkeypatch, tmp_path):
    use_config(monkeypatch, tmp_path / "c", SITE + 'theme: slate\naccent:\n  hot: "#123456"\n')
    site = config.load().site
    assert site.colours.hot == "#123456"                         # from site.yml
    assert site.colours.warm == themes.THEMES["slate"].accent["warm"]   # from the theme
    assert "--hot:#123456" in brand.accent_css(site)


def test_default_theme_keeps_the_original_look(monkeypatch, tmp_path):
    use_config(monkeypatch, tmp_path / "c", SITE)
    site = config.load().site
    assert site.theme == "pulse" and site.colours == config.Accent()
    out = tmp_path / "site"
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "theme.css" not in html and not (out / "theme.css").exists()
    assert "family=Fraunces" in html and 'content="#0d0e11"' in html


@pytest.mark.parametrize("name", [n for n, t in themes.THEMES.items() if t.extra_css])
def test_theme_builds(monkeypatch, tmp_path, name):
    use_config(monkeypatch, tmp_path / "c", SITE + f"theme: {name}\n")
    t = themes.THEMES[name]
    out = tmp_path / "site"
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert re.search(r'href="\./theme\.css\?v=[0-9a-f]{8}"', html)
    assert (out / "theme.css").read_text() == (STATIC / "themes" / f"{name}.css").read_text()
    assert f'content="{t.ink_dark}"' in html and t.fonts_url.replace("&", "&amp;") in html
    assert t.favicon_bg in (out / "favicon.svg").read_text()
    # back to the default theme: the old theme.css is removed
    use_config(monkeypatch, tmp_path / "c", SITE)
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW)
    assert not (out / "theme.css").exists()
