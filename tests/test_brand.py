"""Branding generated from site.yml: favicon and accent colours."""

from __future__ import annotations

import re
from xml.etree import ElementTree as ET

from tomopress import brand, build
from tomopress.config import SiteConfig

SVG = "{http://www.w3.org/2000/svg}"


def site(name: str = "techpulse", **accent) -> SiteConfig:
    return SiteConfig(name=name, subject="x", accent=accent)


def test_favicon_letter_and_colours():
    svg = brand.favicon_svg(site("techpulse", hot="#e2231a", warm="#ffcc4d"))
    root = ET.fromstring(svg)
    text = root.find(f"{SVG}text")
    assert text.text == "T" and text.get("dominant-baseline") == "central"
    assert "#e2231a" in svg and "#ffcc4d" in svg


def test_favicon_wide_and_non_latin_letters():
    def size(name):
        return int(ET.fromstring(brand.favicon_svg(site(name))).find(f"{SVG}text").get("font-size"))
    assert size("Manchester United Daily") < size("techpulse")      # M must not touch the dot
    assert size("ニュース") < size("Radlerpost")
    ar = ET.fromstring(brand.favicon_svg(site("نبض التقنية"))).find(f"{SVG}text")
    assert ar.text == "ن"
    assert brand.favicon_svg(site("<&>x")).count("<text") == 1        # escaped
    ET.fromstring(brand.favicon_svg(site("<&>x")))


def test_accent_css_covers_badges_and_both_themes():
    css = brand.accent_css(site(hot="#3d8bff", warm="#7fd1ff", hot_light="#1f5fcc", warm_light="#2a7fa8"))
    assert "--hot:#3d8bff" in css and "--hot2:#7fd1ff" in css
    assert "--badge-hot:#3d8bff" in css and "--badge-warm:#7fd1ff" in css
    assert "--hot:#1f5fcc" in css and 'data-theme="light"' in css


def test_no_hard_coded_orange_outside_variables():
    """Every orange/amber in style.css must be a variable default, so an accent override recolours all of it."""
    css = (build.STATIC / "style.css").read_text()
    for colour in ("#ff6a3d", "#ffb347", "#d4451a", "#b86e05", "255,106,61", "255,179,71"):
        for m in re.finditer(re.escape(colour), css):
            line = css[css.rfind("\n", 0, m.start()) + 1: css.find("\n", m.start())]
            assert re.match(r"\s*--", line), f"hard-coded {colour}: {line.strip()}"
    # badges: the accent slots follow the site accent
    assert "var(--badge-hot)" in build.BADGE_COLOURS and "#ff6a3d" not in build.BADGE_COLOURS
