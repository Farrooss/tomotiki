"""Engine tests that use no tech config: any subject, any language, no topics."""

from datetime import datetime, timedelta, timezone

import pytest

from tomopress import __main__ as cli
from tomopress import build, config, rewrite, store, topics
from tomopress.models import Article
from tests.conftest import use_config

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)

FOOTBALL_SITE = """\
name: Red Devils Daily
tagline: |
  Manchester United news, ranked.
subject: Manchester United football club
language: en
pace: normal
entities: players, managers, clubs, fees and scores
accent: {hot: "#da291c", warm: "#fbe122", hot_light: "#b01e14", warm_light: "#8a7a00"}
contact: news@example.com
labels:
  heating: "Talking points today"
"""

FOOTBALL_TOPICS = """\
- slug: transfers
  words: ["transfers?", "signs?", "signing", "bids?", "fee"]
- slug: injuries
  label: Injury news
  words: ["injur(?:y|ies|ed)", "hamstring", "ruled out"]
"""

GERMAN_SITE = """\
name: Vogelwelt
subject: Vogelbeobachtung in Deutschland
language: de
pace: slow
"""


def art(title, summary="", kind="news", topics_=()):
    return Article(id=title[:8], url=f"https://x.example/{abs(hash(title))}", title=title, summary=summary,
                   source_id="s", source_name="S", kind=kind, topics=list(topics_),
                   published=NOW, fetched=NOW)


def test_football_config_drives_topics_labels_and_prompt(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "cfg", FOOTBALL_SITE, topics=FOOTBALL_TOPICS)
    cfg = config.load()
    assert [t.label for t in cfg.topics] == ["Transfers", "Injury news"]
    assert topics.detect(art("United complete signing of striker for £60m fee")) == ["transfers"]
    assert topics.detect(art("Shaw ruled out with hamstring injury")) == ["injuries"]
    assert topics.detect(art("Nvidia launches new AI chip")) == []      # no tech rules leak in
    assert cfg.site.all_labels["heating"] == "Talking points today"
    assert cfg.site.pace_settings.half_life_h == 24
    prompt = rewrite.system_prompt()
    assert "Manchester United football club" in prompt and "players, managers, clubs" in prompt
    assert "tech" not in prompt.lower()
    assert "Write headlines and descriptions in English" in prompt


def test_no_topics_file_means_no_topics(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "cfg", GERMAN_SITE)
    assert config.load().topics == []
    assert topics.detect(art("Seltener Vogel gesichtet")) == []


def test_language_picks_multilingual_model_and_prompt(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "cfg", GERMAN_SITE)
    site = config.load().site
    assert site.embedding == config.MULTILINGUAL_MODEL
    assert site.similarity_threshold is None          # auto: measured by the cluster stage
    assert "in German" in rewrite.system_prompt()
    assert site.update_interval_h == 6


def test_cjk_topics_match_without_word_boundaries(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "cfg", "name: 鳥\nsubject: 野鳥\nlanguage: ja\n",
               topics="- slug: owls\n  label: フクロウ\n  words: [フクロウ]\n")
    assert topics.detect(art("珍しいフクロウが東京で見つかる")) == ["owls"]


def test_site_built_from_football_config(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "cfg", FOOTBALL_SITE, topics=FOOTBALL_TOPICS)
    from tomopress.models import Story

    s = Story(id="1", article_ids=["a"], lead_article_id="a", url="https://x.example/1", source_name="BBC Sport",
              first_reported_by="BBC Sport", original_headline="United agree £60m fee for striker",
              headline="United agree £60m fee for striker", outlets=["BBC Sport"], topics=["transfers"],
              first_seen=NOW - timedelta(hours=1), last_updated=NOW - timedelta(hours=1))
    out = tmp_path / "site"
    build.build([s], [], out, NOW, base_url="https://reds.example/")
    html = (out / "index.html").read_text()
    assert "<title>Red Devils Daily — Manchester United news, ranked.</title>" in html
    assert 'Red Devils Daily<span class="dot"></span>' in html
    assert "--hot:#da291c" in html
    assert 'href="mailto:news@example.com"' in html and "Runs on tomopress" in html
    assert "tomotiki" not in html.lower() and "tech" not in html.lower()
    assert (out / "transfers" / "index.html").exists()
    feed = (out / "feed.xml").read_text()
    assert "<title>Red Devils Daily</title>" in feed
    svg = (out / "favicon.svg").read_text()
    assert ">R</text>" in svg and "#da291c" in svg


def test_credit_can_be_switched_off(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "cfg", "name: Quiet\nsubject: x\ncredit: false\n")
    out = tmp_path / "site"
    build.build([], [], out, NOW, base_url="https://q.example/")
    assert "Runs on tomopress" not in (out / "index.html").read_text()


def test_google_news_helper_builds_localised_url(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "cfg", GERMAN_SITE,
               sources="- name: Spiegel\n  google_news: {site: spiegel.de/wissenschaft}\n")
    [src] = config.load().enabled_sources()
    assert src.id == "spiegel"
    assert src.feed == ("https://news.google.com/rss/search?q=site%3Aspiegel.de%2Fwissenschaft+when%3A10d"
                        "&hl=de&gl=DE&ceid=DE:de")


@pytest.mark.parametrize("bad, message", [
    ("- name: X\n", "needs a `feed:` URL"),
    ("- name: X\n  feed: https://a\n  weight: 9\n", "weight must be between"),
    ("- name: Same\n  feed: https://a\n- name: Same\n  feed: https://b\n", "share the id"),
])
def test_source_errors_are_readable(tmp_path, monkeypatch, bad, message):
    use_config(monkeypatch, tmp_path / "cfg", GERMAN_SITE, sources=bad)
    with pytest.raises(config.ConfigError, match=message):
        config.load()


def test_missing_site_yml_and_bad_labels(tmp_path, monkeypatch):
    monkeypatch.setenv("TOMOPRESS_CONFIG", str(tmp_path / "nothing"))
    config.reset()
    with pytest.raises(config.ConfigError, match="Set up my site"):
        config.load()
    use_config(monkeypatch, tmp_path / "cfg", "name: X\nsubject: y\nlabels: {nope: hi}\n")
    with pytest.raises(config.ConfigError, match="unknown label"):
        config.load()


def test_base_url_from_github_repository(monkeypatch):
    site = config.load().site
    monkeypatch.setenv("GITHUB_REPOSITORY", "SomeOne/bird-news")
    assert config.base_url(site) == "https://someone.github.io/bird-news/"
    monkeypatch.setenv("GITHUB_REPOSITORY", "someone/someone.github.io")
    assert config.base_url(site) == "https://someone.github.io/"
    monkeypatch.setenv("TOMOPRESS_BASE_URL", "https://birds.example")
    assert config.base_url(site) == "https://birds.example/"


def test_blog_posts_stay_out_of_stories(tmp_path, monkeypatch):
    from tomopress import cluster

    posts = [art("A blogger writes about chips", kind="blog")]
    assert cluster.cluster_articles(posts, now=NOW) == []
    assert [a.title for a in build.blog_posts(posts)] == ["A blogger writes about chips"]


def test_due(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    assert cli.is_due(NOW)
    store.write_json(tmp_path / "last_run.json", {"finished": (NOW - timedelta(hours=1)).isoformat()})
    assert not cli.is_due(NOW)                              # tech example: fast pace, every 2h
    assert cli.is_due(NOW + timedelta(hours=1))


def test_auto_threshold_rises_for_narrow_subjects(monkeypatch):
    import numpy as np
    from tomopress import cluster

    m = config.ENGLISH_MODEL
    assert config.auto_threshold(m, 0.70) == 0.74                  # broad (tech)
    assert config.auto_threshold(m, 0.81) == round(0.74 + 0.11 * 0.4, 3)   # one football club
    assert config.auto_threshold(m, 0.99) == 0.74 + config.AUTO_MAX_RAISE
    rng = np.random.default_rng(1)
    broad = cluster._normalise(rng.normal(size=(50, 16)).astype(np.float32))
    narrow = cluster._normalise((rng.normal(size=(50, 16)) * 0.3 + 3).astype(np.float32))
    assert cluster.similarity_threshold(broad) == 0.74
    assert cluster.similarity_threshold(narrow) > 0.79
    monkeypatch.setenv("TOMOPRESS_THRESHOLD", "0.7")
    assert cluster.similarity_threshold(narrow) == 0.7


def test_english_google_news_gets_a_country(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "cfg", "name: X\nsubject: y\npace: fast\n",
               sources='- name: Rust\n  google_news: {keywords: "intitle:rust", days: 7}\n')
    [src] = config.load().enabled_sources()
    assert src.feed.endswith("q=intitle%3Arust+when%3A7d&hl=en-US&gl=US&ceid=US:en")


def test_require_and_exclude_filter_articles(tmp_path, monkeypatch):
    from tomopress import collect
    from tomopress.models import Source

    use_config(monkeypatch, tmp_path / "cfg", "name: X\nsubject: y\nexclude: free bets\n")
    general = Source(id="espn", name="ESPN", feed="https://e", require=r"man(chester)? u(td|nited)")
    assert collect.keep("Man Utd beat Villa", "", general)
    assert not collect.keep("Arsenal beat Spurs", "", general)
    assert not collect.keep("Man Utd v Villa: free bets and odds", "", general)
    use_config(monkeypatch, tmp_path / "cfg2", "name: X\nsubject: y\nrequire: rust\n")
    blog = Source(id="b", name="B", feed="https://b", kind="blog")
    assert collect.keep("My week", "", blog)                 # site require is for news only
    assert not collect.keep("My week", "", Source(id="n", name="N", feed="https://n"))


def test_bad_require_pattern_is_reported(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "cfg", GERMAN_SITE, sources="- name: X\n  feed: https://a\n  require: '('\n")
    with pytest.raises(config.ConfigError, match="not a valid pattern"):
        config.load()


def test_blogs_are_kept_longer_and_weight_counts_more_when_slow(tmp_path, monkeypatch):
    from tomopress import collect

    use_config(monkeypatch, tmp_path / "cfg", GERMAN_SITE)        # pace: slow
    assert collect.window("news") == timedelta(days=10)
    assert collect.window("blog") == timedelta(days=60)
    assert config.load().site.pace_settings.weight_damp > config.PACES["fast"].weight_damp


def test_small_slow_site_hides_pulse_and_repeated_just_in(tmp_path, monkeypatch):
    from tomopress.models import Story

    use_config(monkeypatch, tmp_path / "cfg", GERMAN_SITE,
               sources="- name: A\n  feed: https://a\n- name: B\n  feed: https://b\n- name: C\n  feed: https://c\n  kind: blog\n")

    def story(i, outlets):
        return Story(id=str(i), article_ids=[str(i)], lead_article_id=str(i), url=f"https://x.example/{i}",
                     source_name=outlets[0], first_reported_by=outlets[0], original_headline=f"Meldung {i}",
                     headline=f"Meldung {i}", outlets=outlets, outlet_count=len(outlets), pulse=[1, 0, 2, 0, 0, 0, 1, 0],
                     score=10 - i, first_seen=NOW - timedelta(hours=i), last_updated=NOW - timedelta(hours=i))

    out = tmp_path / "site"
    build.build([story(1, ["A", "B"]), story(2, ["A"])], [], out, NOW, base_url="https://v.example/")
    html = (out / "index.html").read_text()
    assert 'class="spark"' not in html                 # slow pace: no 2-hour chart
    assert 'class="ev' not in html                     # no "Just in" list repeating the Top list
    assert "<b>2</b>" in html                          # 2 configured news sources (blog not counted)


def test_label_placeholders_are_checked(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "cfg", "name: X\nsubject: y\nlabels: {ago: 'vor {agee}'}\n")
    with pytest.raises(config.ConfigError, match="allowed placeholders: {age}"):
        config.load()
    use_config(monkeypatch, tmp_path / "cfg2", "name: X\nsubject: y\nlabels: {ago: 'vor {age}', top: Start}\n")
    assert config.load().site.all_labels["ago"] == "vor {age}"


def test_new_filter_also_cleans_stored_articles(tmp_path, monkeypatch):
    from tomopress import collect

    use_config(monkeypatch, tmp_path / "cfg", "name: X\nsubject: y\nexclude: free bets\n",
               sources="- name: S\n  id: s\n  feed: https://s.example/feed\n")
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    monkeypatch.setattr(collect, "utcnow", lambda: NOW)
    store.save_articles([art("Free bets for the derby"), art("United win the derby")])
    collect.main(transport=__import__("httpx").MockTransport(lambda r: __import__("httpx").Response(304)))
    assert [a.title for a in store.load_articles()] == ["United win the derby"]
