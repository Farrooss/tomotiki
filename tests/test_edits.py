"""config/edits.yml: pin, hide, headlines, merge, split, block (tomopress/edits.py)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from tomopress import build, cluster, collect, config, edits, store
from tomopress.__main__ import main as cli
from tomopress.models import Article

from .conftest import EXAMPLE, use_config
from .test_build import NOW, load_fixture_articles, load_fixture_stories, story

URL_A = "https://news.example.com/a?utm_source=x"   # tracking parameter: still matches
URL_B = "https://news.example.com/b"


def aid(url: str) -> str:
    return collect.article_id(collect.canonical_url(url))


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    d = use_config(monkeypatch, tmp_path / "config", (EXAMPLE / "site.yml").read_text(),
                   (EXAMPLE / "sources.yml").read_text(), (EXAMPLE / "topics.yml").read_text())
    monkeypatch.setattr(store, "ROOT", tmp_path)
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    monkeypatch.setattr(store, "SITE", tmp_path / "site")
    return d


def write(cfg, text: str) -> None:
    (cfg / "edits.yml").write_text(text)


def test_missing_file_means_no_edits(cfg):
    assert edits.load().is_empty()


def test_parse_every_section_and_shorthand(cfg):
    write(cfg, f"""
pin:
  - {URL_A}
  - url: {URL_B}
    until: 2026-12-06
hide: [{URL_B}]
headlines:
  - url: {URL_A}
    headline: "  Plain   headline "
merge:
  - - {URL_A}
    - {URL_B}
split: [{URL_B}]
block:
  - https://spam.example/x
  - pattern: "(?i)betting"
""")
    e = edits.load()
    assert [p.url for p in e.pin] == [URL_A, URL_B]
    assert e.pin[1].until == datetime(2026, 12, 6, 23, 59, 59, 999999, tzinfo=timezone.utc)
    assert e.headlines[0].headline == "Plain headline"
    assert e.merge[0].ids == [aid(URL_A), aid(URL_B)]
    assert e.pin[0].id == aid("https://news.example.com/a")
    # expired entries drop out of active()
    assert len(e.active(datetime(2026, 12, 7, tzinfo=timezone.utc)).pin) == 1


@pytest.mark.parametrize("text, msg", [
    ("pin: [not-a-url]", "not an address"),
    ("merge: [[https://a.example/x]]", "at least two"),
    ("block: [{pattern: '('}]", "not valid"),
    ("pinned: []", "Extra inputs"),
    ("hide: [{url: 'https://a.example', until: 'soon'}]", "not a date"),
])
def test_bad_file_is_a_clear_error(cfg, text, msg):
    write(cfg, text)
    with pytest.raises(config.ConfigError, match=msg):
        edits.load()


def test_hide_headline_pin_in_build(cfg, tmp_path):
    stories = load_fixture_stories()
    by_score = build.ranked(stories)
    first, last, hidden = by_score[0], by_score[-1], by_score[1]
    write(cfg, f"""
pin: [{last.url}]
hide: [{hidden.article_ids[-1]}]
headlines:
  - url: {first.url}
    headline: Editor's plain headline
    description: Editor's description.
""")
    out = tmp_path / "site"
    build.build(stories, load_fixture_articles(), out, NOW)
    home = (out / "index.html").read_text()
    assert home.index(last.headline) < home.index("Editor&#39;s plain headline")
    assert hidden.headline not in home
    assert hidden.headline not in (out / "latest" / "index.html").read_text()
    assert hidden.headline not in (out / "feed.xml").read_text()
    assert first.headline not in home and "Editor&#39;s description." in home
    # the lead card is the pinned story
    lead = home.split('class="lead', 1)[1].split("</article>", 1)[0]
    assert last.headline in lead


def test_expired_pin_is_ignored(cfg, tmp_path):
    stories = load_fixture_stories()
    last = build.ranked(stories)[-1]
    write(cfg, f"pin:\n  - url: {last.url}\n    until: 2026-12-01\n")
    out = tmp_path / "site"
    build.build(stories, load_fixture_articles(), out, NOW)
    lead = (out / "index.html").read_text().split('class="lead', 1)[1].split("</article>", 1)[0]
    assert last.headline not in lead


def _art(url: str, title: str, mins: int) -> Article:
    t = NOW - timedelta(minutes=mins)
    return Article(id=aid(url), url=collect.canonical_url(url), title=title, summary="", source_id="s" + title[-1],
                   source_name="S" + title[-1], published=t, fetched=t)


def test_merge_split_block_in_cluster(cfg):
    arts = [_art("https://a.example/1", "event a 1", 50), _art("https://b.example/2", "event a 2", 40),
            _art("https://c.example/3", "event b 3", 30), _art("https://d.example/4", "event c 4", 20)]
    rng = np.random.default_rng(1)
    base = {"a": rng.normal(size=8), "b": rng.normal(size=8), "c": rng.normal(size=8)}
    vecs = np.stack([base[a.title.split()[1]] for a in arts]).astype(np.float32)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
    plain = cluster.cluster_articles(arts, now=NOW, vecs=vecs)
    assert len(plain) == 3

    write(cfg, """
split: [https://b.example/2]
merge: [[https://c.example/3, https://d.example/4]]
block: [https://a.example/1]
""")
    got = cluster.cluster_articles(arts, now=NOW, vecs=vecs, owner_edits=edits.load())
    groups = sorted(sorted(s.article_ids) for s in got)
    assert groups == sorted([[aid("https://b.example/2")],
                             sorted([aid("https://c.example/3"), aid("https://d.example/4")])])


def test_block_pattern_matches_title_and_url():
    e = edits.Edits(block=[{"pattern": "(?i)betting"}, "https://x.example/bad"])
    a = _art("https://x.example/ok", "Fine title 1", 5)
    assert not e.blocked(a)
    assert e.blocked(a.model_copy(update={"title": "Betting tips 1"}))
    assert e.blocked(_art("https://x.example/bad", "Fine 2", 5))


def test_edit_command_round_trip(cfg, capsys):
    stories = load_fixture_stories()
    store.save_stories(stories)
    s = stories[3]
    assert cli(["tomopress", "edit", "pin", s.url, "--hours", "6"]) == 0
    assert cli(["tomopress", "edit", "headline", s.url, "A", "new", "headline", "--description", "D."]) == 0
    assert cli(["tomopress", "edit", "hide", s.url]) == 0          # hiding also unpins
    assert cli(["tomopress", "edit", "block", "--pattern", "(?i)casino"]) == 0
    assert cli(["tomopress", "edit", "merge", stories[0].url, stories[1].url]) == 0
    e = edits.load()
    assert e.pin == [] and e.hide[0].url == s.url
    assert e.headlines[0].headline == "A new headline" and e.headlines[0].description == "D."
    assert e.block[0].pattern == "(?i)casino" and len(e.merge) == 1
    text = (cfg / "edits.yml").read_text()
    assert text.startswith("# Editor overrides")
    capsys.readouterr()
    assert cli(["tomopress", "edit", "list"]) == 0
    assert s.headline in capsys.readouterr().out
    assert cli(["tomopress", "edit", "unhide", s.url]) == 0
    assert edits.load().hide == []
    assert cli(["tomopress", "edit", "pin", "nonsense"]) == 1
    assert cli(["tomopress", "edit", "frobnicate"]) == 2


def test_prune_removes_expired(cfg):
    write(cfg, "pin:\n  - url: https://a.example/x\n    until: 2020-01-01\n  - https://b.example/y\n")
    assert cli(["tomopress", "edit", "prune"]) == 0
    assert [p.url for p in edits.load().pin] == ["https://b.example/y"]


def test_check_reports_edits(cfg, capsys):
    write(cfg, "hide: [https://a.example/x]\n")
    assert cli(["tomopress", "check"]) == 0
    assert "1 hide" in capsys.readouterr().out
