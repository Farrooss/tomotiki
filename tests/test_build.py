"""Offline tests for the build stage (tomopress/build.py + templates/ + static/)."""

from __future__ import annotations

import re
import shutil
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from pydantic import TypeAdapter

from tomopress import build, store
from tomopress.models import Article, Story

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
    # wordmark: the site name plus the pulse dot
    assert 'techpulse<span class="dot"></span>' in html
    assert "Tech news, ranked by how many outlets cover it." in html
    assert "Show original headlines" not in html


def test_rewritten_tag_only_for_rewritten(site):
    html = (site / "latest" / "index.html").read_text()
    rows = re.findall(r'<article class="row" style="--heat:[0-9.]+">(.*?)</article>', html, re.S)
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
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW, base_url="https://tomopress.com")
    html = (out / "index.html").read_text()
    assert '<link rel="canonical" href="https://tomopress.com/">' in html
    assert 'property="og:title"' in html and 'name="theme-color"' in html
    assert '<link rel="canonical" href="https://tomopress.com/latest/">' in (out / "latest" / "index.html").read_text()


def test_topic_page_ranked(site):
    stories = [s for s in build.ranked(load_fixture_stories()) if "ai" in s.topics]
    html = (site / "ai" / "index.html").read_text()
    html = html[html.index("<body"):]   # the head's structured data repeats headlines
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
    assert build.topic_label("open-source") == "Open source"
    assert build.topic_label("not-configured") == "Not configured"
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



def test_row_lists_the_other_outlets_as_links(site):
    html = (site / "index.html").read_text()
    rows = re.findall(r'<article class="row".*?</article>', html, re.S)
    multi = [r for r in rows if '<ul class="also"' in r]
    assert multi, "rows covered by several outlets should list the others"
    for r in multi:
        lead = re.search(r"<b>([^<]+)</b>", r).group(1)
        also = r.split('<ul class="also"', 1)[1]
        names = re.findall(r'<a href="https?://[^"]+"[^>]*>([^<]+)</a>', also)
        assert lead not in names                       # the lead outlet is already above the headline
        assert len(set(names)) == len(names)
        shown = also.split("<details", 1)[0]
        assert len(re.findall(r"<li><(?:a|span)", shown)) <= 3   # three, then "+N" opens the rest
    one = [r for r in rows if re.search(r'<div class="n">1</div>', r)]
    assert all('class="also"' not in r for r in one)

# ---------- theme for any niche, language and size ----------

from tests.conftest import use_config  # noqa: E402
from tomopress import config  # noqa: E402


def blog(i: int, src: str, title: str, minutes: int) -> Article:
    t = NOW - timedelta(minutes=minutes)
    return Article(id=f"b{i}", url=f"https://blog{i}.example.com/post", title=title, source_id=src.lower()[:3],
                   source_name=src, kind="blog", published=t, fetched=t)


def solo_stories(n: int = 6, topics: bool = False) -> list[Story]:
    return [story(id=f"s{i}", article_ids=[f"a{i}"], lead_article_id=f"a{i}", url=f"https://example.com/{i}",
                  headline=f"Single outlet headline {i}", topics=["ai"] if topics else [], score=10 - i,
                  source_name=f"Outlet {i % 3}", first_reported_by=f"Outlet {i % 3}", outlets=[f"Outlet {i % 3}"])
            for i in range(n)]


def test_blogs_card(tmp_path):
    arts = [blog(1, "Ana's Notes", "Why small sites win", 90), blog(2, "Bo Writes", "A week offline", 600),
            blog(3, "Ana's Notes", "An older post", 900)]
    out = tmp_path / "site"
    build.build(solo_stories(), arts, out, NOW)
    html = (out / "index.html").read_text()
    card = html.split('class="card blogs"', 1)[1].split("</section>", 1)[0]
    assert "From the bloggers" in card
    assert "Why small sites win" in card and 'href="https://blog1.example.com/post"' in card
    assert "A week offline" in card and "Bo Writes" in card
    assert "An older post" not in card               # newest post per blog only
    assert card.index("Why small sites win") < card.index("A week offline")
    assert "1h" in card                              # age
    # blogs never enter the ranking
    assert "Why small sites win" not in html.split("<aside", 1)[0]
    build.build(solo_stories(), [], out, NOW)
    assert "card blogs" not in (out / "index.html").read_text()


def test_rtl_dir(tmp_path, monkeypatch):
    build.build(solo_stories(), [], tmp_path / "en", NOW)
    assert '<html lang="en" dir="ltr">' in (tmp_path / "en" / "index.html").read_text()
    use_config(monkeypatch, tmp_path / "cfg", "name: نبض\nsubject: tech\nlanguage: ar\n")
    build.build(solo_stories(), [], tmp_path / "ar", NOW)
    html = (tmp_path / "ar" / "index.html").read_text()
    assert '<html lang="ar" dir="rtl">' in html
    assert build.text_dir("he") == build.text_dir("fa-IR") == build.text_dir("ur") == "rtl"
    assert build.text_dir("de") == build.text_dir("ja") == "ltr"


def test_long_name_class(tmp_path, monkeypatch):
    assert build.wordmark_class("techpulse") == "w-s"
    assert build.wordmark_class("Radlerpost Berlin") == "w-m"
    assert build.wordmark_class("Manchester United Daily") == "w-l"
    assert build.wordmark_class("The Very Long Name Of A Local Paper") == "w-xl"
    assert build.wordmark_class("東京テックニュース速報") == "w-l"   # wide characters count double
    use_config(monkeypatch, tmp_path / "cfg", "name: Manchester United Daily\nsubject: football\n")
    build.build(solo_stories(), [], tmp_path / "site", NOW)
    html = (tmp_path / "site" / "index.html").read_text()
    assert 'class="word logo w-l"' in html
    css = (build.STATIC / "style.css").read_text()
    assert ".word.logo.w-l" in css and ".word.logo.w-xl" in css


def test_small_niche_hides_noise(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "cfg", "name: Tiny\nsubject: a hobby\n")   # no topics.yml
    arts = [Article(id=f"a{i}", url=f"https://example.com/{i}", title=f"Single outlet headline {i}",
                    source_id="o", source_name="Outlet 0", published=NOW - timedelta(hours=i),
                    fetched=NOW - timedelta(hours=i)) for i in range(6)]
    out = tmp_path / "site"
    build.build(solo_stories(), arts, out, NOW)
    html = (out / "index.html").read_text()
    assert 'class="heat"' not in html and "outlet</div>" not in html   # no "1 outlet" + empty dots
    assert 'class="row solo"' in html
    lead = html.split('<article class="lead', 1)[1].split("</article>", 1)[0]
    assert "srcbox" in lead and "pulsebox" not in lead and 'class="spark"' not in lead
    assert "Reported by" in lead and "Read the story" in lead and "Outlet 0" in lead
    assert "Heating up today" not in html                               # no topics configured
    nav = html.split("<nav", 1)[1].split("</nav>", 1)[0]
    assert re.findall(r'<a href="[^"]*"[^>]*>([^<]+)</a>', nav) == ["Top", "Latest", "RSS"]
    assert "theme" in nav


def test_mixed_outlets_keep_heat(tmp_path):
    stories = solo_stories()
    stories[2] = stories[2].model_copy(update={"outlets": ["A", "B", "C"], "outlet_count": 3})
    out = tmp_path / "site"
    build.build(stories, [], out, NOW)
    html = (out / "index.html").read_text()
    assert 'class="heat"' in html and 'class="row solo"' not in html


def test_heating_needs_two_topics(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "cfg", "name: Tiny\nsubject: x\n",
               topics="- slug: ai\n  words: [robot]\n")
    arts = [Article(id=f"a{i}", url=f"https://example.com/{i}", title="Robot news", source_id="o",
                    source_name="O", published=NOW - timedelta(hours=1), fetched=NOW) for i in range(3)]
    build.build(solo_stories(topics=True), arts, tmp_path / "site", NOW)
    assert "Heating up today" not in (tmp_path / "site" / "index.html").read_text()


class _Text(HTMLParser):
    """Visible text plus aria-label/title attributes, skipping <script>/<style>."""

    def __init__(self):
        super().__init__()
        self.out: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        for k, v in attrs:
            if k in ("aria-label", "title") and v:
                self.out.append(v)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.out.append(data)


def test_no_english_with_all_labels_overridden(tmp_path, monkeypatch):
    lines = []
    for i, (k, v) in enumerate(config.DEFAULT_LABELS.items()):
        placeholders = "".join(re.findall(r"\{\w+\}", v))
        lines.append(f'  {k}: "Ж{i}{placeholders}"')
    use_config(monkeypatch, tmp_path / "cfg",
               "name: Новости\nsubject: x\nlanguage: ru\ncontact: x@example.com\nlabels:\n" + "\n".join(lines) + "\n",
               topics="- slug: ai\n  label: ИИ\n  words: [робот]\n")
    cyr = dict(source_name="Источник", first_reported_by="Источник", headline="Заголовок", original_headline="Старый",
               rewritten=True, description="Описание", outlets=["Источник", "Другой", "Третий", "Четыре", "Пять",
               "Шесть", "Семь", "Восемь"], outlet_count=8)
    stories = [story(id=f"s{i}", topics=["ai"], score=9 - i, **cyr) for i in range(3)]
    stories.append(story(id="s9", topics=["ai"], score=1, **{**cyr, "outlets": ["Источник"], "outlet_count": 1}))
    arts = [Article(id="b", url="https://b.example.com", title="Запись", source_id="b", source_name="Блог",
                    kind="blog", published=NOW - timedelta(days=3), fetched=NOW)]
    out = tmp_path / "site"
    build.build(stories, arts, out, NOW)
    for page in ("index.html", "latest/index.html", "ai/index.html"):
        p = _Text()
        p.feed((out / page).read_text())
        text = " ".join(p.out)
        words = set(re.findall(r"[A-Za-z]{2,}", text)) - {"UTC"}
        assert not words, f"{page}: English left outside labels: {sorted(words)}"


def test_density_control_present(site):
    """The compact/comfortable/big control and its pre-paint script ship in every page."""
    html = (site / "index.html").read_text()
    assert 'class="density"' in html and 'localStorage.getItem("density")' in html
    assert "Comfortable" in html
    css = (site / "style.css").read_text()
    assert ':root[data-density="compact"]' in css and ':root[data-density="big"]' in css


def test_owner_branding_files(tmp_path, monkeypatch):
    """config/logo.html, favicon.svg and custom.css replace the generated wordmark and favicon."""
    import shutil

    from tests.conftest import EXAMPLE, use_config
    cfg = tmp_path / "cfg"
    shutil.copytree(EXAMPLE, cfg)
    (cfg / "logo.html").write_text('<span class="mine">my<b>logo</b></span>\n')
    (cfg / "favicon.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><circle r="1"/></svg>')
    (cfg / "custom.css").write_text(".mine{color:red}")
    use_config(monkeypatch, cfg, (cfg / "site.yml").read_text())
    out = tmp_path / "site"
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW)
    html = (out / "index.html").read_text()
    assert '<span class="mine">my<b>logo</b></span>' in html
    assert 'class="dot"' not in html.split("</header>")[0]
    assert 'href="./custom.css?v=' in html
    assert (out / "custom.css").read_text().strip() == ".mine{color:red}"
    assert "<circle" in (out / "favicon.svg").read_text()
    # removing the files goes back to the generated look
    for n in ("logo.html", "favicon.svg", "custom.css"):
        (cfg / n).unlink()
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW)
    assert not (out / "custom.css").exists()
    assert 'class="dot"' in (out / "index.html").read_text()
