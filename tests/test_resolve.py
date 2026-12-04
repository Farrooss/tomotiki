"""Offline tests for feed resolution (httpx.MockTransport + fixtures/resolve)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote_plus

import httpx
import pytest

from tomopress import resolve as rs
from tomopress.resolve import check_feed, clean_name, normalize_url, resolve

FIX = Path(__file__).parent / "fixtures" / "resolve"
XML = "application/rss+xml"
HTML = "text/html; charset=utf-8"


def fx(name: str) -> bytes:
    return (FIX / name).read_bytes()


class Web:
    """A fake internet: exact URL -> (status, body, content-type); everything else 404."""

    def __init__(self, routes: dict[str, tuple]):
        self.routes = routes
        self.seen: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.seen.append(url)
        if url.startswith("https://news.google.com/rss/search"):
            route = self.routes.get("gnews")
        else:
            route = self.routes.get(url)
        if route is None:
            return httpx.Response(404, text="not found")
        status, body, ctype = route
        if status in (301, 302):
            return httpx.Response(status, headers={"location": body})
        return httpx.Response(status, content=body if isinstance(body, bytes) else body.encode(),
                              headers={"content-type": ctype})

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler), follow_redirects=True)


def fresh_feed(title: str = "Fresh") -> bytes:
    now = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
    return (f'<?xml version="1.0"?><rss version="2.0"><channel><title>{title}</title>'
            f"<link>https://fresh.example/</link><item><title>Today</title><link>https://fresh.example/t</link>"
            f"<pubDate>{now}</pubDate></item></channel></rss>").encode()


# ---------------------------------------------------------------- helpers


def test_normalize_url_accepts_bare_domains():
    assert normalize_url("example.com") == "https://example.com/"
    assert normalize_url(" Example.COM/blog ") == "https://example.com/blog"
    assert normalize_url("http://example.com/x?y=1#frag") == "http://example.com/x?y=1"
    assert normalize_url("") == "" and normalize_url("not a url") == ""


@pytest.mark.parametrize("raw,clean", [
    ("Example Blog - RSS Feed", "Example Blog"),
    ("Example Blog » Feed", "Example Blog"),
    ("Example News RSS", "Example News"),
    ("RSS - Example", "Example"),
    ("The Verge", "The Verge"),
    ("Feedback Weekly", "Feedback Weekly"),
])
def test_clean_name(raw, clean):
    assert clean_name(raw) == clean


# ---------------------------------------------------------------- check_feed


def test_check_feed_ok_with_titles_and_name():
    web = Web({"https://example.com/feed/": (200, fx("feed.xml"), XML)})
    r = check_feed("https://example.com/feed/", web.client())
    assert r.ok and r.items == 3 and r.name == "Example Blog"
    assert r.titles[:2] == ["First post about widgets", "Second post & more"]
    assert r.latest == datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    assert r.site == "https://example.com/"


def test_check_feed_fresh_has_no_warning():
    web = Web({"https://fresh.example/rss": (200, fresh_feed(), XML)})
    r = check_feed("https://fresh.example/rss", web.client())
    assert r.ok and r.warning == ""


def test_check_feed_old_warns_but_is_ok():
    web = Web({"https://sleepy.example/atom.xml": (200, fx("old.xml"), "application/atom+xml")})
    r = check_feed("https://sleepy.example/atom.xml", web.client())
    assert r.ok and "days old" in r.warning


def test_check_feed_failures():
    web = Web({"https://empty.example/feed": (200, fx("empty.xml"), XML),
               "https://html.example/feed": (200, fx("nofeed.html"), HTML)})
    c = web.client()
    assert "no entries" in check_feed("https://empty.example/feed", c).error
    assert "not an RSS/Atom" in check_feed("https://html.example/feed", c).error
    assert check_feed("https://gone.example/feed", c).error == "HTTP 404"


def test_check_feed_network_error_does_not_raise():
    def boom(request):
        raise httpx.ConnectError("refused")
    c = httpx.Client(transport=httpx.MockTransport(boom))
    r = check_feed("https://down.example/feed", c)
    assert not r.ok and "ConnectError" in r.error


# ---------------------------------------------------------------- resolve steps


def test_input_is_already_a_feed():
    web = Web({"https://example.com/feed/": (200, fx("feed.xml"), XML)})
    r = resolve("https://example.com/feed/", client=web.client())
    assert r.ok and r.method == "feed" and r.feed == "https://example.com/feed/"
    assert r.input == "https://example.com/feed/"


def test_autodiscovery_prefers_main_feed_over_comments_and_accepts_bare_domain():
    web = Web({
        "https://example.com/": (200, fx("wordpress.html"), HTML),
        "https://example.com/feed/": (200, fx("feed.xml"), XML),
        "https://example.com/comments/feed/": (200, fx("comments.xml"), XML),
    })
    r = resolve("example.com", client=web.client())
    assert r.ok and r.method == "autodiscovery"
    assert r.feed == "https://example.com/feed/"
    assert r.input == "example.com"
    assert "https://example.com/comments/feed/" not in web.seen


def test_robots_disallow_skips_page_but_still_tries_feed_paths():
    web = Web({
        "https://example.com/robots.txt": (200, "User-agent: *\nDisallow: /\n", "text/plain"),
        "https://example.com/": (200, fx("wordpress.html"), HTML),
        "https://example.com/feed": (200, fx("feed.xml"), XML),
    })
    r = resolve("https://example.com/", client=web.client())
    assert r.ok and r.method == "common-path"
    assert "https://example.com/" not in web.seen  # page never fetched


def test_common_path_and_site_name_from_page():
    feed = fx("feed.xml").replace(b"<title>Example Blog - RSS Feed</title>", b"<title></title>")
    web = Web({
        "https://plain.example/": (200, "<html><head><title>Plain Site | Home</title></head></html>", HTML),
        "https://plain.example/index.xml": (200, feed, XML),
    })
    r = resolve("plain.example", client=web.client())
    assert r.ok and r.method == "common-path" and r.feed == "https://plain.example/index.xml"
    assert r.name == "Plain Site"


def test_youtube_channel_id_from_page():
    url = "https://www.youtube.com/@widgets"
    feed = "https://www.youtube.com/feeds/videos.xml?channel_id=UCabcdefghijklmnopqrstuv"
    web = Web({url: (200, fx("youtube.html"), HTML), feed: (200, fx("ytfeed.xml"), "application/atom+xml")})
    r = resolve(url, client=web.client())
    assert r.ok and r.method == "platform" and r.feed == feed and r.name == "Widget Channel"
    # Platform patterns come before path guessing on known hosts.
    assert "https://www.youtube.com/feed" not in web.seen


def test_youtube_channel_url_needs_no_page_parsing():
    feed = "https://www.youtube.com/feeds/videos.xml?channel_id=UCabcdefghijklmnopqrstuv"
    web = Web({feed: (200, fx("ytfeed.xml"), "application/atom+xml")})
    r = resolve("youtube.com/channel/UCabcdefghijklmnopqrstuv", client=web.client())
    assert r.ok and r.feed == feed


@pytest.mark.parametrize("given,feed", [
    ("https://www.reddit.com/r/widgets/", "https://www.reddit.com/r/widgets/.rss"),
    ("https://medium.com/@alice", "https://medium.com/feed/@alice"),
    ("https://alice.substack.com/", "https://alice.substack.com/feed"),
])
def test_host_platforms(given, feed):
    web = Web({feed: (200, fx("feed.xml"), XML)})
    r = resolve(given, client=web.client(), allow_google_news=False)
    assert r.ok and r.feed == feed and r.method in {"platform", "common-path"}


def test_wordpress_category_feed():
    web = Web({
        "https://example.com/category/widgets/": (200, fx("nofeed.html"), HTML),
        "https://example.com/category/widgets/feed/": (200, fx("feed.xml"), XML),
    })
    r = resolve("https://example.com/category/widgets/", client=web.client(), allow_google_news=False)
    assert r.ok and r.method == "platform" and r.feed == "https://example.com/category/widgets/feed/"


def test_ghost_rss_slash():
    web = Web({"https://ghost.example/": (200, fx("nofeed.html"), HTML),
               "https://ghost.example/rss/": (200, fx("feed.xml"), XML)})
    r = resolve("ghost.example", client=web.client(), allow_google_news=False)
    assert r.ok and r.method == "platform" and r.feed == "https://ghost.example/rss/"


def test_google_news_fallback():
    web = Web({"https://www.nofeed.example/": (200, fx("nofeed.html"), HTML),
               "gnews": (200, fx("gnews.xml"), XML)})
    r = resolve("https://www.nofeed.example/", lang="de", client=web.client())
    assert r.ok and r.method == "google-news"
    assert r.google_news == {"site": "nofeed.example"}
    assert "Google News" in r.warning and "fallback" in r.warning.lower()
    assert r.name == "Nofeed Corp"
    q = unquote_plus(r.feed)
    assert "site:nofeed.example" in q and "hl=de" in q


def test_no_feed_without_google_news():
    web = Web({"https://nofeed.example/": (200, fx("nofeed.html"), HTML),
               "gnews": (200, fx("gnews.xml"), XML)})
    r = resolve("nofeed.example", client=web.client(), allow_google_news=False)
    assert not r.ok and r.error.startswith("no feed found")
    assert not any("news.google.com" in u for u in web.seen)


def test_google_news_empty_is_a_failure():
    web = Web({"https://nofeed.example/": (200, fx("nofeed.html"), HTML),
               "gnews": (200, fx("empty.xml"), XML)})
    r = resolve("nofeed.example", client=web.client())
    assert not r.ok and "Google News" in r.error


def test_invalid_input():
    r = resolve("hello world")
    assert not r.ok and r.error == "not a website address"


def test_page_blocked_but_feed_path_works():
    web = Web({"https://blocked.example/": (403, "denied", HTML),
               "https://blocked.example/rss.xml": (200, fx("feed.xml"), XML)})
    r = resolve("blocked.example", client=web.client())
    assert r.ok and r.method == "common-path"


def test_resolve_many_keeps_order():
    web = Web({"https://a.example/feed": (200, fx("feed.xml"), XML),
               "https://b.example/feed": (200, fx("old.xml"), XML)})
    out = rs.resolve_many(["https://b.example/feed", "https://a.example/feed"], client=web.client())
    assert [r.input for r in out] == ["https://b.example/feed", "https://a.example/feed"]
    assert all(r.ok for r in out)


def test_to_dict_is_json_ready():
    import json

    web = Web({"https://example.com/feed/": (200, fx("feed.xml"), XML)})
    d = check_feed("https://example.com/feed/", web.client()).to_dict()
    assert json.loads(json.dumps(d))["latest"].startswith("2026-12-03")


# ---------------------------------------------------------------- resolver fixes


GN_SEARCH = ("https://news.google.com/rss/search?q=site%3Amen.example%2Ftag+intitle%3A%22Man+Utd%22+when%3A3d"
             "&hl=en-GB&gl=GB&ceid=GB%3Aen")


def test_google_news_search_url_is_accepted_as_feed_despite_robots():
    web = Web({"https://news.google.com/robots.txt": (200, "User-agent: *\nDisallow: /rss/search\n", "text/plain"),
               "gnews": (200, fx("gnews.xml"), XML)})
    r = resolve(GN_SEARCH, client=web.client())
    assert r.ok and r.feed == GN_SEARCH
    assert r.google_news == {"site": "men.example/tag", "keywords": 'intitle:"Man Utd"', "days": 3,
                             "lang": "en-GB", "country": "GB"}
    assert r.site == "https://men.example/" and r.method == "google-news"


def test_parse_google_news_url_unrepresentable():
    assert rs.parse_google_news_url("https://news.google.com/rss/search?q=site:a.com+site:b.com") is None
    assert rs.parse_google_news_url("https://news.google.com/rss/search?q=x+when:1h") is None
    assert rs.parse_google_news_url("https://example.com/rss/search?q=x") is None


def test_registrable_domain():
    assert rs.registrable_domain("https://www.theregister.com/x") == "theregister.com"
    assert rs.registrable_domain("https://www.manchestereveningnews.co.uk/") == "manchestereveningnews.co.uk"
    assert rs.registrable_domain("https://a.b.example.com.au/") == "example.com.au"


def section_web(page_links: str = "", **routes) -> Web:
    html = f"<html><head><title>T | Site</title>{page_links}</head></html>"
    r = {"https://news.example/all-about/united": (200, html, HTML),
         "https://news.example/": (200, html, HTML),
         "https://news.example/rss.xml": (200, fx("feed.xml"), XML)}
    r.update(routes)
    return Web(r)


def test_section_page_resolving_to_site_feed_warns_with_suggestion():
    link = '<link rel="alternate" type="application/rss+xml" href="/rss.xml">'
    r = resolve("https://news.example/all-about/united", client=section_web(link).client(), allow_google_news=False)
    assert r.ok and r.feed == "https://news.example/rss.xml"
    assert "whole site's feed" in r.warning and "--keywords" in r.warning
    assert r.suggestion == {"site": "news.example/all-about/united", "keywords": 'intitle:"united"'}


def test_section_feed_pattern_preferred_over_site_feed():
    link = '<link rel="alternate" type="application/rss+xml" href="/rss.xml">'
    other = fresh_feed("Section").replace(b"Today", b"Section story")
    web = section_web(link, **{"https://news.example/all-about/united/rss": (200, other, XML)})
    r = resolve("https://news.example/all-about/united", client=web.client(), allow_google_news=False)
    assert r.feed == "https://news.example/all-about/united/rss" and not r.warning and r.suggestion is None


def test_section_feed_identical_to_site_feed_is_rejected():
    web = section_web(**{"https://news.example/all-about/united/feed": (200, fx("feed.xml"), XML)})
    r = resolve("https://news.example/all-about/united", client=web.client(), allow_google_news=False)
    assert r.suggestion is not None and r.feed == "https://news.example/rss.xml"


def test_section_autodiscovered_specific_feed_is_fine():
    link = '<link rel="alternate" type="application/rss+xml" href="/all-about/united/feed.rss">'
    web = section_web(link, **{"https://news.example/all-about/united/feed.rss": (200, fresh_feed(), XML)})
    r = resolve("https://news.example/all-about/united", client=web.client(), allow_google_news=False)
    assert r.feed.endswith("united/feed.rss") and not r.warning


def test_section_feed_on_other_host_is_whole_site():
    link = '<link rel="alternate" type="application/rss+xml" href="https://other.example/feed">'
    web = section_web(link, **{"https://other.example/feed": (200, fresh_feed(), XML)})
    r = resolve("https://news.example/all-about/united", client=web.client(), allow_google_news=False)
    assert r.feed == "https://other.example/feed" and r.suggestion


def test_blog_index_is_not_a_section():
    web = Web({"https://b.example/blog": (200, "<html></html>", HTML), "https://b.example/feed": (200, fx("feed.xml"), XML)})
    r = resolve("https://b.example/blog", client=web.client(), allow_google_news=False)
    assert r.ok and r.suggestion is None and not r.warning


def test_site_prefers_input_homepage_over_junk_feed_link():
    junk = fx("feed.xml").replace(b"https://example.com/", b"http://sport-web.global-sport-web-uk-1/")
    web = Web({"https://news.example/": (200, '<link rel="alternate" type="application/rss+xml" href="/feed">', HTML),
               "https://news.example/feed": (200, junk, XML)})
    assert resolve("news.example", client=web.client()).site == "https://news.example/"


def test_site_for_direct_feed_ignores_feed_url_and_foreign_link():
    web = Web({"https://example.com/feed/": (200, fx("feed.xml").replace(b"https://example.com/", b"https://example.com/feed/"), XML)})
    assert resolve("https://example.com/feed/", client=web.client()).site == "https://example.com/"
    web = Web({"https://example.com/feed/": (200, fx("feed.xml").replace(b"https://example.com/", b"https://elsewhere.org/"), XML)})
    assert resolve("https://example.com/feed/", client=web.client()).site == "https://example.com/"


def test_double_slash_feed_link_is_normalised():
    web = Web({"https://ra.example/": (200, '<link rel="alternate" type="application/atom+xml" href="https://ra.example//feed.xml">', HTML),
               "https://ra.example/feed.xml": (200, fx("feed.xml"), XML)})
    r = resolve("ra.example", client=web.client())
    assert r.ok and r.feed == "https://ra.example/feed.xml"
    assert normalize_url("https://x.example//a//b") == "https://x.example/a/b"


def test_outlet_part_of_sectioned_titles():
    from tomopress.resolve import outlet_part

    assert outlet_part("Manchester United | The Guardian", "https://www.theguardian.com/football") == "The Guardian"
    assert outlet_part("Rust - Phoronix", "https://www.phoronix.com/linux/Rust") == "Phoronix"
    assert outlet_part("Example News", "https://example.com") == "Example News"
    assert outlet_part("Tech | Daily", "https://unrelated.org") == "Tech | Daily"
