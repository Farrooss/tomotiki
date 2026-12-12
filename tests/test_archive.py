"""Daily archive: data/archive-YYYY-MM-DD.json and /archive/ pages (tomopress/archive.py)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from xml.etree import ElementTree as ET

import pytest

from tomopress import archive, build, edits, store
from tomopress.__main__ import STAGES

from .conftest import EXAMPLE, use_config
from .test_build import NOW, load_fixture_articles, load_fixture_stories, story


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ROOT", tmp_path)
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    monkeypatch.setattr(store, "SITE", tmp_path / "site")
    return tmp_path / "data"


def test_stage_runs_before_build():
    assert STAGES.index("rewrite") < STAGES.index("archive") < STAGES.index("build")


def test_run_writes_todays_file_in_data_root(data):
    stories = load_fixture_stories()
    day, n = archive.run(stories, NOW, edits.Edits())
    assert day == date(2026, 12, 2)
    assert (data / "archive-2026-12-02.json").is_file()      # matches the workflow's data/*.json
    assert n == min(len(stories), archive.ARCHIVE_TOP)
    items = archive.load_day(day)
    assert items[0].peak_score >= items[-1].peak_score
    assert all(s.pulse == [] for s in items)
    assert archive.days() == [day]


def test_runs_merge_peak_and_best_rank(data):
    a = story(id="a", article_ids=["x1"], score=5.0, headline="First")
    b = story(id="b", article_ids=["y1"], score=3.0)
    archive.run([a, b], NOW, edits.Edits())
    # later: story a has cooled down, gained an article, a new headline, and its id changed
    a2 = story(id="a-new", article_ids=["x1", "x2"], score=1.0, headline="Second")
    archive.run([b, a2], NOW + timedelta(hours=2), edits.Edits())
    items = {s.id: s for s in archive.load_day(date(2026, 12, 2))}
    assert set(items) == {"a-new", "b"}
    assert items["a-new"].peak_score == 5.0 and items["a-new"].best_rank == 1
    assert items["a-new"].headline == "Second"
    assert [s.id for s in archive.load_day(date(2026, 12, 2))] == ["a-new", "b"]


def test_story_that_splits_in_two_keeps_one_history(data):
    archive.run([story(id="a", article_ids=["x1", "x2"], score=5.0)], NOW, edits.Edits())
    # later the cluster splits: two stories each keep one of its articles
    p1 = story(id="p1", article_ids=["x1"], score=2.0)
    p2 = story(id="p2", article_ids=["x2"], score=1.0)
    archive.run([p1, p2], NOW + timedelta(hours=2), edits.Edits())
    items = {s.id: s for s in archive.load_day(date(2026, 12, 2))}
    assert set(items) == {"p1", "p2"}
    assert items["p1"].peak_score == 5.0 and items["p2"].peak_score == 1.0


def test_day_follows_site_timezone(data, tmp_path, monkeypatch):
    site = (EXAMPLE / "site.yml").read_text() + "\ntimezone: Asia/Tokyo\n"
    use_config(monkeypatch, tmp_path / "cfg", site, (EXAMPLE / "sources.yml").read_text())
    late = datetime(2026, 12, 2, 20, 0, tzinfo=timezone.utc)   # 05:00 on the 3rd in Tokyo
    day, _ = archive.run([story()], late, edits.Edits())
    assert day == date(2026, 12, 3)


def test_unknown_timezone_is_a_clear_error(tmp_path, monkeypatch):
    from tomopress import config

    use_config(monkeypatch, tmp_path / "cfg", (EXAMPLE / "site.yml").read_text() + "\ntimezone: Mars/Base\n")
    with pytest.raises(config.ConfigError, match="unknown time zone"):
        config.load()


def test_hidden_stories_are_not_archived(data):
    a, b = story(id="a", url="https://a.example/1", score=2), story(id="b", score=1)
    archive.run([a, b], NOW, edits.Edits(hide=["https://a.example/1"]))
    assert [s.id for s in archive.load_day(date(2026, 12, 2))] == ["b"]


def _three_days(data):
    stories = load_fixture_stories()
    for offset in (2, 1, 0):
        archive.run(stories, NOW - timedelta(days=offset), edits.Edits())
    return stories


def test_archive_pages(data, tmp_path):
    stories = _three_days(data)
    out = tmp_path / "site"
    build.build(stories, load_fixture_articles(), out, NOW, archive=archive.load_all())
    index = (out / "archive" / "index.html").read_text()
    for d in ("2026-11-30", "2026-12-01", "2026-12-02"):
        assert f'href="../archive/{d}/"' in index
        assert (out / "archive" / d / "index.html").is_file()
    assert index.index("2 December 2026") < index.index("30 November 2026")   # newest first
    day = (out / "archive" / "2026-12-01" / "index.html").read_text()
    assert "Top stories of 1 December 2026" in day
    assert 'rel="prev" href="../../archive/2026-11-30/"' in day
    assert 'rel="next" class="nx" href="../../archive/2026-12-02/"' in day
    assert 'class="clock"' in day and "data-ts" not in day.split("<main", 1)[1].split("</main>", 1)[0]
    # footer links to the archive from every page
    assert 'href="./archive/"' in (out / "index.html").read_text()
    # sitemap: every day, past days with their own lastmod
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    urls = {u.find("s:loc", ns).text: u.find("s:lastmod", ns).text
            for u in ET.parse(out / "sitemap.xml").getroot()}
    past = next(v for u, v in urls.items() if u.endswith("archive/2026-11-30/"))
    assert past.startswith("2026-11-30")
    assert any(u.endswith("/archive/") for u in urls)


def test_archive_respects_later_edits(data, tmp_path):
    stories = _three_days(data)
    top = archive.load_day(date(2026, 12, 1))[0]
    owner = edits.Edits(headlines=[{"url": top.url, "headline": "Fixed later"}],
                        hide=[archive.load_day(date(2026, 12, 1))[1].url])
    hidden = archive.load_day(date(2026, 12, 1))[1].headline
    out = tmp_path / "site"
    build.build(stories, load_fixture_articles(), out, NOW, owner_edits=owner, archive=archive.load_all())
    day = (out / "archive" / "2026-12-01" / "index.html").read_text()
    assert "Fixed later" in day and hidden not in day


def test_no_archive_no_link(tmp_path):
    out = tmp_path / "site"
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW)
    assert not (out / "archive").exists()
    assert "archive/" not in (out / "index.html").read_text()


def test_long_date_in_other_languages():
    from tomopress import config

    de = {**config.DEFAULT_LABELS, **config.locale_pack("de")["labels"]}
    assert build.long_date(date(2026, 12, 4), de) == "4. Dezember 2026"
    es = {**config.DEFAULT_LABELS, **config.locale_pack("es")["labels"]}
    assert build.long_date(date(2026, 3, 1), es) == "1 de marzo de 2026"


def test_archive_topic_slug_is_reserved():
    assert build.topic_page("archive") == "topic-archive/"
