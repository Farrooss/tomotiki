"""Offline tests for the build stage (tomotiki/build.py + templates/ + static/)."""

from __future__ import annotations

import re
import shutil
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from pydantic import TypeAdapter

from tomotiki import build, store
from tomotiki.models import Article, Story

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)


def load_fixture_stories() -> list[Story]:
    return TypeAdapter(list[Story]).validate_json((FIXTURES / "stories_sample.json").read_bytes())


def load_fixture_articles() -> list[Article]:
    return TypeAdapter(list[Article]).validate_json((FIXTURES / "articles_build.json").read_bytes())


@pytest.fixture
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ROOT", tmp_path)
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    monkeypatch.setattr(store, "SITE", tmp_path / "site")
    return tmp_path


@pytest.fixture
def site(tmp_path) -> Path:
    out = tmp_path / "site"
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW)
    return out


def story(**kw) -> Story:
    base = dict(id="s1", article_ids=["a1"], lead_article_id="a1", url="https://example.com/a",
                source_name="Example", first_reported_by="Example", original_headline="Plain headline",
                headline="Plain headline", outlets=["Example"], outlet_count=1, topics=["ai"],
                score=1.0, first_seen=NOW - timedelta(minutes=30), last_updated=NOW - timedelta(minutes=5),
                pulse=[0, 0, 0, 0, 0, 0, 1, 1])
    base.update(kw)
    return Story(**base)


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("link", "script", "img") or tag == "a":
            for k in ("href", "src"):
                if a.get(k):
                    self.refs.append(a[k])


def test_main_builds_from_store(tmp_store):
    stories, articles = load_fixture_stories(), load_fixture_articles()
    store.save_stories(stories)
    store.save_articles(articles)
    build.main()
    site = tmp_store / "site"
    for name in ("index.html", "latest/index.html", "feed.xml", "style.css", "favicon.svg"):
        assert (site / name).is_file(), name
    topics = {t for s in stories for t in s.topics}
    for t in topics:
        assert (site / build.topic_page(t) / "index.html").is_file(), t


def test_lead_and_rows(site):
    stories = build.ranked(load_fixture_stories())
    html = (site / "index.html").read_text()
    lead_html = html.split('class="lead"', 1)[1].split("</article>", 1)[0]
    assert stories[0].headline in lead_html
    assert "first to report" in lead_html            # Bloomberg was first
    assert ">14<" in lead_html                        # outlet count
    assert lead_html.count("<i style=\"height:") == 8  # pulse bars
    assert "+8" in lead_html                          # 13 other outlets: 5 chips + "+8"
    # "Also big" 02..15
    assert html.count('class="row"') == 14
    ranks = re.findall(r'class="num"[^>]*>(\d+)<', html)
    assert ranks[0] == "02" and ranks[-1] == "15" and "16" not in ranks
    # rail
    assert "Just in" in html and "Heating up today" in html
    assert html.count('class="ev') == 12
    # logo exactly as in the mock-up
    assert '<span class="lt">t</span>omot<span class="li hot pulse">ı</span>k<span class="li amb">ı</span>' in html
    assert "Tech news with a pulse." in html
    assert "Show original headlines" not in html


def test_rewritten_tag_only_for_rewritten(site):
    html = (site / "latest" / "index.html").read_text()
    rows = re.findall(r'<article class="row">(.*?)</article>', html, re.S)
    stories = {s.headline: s for s in load_fixture_stories()}
    assert len(rows) == len(stories)
    seen_rw = seen_plain = 0
    for r in rows:
        headline = re.search(r"<h2><a [^>]*>(.*?)</a></h2>", r).group(1)
        s = next(v for k, v in stories.items() if k.replace("&", "&amp;") == headline)
        if s.rewritten:
            seen_rw += 1
            assert 'class="rw"' in r and s.original_headline in r
        else:
            seen_plain += 1
            assert 'class="rw"' not in r and 'class="orig"' not in r
    assert seen_rw and seen_plain


def test_escaping(tmp_path):
    evil = story(headline='<script>alert("x")</script> & co', original_headline="<b>bait</b>", rewritten=True,
                 description="1 < 2 & \"quotes\"", source_name="<Evil>", outlets=["<Evil>", "A&B"],
                 url='https://example.com/?a=1&b="2"', topics=["<x>"])
    out = tmp_path / "site"
    build.build([evil], [], out, NOW)
    for name in ("index.html", "latest/index.html"):
        html = (out / name).read_text()
        assert "<script>alert" not in html
        assert "&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt; &amp; co" in html
        assert "<b>bait</b>" not in html and "&lt;b&gt;bait&lt;/b&gt;" in html
        assert "<Evil>" not in html
        assert 'href="https://example.com/?a=1&amp;b=&#34;2&#34;"' in html
    ET.parse(out / "feed.xml")  # feed escapes too


def test_empty_state(tmp_path):
    out = tmp_path / "site"
    build.build([], [], out, NOW)
    for name in ("index.html", "latest/index.html"):
        html = (out / name).read_text()
        assert "Warming up" in html and "next update" in html
    root = ET.parse(out / "feed.xml").getroot()
    assert root.find("channel/item") is None


def test_feed(site):
    stories = build.ranked(load_fixture_stories())
    root = ET.parse(site / "feed.xml").getroot()
    assert root.tag == "rss" and root.get("version") == "2.0"
    items = root.findall("channel/item")
    assert len(items) == min(30, len(stories))
    first = items[0]
    assert first.findtext("title") == stories[0].headline
    assert first.findtext("link") == stories[0].url
    assert first.findtext("guid") == stories[0].id
    assert first.findtext("description") == stories[0].description
    assert first.findtext("pubDate").endswith("GMT")


def test_relative_asset_paths(site):
    pages = list(site.rglob("index.html"))
    assert len(pages) > 3
    for page in pages:
        p = _Links()
        p.feed(page.read_text())
        for ref in p.refs:
            if ref.startswith(("https://", "http://", "#")):
                continue
            assert not ref.startswith("/"), f"{page}: absolute path {ref}"
            assert ".html" not in ref, f"{page}: non-clean URL {ref}"
            target = (page.parent / ref.split("?")[0]).resolve()
            assert target.exists(), f"{page}: broken link {ref}"
            assert site.resolve() in [target, *target.parents], f"{page}: link escapes site {ref}"
    html = (site / "index.html").read_text()
    assert 'href="./style.css?v=' in html and 'href="./favicon.svg?v=' in html and 'href="./feed.xml"' in html
    sub = (site / "latest" / "index.html").read_text()
    assert 'href="../style.css?v=' in sub and 'href="../ai/"' in sub


def test_base_url_and_meta(tmp_path, monkeypatch):
    out = tmp_path / "site"
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW, base_url="https://tomotiki.com")
    html = (out / "index.html").read_text()
    assert '<link rel="canonical" href="https://tomotiki.com/">' in html
    assert 'property="og:title"' in html and 'name="theme-color"' in html
    assert '<link rel="canonical" href="https://tomotiki.com/latest/">' in (out / "latest" / "index.html").read_text()


def test_topic_page_ranked(site):
    stories = [s for s in build.ranked(load_fixture_stories()) if "ai" in s.topics]
    html = (site / "ai" / "index.html").read_text()
    positions = [html.index(s.headline.replace("&", "&amp;")) for s in stories]
    assert positions == sorted(positions)
    assert 'aria-current="page">AI<' in html


def test_ages_and_helpers():
    assert build.fmt_age(NOW - timedelta(minutes=6), NOW) == "6 min"
    assert build.fmt_age(NOW - timedelta(minutes=6), NOW, "short") == "6m"
    assert build.fmt_age(NOW - timedelta(hours=2, minutes=5), NOW, "ago") == "2h ago"
    assert build.fmt_age(NOW, NOW, "ago") == "just now"
    assert build.fmt_age(NOW - timedelta(days=3), NOW) == "3d"
    assert build.heat_dots(9) == ["f", "f", "f", "w", "", ""]
    assert build.heat_dots(40) == ["f"] * 6
    assert build.pulse_bars([0, 5, 10]) == [4, 50, 100]
    assert build.topic_label("opensource") == "Open source"
    assert build.topic_page("index") == "topic-index/"


def test_static_copied(site):
    assert (site / "style.css").read_text() == (build.STATIC / "style.css").read_text()
    ET.parse(site / "favicon.svg")
    shutil.rmtree(site)


def test_lead_outlet_chips_link_to_each_outlets_article(site):
    html = (site / "index.html").read_text()
    box = re.search(r'<div class="outlets">.*?</div>\s*</div>', html, re.S).group(0)
    links = re.findall(r'<a href="(https?://[^"]+)"[^>]*>([^<]+)</a>', box)
    assert links, "outlet chips should be links"
    assert len({u for u, _ in links}) == len(links)  # each outlet points to its own article
    if "<summary" in box:  # the "+N" chip expands to the remaining outlets, also linked
        assert re.search(r"<details class=\"more\">.*<a href=", box, re.S)


def test_density_control_present(tmp_path):
    """The compact/comfortable/big control and its pre-paint script ship in every page."""
    from pathlib import Path
    base = (Path(__file__).resolve().parent.parent / "templates" / "base.html").read_text()
    assert 'class="density"' in base and 'localStorage.getItem("density")' in base
    css = (Path(__file__).resolve().parent.parent / "static" / "style.css").read_text()
    assert ':root[data-density="compact"]' in css and ':root[data-density="big"]' in css
