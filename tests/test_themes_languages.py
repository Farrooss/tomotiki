"""Translations (tomopress/locales/). Themes: tests/test_themes.py."""

from __future__ import annotations

import string
from datetime import datetime, timezone

import pytest
import yaml

from tomopress import build, config
from tests.conftest import use_config
from tests.test_build import load_fixture_articles, load_fixture_stories

NOW = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)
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
