"""Topic detection uses the article's own text, not its source's broad defaults."""

from datetime import datetime, timezone

from tomopress.models import Article
from tomopress.topics import detect, story_topics

NOW = datetime(2026, 12, 2, tzinfo=timezone.utc)


def art(title, summary="", topics=("google", "mobile", "microsoft", "apple")):
    return Article(id=title, url="https://x/" + title, title=title, summary=summary, source_id="s",
                   source_name="S", topics=list(topics), published=NOW, fetched=NOW)


def test_broad_source_topics_are_ignored():
    # Engadget-style source topics must not leak onto an unrelated story
    assert detect(art("Spotify Wrapped 2026 reveals an Audio Twin")) == []


def test_title_keywords_win():
    assert "chips" in detect(art("Nvidia ignored warning signs as chip smuggling fears rose"))
    assert set(detect(art("Bernie Sanders declares AI a national emergency in Senate speech"))) >= {"ai", "policy"}
    assert "security" in detect(art("NSA calls for immediate encryption upgrade"))


def test_crypto_does_not_match_cryptography():
    assert "crypto" not in detect(art("Did Anthropic just break encryption? Cryptography experts weigh in"))
    assert "crypto" in detect(art("Bitcoin falls below $60,000 as crypto selloff deepens"))


def test_acronyms_are_case_sensitive():
    assert "ai" in detect(art("OpenAI rival raises funds for AI agents"))
    assert "ai" not in detect(art("Said the chairman, according to aides"))


def test_specialist_source_fallback():
    assert detect(art("Mesa merges new driver code", topics=["open-source"])) == ["open-source"]
    assert detect(art("Weekly roundup", topics=["open-source", "science", "space"])) == []


def test_story_topics_need_shared_support():
    members = [art("Nvidia chip exports face new rules"), art("Nvidia chip smuggling probe widens"),
               art("Lawmakers grill Nvidia CEO over chips", "The Senate hearing ran 11 hours.")]
    topics = story_topics(members)
    assert topics[0] == "chips" and "policy" in topics


def test_explicit_rule_list_ignores_loaded_config():
    from tomopress.config import TopicRule
    from tomopress.topics import compile_rules, matches, topic_points

    pats = compile_rules([TopicRule(slug="owls", words=["owls?"])], "en")
    assert topic_points("Rare owl seen in Leeds", "", pats) == {"owls": 2}
    assert detect(art("Nvidia owl chip"), pats) == ["owls"]          # tech rules not used
    assert matches(art("Weekly roundup", topics=["owls"]), pats) == []  # no specialist fallback
    assert detect(art("Weekly roundup", topics=["owls"]), pats, fallback=False) == []


def test_explicit_rules_substring_match_for_cjk():
    from tomopress.config import TopicRule
    from tomopress.topics import compile_rules, topic_points

    pats = compile_rules([TopicRule(slug="owls", words=["フクロウ"])], "ja")
    assert topic_points("珍しいフクロウが東京で見つかる", "", pats) == {"owls": 2}
