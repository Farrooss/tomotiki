"""SEO basics: descriptions, structured data, sitemap, robots.txt, 404 page, feed self-link."""

from __future__ import annotations

import json
import re
from xml.etree import ElementTree as ET

from tomopress import build
from tests.conftest import use_config
from tests.test_build import NOW, load_fixture_articles, load_fixture_stories

BASE = "https://news.example.com/"


def _build(tmp_path):
    out = tmp_path / "site"
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW, base_url=BASE)
    return out


def _jsonld(html: str) -> list[dict]:
    return [json.loads(m) for m in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)]


def test_sitemap_lists_every_page(tmp_path):
    out = _build(tmp_path)
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = [e.text for e in ET.parse(out / "sitemap.xml").getroot().findall("s:url/s:loc", ns)]
    assert locs[:2] == [BASE, BASE + "latest/"]
    pages = sorted(p.parent.relative_to(out).as_posix() for p in out.rglob("index.html"))
    assert sorted(l.removeprefix(BASE).rstrip("/") or "." for l in locs) == pages
    assert "404" not in " ".join(locs)


def test_robots_points_to_sitemap(tmp_path):
    robots = (_build(tmp_path) / "robots.txt").read_text()
    assert "Allow: /" in robots and f"Sitemap: {BASE}sitemap.xml" in robots


def test_head_meta(tmp_path):
    out = _build(tmp_path)
    home = (out / "index.html").read_text()
    latest = (out / "latest" / "index.html").read_text()
    assert 'property="og:locale" content="en_US"' in home
    assert 'name="twitter:title"' in home and 'name="twitter:description"' in home
    assert 'rel="sitemap"' in home
    desc = re.search(r'<meta name="description" content="([^"]*)"', latest).group(1)
    assert desc.startswith("Latest · ") and len(desc) <= build.DESCRIPTION_MAX


def test_structured_data(tmp_path):
    out = _build(tmp_path)
    home = _jsonld((out / "index.html").read_text())
    assert [b["@type"] for b in home] == ["WebSite", "CollectionPage"]
    items = home[1]["mainEntity"]["itemListElement"]
    top = build.ranked(load_fixture_stories())
    assert len(items) == build.JSONLD_ITEMS and items[0]["url"] == top[0].url
    ai = _jsonld((out / "ai" / "index.html").read_text())
    assert [b["@type"] for b in ai] == ["CollectionPage"] and ai[0]["url"] == BASE + "ai/"


def test_jsonld_cannot_break_out_of_script(tmp_path):
    stories = load_fixture_stories()
    stories[0].headline = "</script><script>alert(1)</script>"
    out = tmp_path / "site"
    build.build(stories, load_fixture_articles(), out, NOW, base_url=BASE)
    head = (out / "index.html").read_text().split("</head>")[0]
    assert "<script>alert(1)" not in head


def test_404_page(tmp_path):
    html = (_build(tmp_path) / "404.html").read_text()
    assert '<meta name="robots" content="noindex">' in html and 'rel="canonical"' not in html
    assert "Page not found" in html and f'href="{BASE}"' in html and f'href="{BASE}latest/"' in html
    assert 'class="nf-face"' in html and 'class="word logo nf-logo"' in html


def test_404_translated(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "c", "name: T\nsubject: s\nlanguage: de\n")
    out = tmp_path / "site"
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW, base_url=BASE)
    assert "Seite nicht gefunden" in (out / "404.html").read_text()
    assert 'content="de_DE"' in (out / "index.html").read_text()


def test_feed_self_link(tmp_path):
    root = ET.parse(_build(tmp_path) / "feed.xml").getroot()
    link = root.find("channel/{http://www.w3.org/2005/Atom}link")
    assert link is not None and link.get("href") == BASE + "feed.xml" and link.get("rel") == "self"


def test_helpers():
    assert build.og_locale("pt-BR") == "pt_BR" and build.og_locale("sv") == "sv_SE"
    assert build.og_locale("xx") == "xx_XX"
    long = "word " * 60
    cut = build.short_description(long)
    assert len(cut) <= build.DESCRIPTION_MAX and cut.endswith("…")


def test_site_verification(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "c", "name: T\nsubject: s\n"
               "google_site_verification: '<meta name=\"google-site-verification\" content=\"abc_DEF-123456\" />'\n"
               "bing_site_verification: 0123456789ABCDEF\n")
    out = tmp_path / "site"
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW, base_url=BASE)
    home = (out / "index.html").read_text()
    assert '<meta name="google-site-verification" content="abc_DEF-123456">' in home
    assert '<meta name="msvalidate.01" content="0123456789ABCDEF">' in home
    assert "google-site-verification" not in (out / "latest" / "index.html").read_text()


def test_bad_verification_code(tmp_path, monkeypatch):
    import pytest
    from tomopress import config
    use_config(monkeypatch, tmp_path / "c", "name: T\nsubject: s\ngoogle_site_verification: 'a b\"<x>'\n")
    with pytest.raises(config.ConfigError, match="verification"):
        config.load()
