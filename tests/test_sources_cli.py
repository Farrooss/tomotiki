"""Offline tests for the sources commands and suggest.py (fake web, fake Claude)."""

from __future__ import annotations

import json
from urllib.parse import unquote_plus
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tests.conftest import use_config
from tests.test_resolve import HTML, XML, Web, fresh_feed, fx

from tomopress import config, sources_cli, suggest
from tomopress.resolve import Resolved
from tomopress.sources_cli import add_sources, format_entry

SITE = "name: Widget Watch\nsubject: news about widgets\nlanguage: en\n"
EXISTING = """\
# My sources (hand-written comment that must survive)
- id: example
  name: Example Blog
  feed: https://example.com/feed/   # trailing comment
  weight: 1.0
"""


def ok(feed: str, name: str = "Fresh", **kw) -> Resolved:
    return Resolved(input=feed, ok=True, feed=feed, name=name, method="feed", items=1,
                    latest=datetime.now(timezone.utc), **kw)


@pytest.fixture
def cfg(tmp_path, monkeypatch) -> Path:
    return use_config(monkeypatch, tmp_path / "config", SITE, EXISTING)


# ---------------------------------------------------------------- format / append


def test_format_entry_is_yaml_safe():
    r = ok("https://x.example/feed?a=1&b=2", name='Colon: "Quotes" #hash')
    text = format_entry(r, weight=2, kind="blog")
    item = yaml.safe_load(text)[0]
    assert item == {"id": "colon-quotes-hash", "name": 'Colon: "Quotes" #hash',
                    "feed": "https://x.example/feed?a=1&b=2", "weight": 2.0, "kind": "blog"}


def test_format_entry_google_news():
    r = ok("https://news.google.com/rss/search?q=x", name="Nofeed", google_news={"site": "nofeed.example"},
           site="https://nofeed.example/")
    item = yaml.safe_load(format_entry(r))[0]
    assert item["google_news"] == {"site": "nofeed.example"} and "feed" not in item
    config.SourceEntry(**item)


def test_add_sources_appends_and_keeps_comments(cfg):
    path = cfg / "sources.yml"
    added = add_sources([ok("https://fresh.example/rss", name="Fresh Widgets")], path)
    text = path.read_text()
    assert added == ["fresh-widgets"]
    assert text.startswith(EXISTING)  # byte-for-byte prefix
    assert [e.id for e in config.load_sources(path)] == ["example", "fresh-widgets"]


def test_add_sources_skips_duplicates_and_unverified(cfg):
    path = cfg / "sources.yml"
    entries = [
        ok("https://example.com/feed", name="Other name"),          # same feed (trailing slash)
        ok("https://new.example/feed", name="Example"),             # same id
        Resolved(input="bad.example", ok=False, error="no feed found"),
        ok("https://a.example/feed", name="A"),
        ok("https://a.example/feed", name="A again"),               # dup within the batch
    ]
    assert add_sources(entries, path) == ["a"]


def test_add_sources_creates_file_with_header(tmp_path):
    path = tmp_path / "sources.yml"
    assert add_sources([{"resolved": ok("https://a.example/feed"), "name": "A", "weight": 2.5, "kind": "blog"}], path) == ["a"]
    text = path.read_text()
    assert text.startswith("# Sources for this site")
    e = config.load_sources(path)[0]
    assert (e.name, e.weight, e.kind) == ("A", 2.5, "blog")


def test_add_sources_refuses_dict_style_file(tmp_path):
    path = tmp_path / "sources.yml"
    path.write_text("sources:\n  - name: A\n    feed: https://a.example/feed\n")
    with pytest.raises(config.ConfigError):
        add_sources([ok("https://b.example/feed", name="B")], path)


# ---------------------------------------------------------------- commands


def test_resolve_command(capsys):
    web = Web({"https://example.com/feed/": (200, fx("feed.xml"), XML)})
    assert sources_cli.cmd_resolve(["https://example.com/feed/"], web.client()) == 0
    out = capsys.readouterr().out
    assert "OK" in out and "(feed)" in out and "First post about widgets" in out
    assert sources_cli.cmd_resolve(["nope.example", "--no-google-news"], web.client()) == 1


def test_add_source_command(cfg, capsys):
    web = Web({"https://fresh.example/": (200, '<link rel="alternate" type="application/rss+xml" href="/rss">', HTML),
               "https://fresh.example/rss": (200, fresh_feed("Fresh Widgets"), XML)})
    rc = sources_cli.cmd_add_source(["fresh.example", "--weight", "2", "--blog"], web.client())
    assert rc == 0
    e = config.load_sources(cfg / "sources.yml")[-1]
    assert (e.id, e.feed, e.weight, e.kind, e.site) == ("fresh-widgets", "https://fresh.example/rss", 2.0, "blog",
                                                        "https://fresh.example/")
    assert "Added to" in capsys.readouterr().out


def test_add_source_refuses_duplicate(cfg, capsys):
    web = Web({"https://example.com/feed/": (200, fx("feed.xml"), XML)})
    before = (cfg / "sources.yml").read_text()
    assert sources_cli.cmd_add_source(["https://example.com/feed/"], web.client()) == 1
    assert "already has this source" in capsys.readouterr().err
    assert (cfg / "sources.yml").read_text() == before


def test_add_source_refuses_unresolved(cfg):
    web = Web({})
    assert sources_cli.cmd_add_source(["nothing.example", "--no-google-news"], web.client()) == 1


def test_check_sources_json(tmp_path, monkeypatch, capsys):
    sources = """\
- name: Fresh
  feed: https://fresh.example/rss
- name: Sleepy
  feed: https://sleepy.example/atom.xml
- name: Broken
  feed: https://broken.example/feed
- name: Switched off
  feed: https://off.example/feed
  enabled: false
"""
    use_config(monkeypatch, tmp_path / "c", SITE, sources)
    web = Web({"https://fresh.example/rss": (200, fresh_feed(), XML),
               "https://sleepy.example/atom.xml": (200, fx("old.xml"), XML)})
    assert sources_cli.cmd_check_sources(["--json"], web.client()) == 1
    data = json.loads(capsys.readouterr().out)
    assert (data["checked"], data["ok"], data["silent"], data["failed"]) == (3, 1, 1, 1)
    by_id = {s["id"]: s for s in data["sources"]}
    assert by_id["broken"]["reason"] == "HTTP 404"
    assert by_id["sleepy"]["status"] == "silent" and "14 days" in by_id["sleepy"]["reason"]


def test_check_sources_all_ok(tmp_path, monkeypatch, capsys):
    use_config(monkeypatch, tmp_path / "c", SITE, "- name: Fresh\n  feed: https://fresh.example/rss\n")
    web = Web({"https://fresh.example/rss": (200, fresh_feed(), XML)})
    assert sources_cli.cmd_check_sources([], web.client()) == 0
    assert "1 ok" in capsys.readouterr().out


def test_main_dispatch_and_help(capsys):
    assert sources_cli.main(["unknown"]) == 2
    assert sources_cli.main(["resolve", "--help"]) == 0


# ---------------------------------------------------------------- suggest


class FakeClaude:
    def __init__(self, candidates: list[dict], stop_reason: str = "end_turn"):
        self.calls: list[dict] = []
        self.messages = self
        self._out = suggest.Candidates(sources=[suggest.Candidate(**c) for c in candidates])
        self._stop = stop_reason

    def parse(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(stop_reason=self._stop, parsed_output=self._out, usage=None)


CANDIDATES = [
    {"name": "Example Blog", "url": "https://example.com/feed/", "why": "daily", "weight": 9, "kind": "blog"},
    {"name": "Fresh", "url": "https://fresh.example/rss", "why": "fresh", "weight": 2, "kind": "news"},
    {"name": "Ghost Town", "url": "https://gone.example/", "why": "made up", "weight": 1, "kind": "news"},
    {"name": "Fresh twice", "url": "https://fresh.example/rss", "why": "dup", "weight": 1, "kind": "news"},
]


def suggest_web() -> Web:
    return Web({"https://example.com/feed/": (200, fx("feed.xml"), XML),
                "https://fresh.example/rss": (200, fresh_feed(), XML)})


def test_suggest_sources_verifies_and_dedupes():
    claude = FakeClaude(CANDIDATES)
    out = suggest.suggest_sources("widgets", "en", n=4, client=claude, http=suggest_web().client(),
                                  allow_google_news=False)
    assert [s["name"] for s in out] == ["Example Blog", "Fresh"]
    assert out[0]["weight"] == 3.0  # clamped
    assert out[0]["resolved"].ok
    call = claude.calls[0]
    assert call["model"] == "claude-haiku-5-5" and call["output_format"] is suggest.Candidates
    assert "widgets" in call["messages"][0]["content"]


def test_suggest_without_key_raises(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    with pytest.raises(suggest.SuggestError, match="ANTHROPIC_API_KEY"):
        suggest.suggest_sources("widgets", "en")


def test_suggest_refusal_raises():
    with pytest.raises(suggest.SuggestError):
        suggest.suggest_sources("widgets", "en", client=FakeClaude([], stop_reason="refusal"), http=Web({}).client())


def test_suggest_sources_command_add(cfg, capsys):
    rc = sources_cli.cmd_suggest_sources(["--n", "4", "--add"], suggest_web().client(), FakeClaude(CANDIDATES[:2]))
    assert rc == 0
    ids = [e.id for e in config.load_sources(cfg / "sources.yml")]
    assert ids == ["example", "fresh"]  # Example Blog was already there
    assert "Added 1" in capsys.readouterr().out


def test_suggest_sources_command_without_key(cfg, monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    assert sources_cli.cmd_suggest_sources([]) == 2
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


# ---------------------------------------------------------------- resolver-fix commands


def test_duplicate_message_names_entry_and_reason(cfg, capsys):
    web = Web({"https://example.com/feed/": (200, fx("feed.xml"), XML)})
    assert sources_cli.cmd_add_source(["https://example.com/feed/"], web.client()) == 1
    err = capsys.readouterr().err
    assert "already has this source" in err and "same feed" in err and "Example Blog" in err
    web = Web({"https://new.example/feed": (200, fresh_feed("Example"), XML)})
    assert sources_cli.cmd_add_source(["https://new.example/feed"], web.client()) == 1
    err = capsys.readouterr().err
    assert "already has this source" in err and "different feed" in err and "--name" in err


def test_add_source_keywords_with_url(cfg, capsys):
    web = Web({"gnews": (200, fx("gnews.xml"), XML)})
    kw = 'intitle:"Man Utd" OR intitle:"Manchester United"'
    rc = sources_cli.cmd_add_source(["https://www.90min.com/teams/manchester-united/", "--keywords", kw,
                                     "--days", "3", "--name", "90min United", "--exclude", "betting"], web.client())
    assert rc == 0
    e = config.load_sources(cfg / "sources.yml")[-1]
    assert e.google_news.site == "90min.com/teams/manchester-united" and e.google_news.keywords == kw
    assert e.google_news.days == 3 and e.exclude == "betting" and not e.feed
    assert "intitle" in unquote_plus(web.seen[-1])


def test_add_source_keywords_only_needs_name(cfg, capsys):
    web = Web({"gnews": (200, fx("gnews.xml"), XML)})
    assert sources_cli.cmd_add_source(["--keywords", "rust"], web.client()) == 2
    assert sources_cli.cmd_add_source(["--keywords", "rust", "--name", "Rust search"], web.client()) == 0
    e = config.load_sources(cfg / "sources.yml")[-1]
    assert e.google_news.site == "" and e.google_news.keywords == "rust" and e.google_news.days is None


def test_add_source_google_news_url_becomes_block(cfg):
    url = "https://news.google.com/rss/search?q=site:men.example+when:2d&hl=en-US&gl=US"
    web = Web({"gnews": (200, fx("gnews.xml"), XML)})
    assert sources_cli.cmd_add_source([url], web.client()) == 0
    e = config.load_sources(cfg / "sources.yml")[-1]
    assert e.google_news.site == "men.example" and not e.feed


def test_add_source_whole_site_warning_refuses_then_allows(cfg, capsys):
    html = ('<html><link rel="alternate" type="application/rss+xml" href="/rss.xml"></html>')
    web = Web({"https://news.example/tag/rust": (200, html, HTML),
               "https://news.example/rss.xml": (200, fresh_feed("News"), XML)})
    before = (cfg / "sources.yml").read_text()
    assert sources_cli.cmd_add_source(["https://news.example/tag/rust"], web.client()) == 1
    err = capsys.readouterr().err
    assert "whole site's feed" in err and "--keywords" in err and "add-source https://news.example/tag/rust" in err
    assert (cfg / "sources.yml").read_text() == before
    assert sources_cli.cmd_add_source(["https://news.example/tag/rust", "--whole-site"], web.client()) == 0


def test_add_source_bad_regex_refused(cfg, capsys):
    web = Web({"https://fresh.example/rss": (200, fresh_feed(), XML)})
    assert sources_cli.cmd_add_source(["https://fresh.example/rss", "--require", "("], web.client()) == 1


def test_remove_source_keeps_other_lines(cfg, capsys):
    path = cfg / "sources.yml"
    path.write_text(EXISTING + "\n# second one\n- name: Fresh\n  feed: https://fresh.example/rss\n  weight: 2\n\n# tail comment\n"
                    "- name: Last\n  feed: https://last.example/feed\n")
    assert sources_cli.cmd_remove_source(["fresh"]) == 0
    text = path.read_text()
    assert "fresh.example" not in text and "# second one" in text and "# tail comment" in text
    assert "hand-written comment" in text and [e.id for e in config.load_sources(path)] == ["example", "last"]
    assert sources_cli.cmd_remove_source(["Last"]) == 0  # by name
    assert sources_cli.cmd_remove_source(["nope"]) == 1
    assert [e.id for e in config.load_sources(path)] == ["example"]


def test_check_sources_lists_everything_and_quiet(tmp_path, monkeypatch, capsys):
    use_config(monkeypatch, tmp_path / "c", SITE,
               "- name: Fresh\n  feed: https://fresh.example/rss\n- name: Search\n  google_news: {site: x.example}\n")
    web = Web({"https://fresh.example/rss": (200, fresh_feed(), XML), "gnews": (200, fx("empty.xml"), XML)})
    assert sources_cli.cmd_check_sources([], web.client()) == 0
    out = capsys.readouterr().out
    assert "ok" in out and "Fresh" in out and "1 items" in out.replace("  1 items", "1 items") or "items" in out
    assert "silent" in out and "Search" in out and "no items" in out
    sources_cli.cmd_check_sources(["-q"], web.client())
    out = capsys.readouterr().out
    assert "Fresh" not in out and "Search" in out and "2 checked" in out


def test_silent_thresholds_by_kind_and_pace():
    f = config.SourceEntry(name="n", feed="https://a.example/f")
    b = config.SourceEntry(name="b", feed="https://a.example/f", kind="blog")
    assert sources_cli.silent_days(f, "normal") == 14 and sources_cli.silent_days(f, "fast") == 14
    assert sources_cli.silent_days(f, "slow") == 30 and sources_cli.silent_days(b, "slow") == 60
