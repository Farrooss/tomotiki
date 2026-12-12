"""Offline tests for the collect stage (no network: httpx.MockTransport)."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from tests.conftest import use_config

from tomopress import collect, store
from tomopress.collect import (
    article_id,
    canonical_url,
    clean_text,
    is_sponsored,
    merge,
    parse_feed,
)
from tomopress.models import Article, Source

FIXTURES = Path(__file__).parent / "fixtures" / "feeds"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
SRC = Source(id="ex", name="Example Tech", feed="https://example.com/feed", weight=1.5, topics=["chips"])


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def make_article(url: str, title: str, published: datetime, source_id: str = "ex", **kw) -> Article:
    url = canonical_url(url)
    return Article(
        id=article_id(url), url=url, title=title, source_id=source_id, source_name=source_id,
        published=published, fetched=kw.pop("fetched", published), **kw,
    )


# --- canonical_url ------------------------------------------------------------

@pytest.mark.parametrize(
    "raw, expected",
    [
        ("HTTPS://Example.COM/a/b/?utm_source=x&utm_campaign=y#frag", "https://example.com/a/b"),
        ("https://example.com/a?id=3&fbclid=abc&gclid=1&ref=hn", "https://example.com/a?id=3"),
        ("https://example.com/a?mc_cid=1&mc_eid=2&cmpid=3&ito=4&smid=5", "https://example.com/a"),
        ("https://example.com:443/a/", "https://example.com/a"),
        ("https://www.ft.com/content/1?syn-25a6b1a6=1", "https://www.ft.com/content/1"),
        ("https://fastcompany.com/9?partner=rss&page=2", "https://fastcompany.com/9?page=2"),
        ("http://example.com:8080/a", "http://example.com:8080/a"),
        ("https://example.com", "https://example.com/"),
        ("https://example.com/", "https://example.com/"),
        ("  https://example.com/x  ", "https://example.com/x"),
        (
            "https://www.google.com/url?q=https://example.com/story?utm_medium=x&sa=t",
            "https://example.com/story",
        ),
        (
            "https://news.google.com/news/url?url=https%3A%2F%2Fexample.com%2Fs%2F%3Futm_source%3Dg",
            "https://example.com/s",
        ),
    ],
)
def test_canonical_url(raw, expected):
    assert canonical_url(raw) == expected


def test_canonical_url_trailing_slash_variants_share_id():
    assert article_id(canonical_url("https://a.com/x/")) == article_id(canonical_url("https://a.com/x"))


def test_canonical_url_decodes_old_google_news_ids():
    payload = b"\x08\x13\x22\x1bhttps://example.com/old-story\xd2\x01\x00"
    token = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    assert canonical_url(f"https://news.google.com/rss/articles/{token}?oc=5") == "https://example.com/old-story"


def test_canonical_url_keeps_opaque_google_news_ids():
    url = canonical_url("https://news.google.com/rss/articles/CBMiAU_yqLopaque?oc=5")
    assert url == "https://news.google.com/rss/articles/CBMiAU_yqLopaque"


# --- clean_text ---------------------------------------------------------------

def test_clean_text_strips_html_and_entities():
    raw = "<p>Hello&nbsp;<b>world</b> &amp; friends</p><script>evil()</script>\n\n<i>bye</i>"
    assert clean_text(raw) == "Hello world & friends bye"


def test_clean_text_double_escaped():
    assert clean_text("AT&amp;amp;T") == "AT&T"


def test_clean_text_truncates_at_word_boundary():
    text = clean_text("word " * 200, 600)
    assert len(text) <= 600
    assert text.endswith("word…")


def test_clean_text_drops_wordpress_boilerplate():
    assert clean_text("Body text. The post Foo appeared first on Bar.") == "Body text."


def test_clean_text_empty():
    assert clean_text(None) == ""
    assert clean_text("   ") == ""


# --- is_sponsored -------------------------------------------------------------

@pytest.mark.parametrize(
    "title, tags",
    [
        ("[Sponsor] Try FooCloud", []),
        ("Sponsored: Build faster with Bar", []),
        ("How X scales (Sponsored)", []),
        ("A partner content piece", []),
        ("Normal looking title", ["Sponsored"]),
        ("AirPods are cheap", ["Deals"]),
        ("Today's deals: Pixel 10, Switch 2", []),
        ("Black Friday laptop deals still live", []),
        ("Save 40% off the Galaxy S26", []),
        ("Kindle hits its lowest price ever", []),
    ],
)
def test_is_sponsored_true(title, tags):
    assert is_sponsored(title, "", tags)


@pytest.mark.parametrize(
    "title",
    [
        "Microsoft closes $69B deal for Activision",
        "Black Friday online sales hit a record $11.8B, Adobe says",
        "Sponsors pull out of esports league",
        "Intel and US government reach chips deal",
    ],
)
def test_is_sponsored_false(title):
    assert not is_sponsored(title, "", ["News"])


# --- parse_feed ---------------------------------------------------------------

def test_parse_rss():
    articles = parse_feed(fixture("rss.xml"), SRC, NOW)
    by_title = {a.title: a for a in articles}
    assert set(by_title) == {
        "Acme & Co unveils new chip",
        "Startup schedules launch from the future",
        "Undated post about kernels",
        "Feedproxy wrapped story",
    }  # sponsored, deal, old, no-link and same-source duplicate title dropped

    acme = by_title["Acme & Co unveils new chip"]
    assert acme.url == "https://example.com/2026/12/acme-chip?id=7"
    assert acme.id == article_id(acme.url)
    assert acme.summary == 'Acme said on Wednesday that its new chip is "fast".'
    assert acme.published == datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)
    assert acme.fetched == NOW
    assert (acme.source_id, acme.source_name, acme.source_weight, acme.topics) == ("ex", "Example Tech", 1.5, ["chips"])

    assert by_title["Startup schedules launch from the future"].published == NOW  # clamped
    undated = by_title["Undated post about kernels"]
    assert undated.published == NOW
    assert undated.summary == "Linux 7.0 is out."
    assert by_title["Feedproxy wrapped story"].url == "https://example.com/2026/12/real-story"


def test_parse_atom_converts_to_utc():
    articles = parse_feed(fixture("atom.xml"), SRC, NOW)
    first, second = articles
    assert first.title == "Regulators fine MegaCorp $2B"
    assert first.url == "https://news.example.org/fine.html"
    assert first.summary == "The fine is the largest ever."
    assert first.published == datetime(2026, 12, 3, 5, 30, tzinfo=timezone.utc)
    assert second.published == datetime(2026, 12, 2, 20, 0, tzinfo=timezone.utc)  # published beats updated


def test_parse_google_news_strips_suffix_echo_summary_and_section_pages():
    (article,) = parse_feed(fixture("gnews.xml"), SRC, NOW)
    assert article.title == "Google to invest $17 billion in Georgia data center"
    assert article.summary == ""


def test_parse_48h_window_boundary():
    feed = """<rss version="2.0"><channel><title>t</title>
      <item><title>Inside</title><link>https://e.com/in</link><pubDate>Tue, 01 Dec 2026 12:30:00 GMT</pubDate></item>
      <item><title>Outside</title><link>https://e.com/out</link><pubDate>Tue, 01 Dec 2026 11:30:00 GMT</pubDate></item>
    </channel></rss>""".encode()
    assert [a.title for a in parse_feed(feed, SRC, NOW)] == ["Inside"]


def test_parse_garbage_returns_nothing():
    assert parse_feed(fixture("broken.xml"), SRC, NOW) == []


# --- merge --------------------------------------------------------------------

def test_merge_keeps_existing_fetched_and_dedupes():
    old = make_article("https://e.com/a", "Story A", NOW - timedelta(hours=3), fetched=NOW - timedelta(hours=2))
    again = make_article("https://e.com/a/?utm_source=x", "Story A", NOW - timedelta(hours=3), fetched=NOW)
    b = make_article("https://e.com/b", "Story B", NOW - timedelta(hours=1))
    merged = merge([old], [again, b], NOW)
    assert [a.title for a in merged] == ["Story B", "Story A"]  # newest first
    assert merged[1].fetched == NOW - timedelta(hours=2)


def test_merge_drops_same_source_duplicate_titles_only():
    a = make_article("https://e.com/a", "Big News!", NOW - timedelta(hours=2))
    dup = make_article("https://e.com/a-2", "Big news", NOW - timedelta(hours=1))
    other = make_article("https://other.com/a", "Big news", NOW - timedelta(hours=1), source_id="other")
    merged = merge([a], [dup, other], NOW)
    assert {(m.source_id, m.url) for m in merged} == {("ex", a.url), ("other", other.url)}


def test_merge_drops_articles_older_than_48h():
    stale = make_article("https://e.com/stale", "Stale", NOW - timedelta(hours=49))
    fresh = make_article("https://e.com/fresh", "Fresh", NOW - timedelta(hours=47))
    assert [a.title for a in merge([stale, fresh], [], NOW)] == ["Fresh"]


# --- main() end to end ----------------------------------------------------------

SOURCES_YAML = """
- id: ex
  name: Example Tech
  feed: https://example.com/rss
  weight: 1.5
  topics: [chips]
- id: atom
  name: Example Atom
  feed: https://example.org/atom
- id: down
  name: Down
  feed: https://down.example/feed
- id: err
  name: Error
  feed: https://err.example/feed
- id: disabled
  name: Disabled
  feed: https://off.example/feed
  enabled: false
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ROOT", tmp_path)
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    monkeypatch.setattr(collect, "utcnow", lambda: NOW)
    use_config(monkeypatch, tmp_path / "config", "name: Test\nsubject: tests\npace: fast\n", SOURCES_YAML)
    return tmp_path


def make_transport(requests: list[httpx.Request]):
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        host = request.url.host
        if host == "example.com":
            if request.headers.get("if-none-match") == '"v1"':
                return httpx.Response(304)
            return httpx.Response(200, content=fixture("rss.xml"), headers={"ETag": '"v1"'})
        if host == "example.org":
            return httpx.Response(
                200, content=fixture("atom.xml"), headers={"Last-Modified": "Thu, 03 Dec 2026 11:00:00 GMT"}
            )
        if host == "down.example":
            raise httpx.ConnectError("boom", request=request)
        if host == "err.example":
            return httpx.Response(500)
        raise AssertionError(f"unexpected request to {request.url}")

    return httpx.MockTransport(handler)


def test_main_end_to_end(root, caplog):
    requests: list[httpx.Request] = []
    caplog.set_level("INFO", logger="tomopress.collect")
    collect.main(transport=make_transport(requests))

    articles = store.load_articles()
    assert len(articles) == 6  # 4 from RSS + 2 from Atom
    assert articles == sorted(articles, key=lambda a: a.published, reverse=True)
    assert {r.url.host for r in requests} == {"example.com", "example.org", "down.example", "err.example"}
    assert requests[0].headers["user-agent"] == collect.config.user_agent()

    state = json.loads((root / "data" / "feed_state.json").read_text())
    assert state == {
        "https://example.com/rss": {"etag": '"v1"', "window_h": 48},
        "https://example.org/atom": {"last_modified": "Thu, 03 Dec 2026 11:00:00 GMT", "window_h": 48},
    }
    assert "2 feeds ok, 0 not modified, 2 failed; 6 new articles" in caplog.text

    # Second run: conditional GET, the RSS feed answers 304, nothing is lost.
    requests.clear()
    caplog.clear()
    collect.main(transport=make_transport(requests))
    rss_request = next(r for r in requests if r.url.host == "example.com")
    assert rss_request.headers["if-none-match"] == '"v1"'
    atom_request = next(r for r in requests if r.url.host == "example.org")
    assert atom_request.headers["if-modified-since"] == "Thu, 03 Dec 2026 11:00:00 GMT"
    assert len(store.load_articles()) == 6
    assert "1 feeds ok, 1 not modified, 2 failed; 0 new articles" in caplog.text


def test_wider_window_fetches_whole_feeds_once(root, monkeypatch):
    collect.main(transport=make_transport([]))
    # The owner switches from fast (2 days) to slow (10 days): saved validators were for the
    # shorter window, so the next run must not send them, or older entries would never come in.
    use_config(monkeypatch, root / "config", "name: Test\nsubject: tests\npace: slow\n", SOURCES_YAML)
    requests: list[httpx.Request] = []
    collect.main(transport=make_transport(requests))
    rss_request = next(r for r in requests if r.url.host == "example.com")
    assert "if-none-match" not in rss_request.headers
    state = json.loads((root / "data" / "feed_state.json").read_text())
    assert state["https://example.com/rss"]["window_h"] == 240
    # From then on the validators are used again.
    requests.clear()
    collect.main(transport=make_transport(requests))
    rss_request = next(r for r in requests if r.url.host == "example.com")
    assert rss_request.headers["if-none-match"] == '"v1"'


def test_old_state_without_window_fetches_whole_feed(root):
    (root / "data").mkdir()
    (root / "data" / "feed_state.json").write_text(json.dumps({"https://example.com/rss": {"etag": '"v1"'}}))
    requests: list[httpx.Request] = []
    collect.main(transport=make_transport(requests))
    rss_request = next(r for r in requests if r.url.host == "example.com")
    assert "if-none-match" not in rss_request.headers


def test_main_survives_unreadable_state(root):
    (root / "data").mkdir()
    (root / "data" / "feed_state.json").write_text("{not json")
    collect.main(transport=make_transport([]))
    assert len(store.load_articles()) == 6


def test_main_drops_articles_from_removed_sources(root):
    gone = make_article("https://gone.example/x", "Gone", NOW - timedelta(hours=1), source_id="removed")
    store.save_articles([gone])
    collect.main(transport=make_transport([]))
    assert all(a.source_id != "removed" for a in store.load_articles())
