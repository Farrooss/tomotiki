"""Topic generator: Claude answer cleaning, evaluation, pruning, YAML round-trip, CLI (offline)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from tomopress import config, store, topicgen
from tomopress.config import TopicRule
from tomopress.models import Article
from tests.conftest import use_config

NOW = datetime(2026, 12, 4, tzinfo=timezone.utc)
SITE = "name: Red Devils Daily\nsubject: Manchester United football club\nlanguage: en\n"


def art(i, title, summary=""):
    t = NOW - timedelta(minutes=i)
    return Article(id=f"a{i}", url=f"https://x/{i}", title=title, summary=summary, source_id="s",
                   source_name="S", published=t, fetched=t)


TITLES = [
    "Manchester United complete signing of striker for £60m",
    "Manchester United target winger in January transfer window",
    "Shaw ruled out for six weeks with hamstring injury",
    "Mainoo injured in training, misses derby",
    "Manchester United beat Arsenal 2-1 at Old Trafford",
    "Amorim praises academy after youth cup win",
    "Club posts record revenue in annual accounts",
    "Women's team draw with Chelsea",
    "Fans protest ticket price rise",
    "Manchester United 0-0 Spurs: player ratings",
]
ARTICLES = [art(i, t) for i, t in enumerate(TITLES)]

GOOD = [
    topicgen.GeneratedTopic(slug="Transfers", label="Transfers",
                            words=["transfers?", "sign(?:s|ed|ing)?", "window", "£\\d+m", "bad(regex"],
                            case_words=[]),
    topicgen.GeneratedTopic(slug="injuries", label="Injuries",
                            words=["injur(?:y|ies|ed)", "ruled out", "hamstring", "\\w*"], case_words=[]),
    topicgen.GeneratedTopic(slug="latest", label="Latest", words=["beat", "draw", "\\d+-\\d+"],
                            case_words=[]),
    topicgen.GeneratedTopic(slug="youth", label="Youth", words=["academy", "youth"], case_words=["U21"]),
    topicgen.GeneratedTopic(slug="transfers", label="Transfers", words=["loan", "Signing"], case_words=[]),
    topicgen.GeneratedTopic(slug="empty", label="Empty", words=["(", ""], case_words=[]),
]


def usage():
    return SimpleNamespace(input_tokens=3000, output_tokens=800, cache_read_input_tokens=0,
                           cache_creation_input_tokens=0)


class FakeMessages:
    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.calls = []

    def parse(self, **kw):
        self.calls.append(kw)
        return self.behaviour(kw)


class FakeClient:
    def __init__(self, behaviour):
        self.messages = FakeMessages(behaviour)


def answer(items):
    return lambda kw: SimpleNamespace(stop_reason="end_turn", usage=usage(),
                                      parsed_output=topicgen.GeneratedTopics(topics=items))


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ROOT", tmp_path)
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")


# ---------------------------------------------------------------- generate


def test_generate_cleans_answer():
    client = FakeClient(answer(GOOD))
    rules = topicgen.generate_topics("Manchester United football club", "en", TITLES, client=client,
                                     model="claude-haiku-5-5")
    by = {r.slug: r for r in rules}
    assert list(by) == ["transfers", "injuries", "latest-news", "youth"]   # reserved renamed, empty dropped
    assert "bad(regex" not in by["transfers"].words
    assert "\\w*" not in by["injuries"].words                               # matches empty string
    assert by["transfers"].words[-2:] == ["loan", "Signing"]                # duplicate slug merged
    assert by["youth"].case_words == ["U21"]
    kw = client.messages.calls[0]
    assert kw["model"] == "claude-haiku-5-5"
    assert kw["output_format"] is topicgen.GeneratedTopics
    assert kw["output_config"] == {"effort": "low"}
    assert "Manchester United football club" in kw["messages"][0]["content"]
    assert TITLES[2] in kw["messages"][0]["content"]
    assert "English" in kw["system"][0]["text"]


def test_generate_default_model_from_site(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "cfg", SITE + "model: claude-opus-5-5\n")
    client = FakeClient(answer(GOOD))
    topicgen.generate_topics("x", "de", TITLES, client=client)
    assert client.messages.calls[0]["model"] == "claude-opus-5-5"
    assert "German" in client.messages.calls[0]["system"][0]["text"]


def test_generate_refusal_and_errors():
    refuse = FakeClient(lambda kw: SimpleNamespace(stop_reason="refusal", usage=usage(), parsed_output=None))
    with pytest.raises(topicgen.GenTopicError, match="declined"):
        topicgen.generate_topics("x", "en", TITLES, client=refuse, model="m")

    def boom(kw):
        raise anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com"))
    with pytest.raises(topicgen.GenTopicError, match="reach"):
        topicgen.generate_topics("x", "en", TITLES, client=FakeClient(boom), model="m")

    useless = [topicgen.GeneratedTopic(slug="a", label="A", words=["("], case_words=[])]
    with pytest.raises(topicgen.GenTopicError, match="no usable"):
        topicgen.generate_topics("x", "en", TITLES, client=FakeClient(answer(useless)), model="m")


def test_clean_patterns():
    assert topicgen.clean_patterns(["a)|(b", "ok", "OK", " ok ", "x?", ".*", "valid\\d"]) == ["ok", "valid\\d"]


# ---------------------------------------------------------------- evaluate / prune


RULES = [
    TopicRule(slug="transfers", words=["transfers?", "sign(?:s|ed|ing)?", "window"]),
    TopicRule(slug="injuries", words=["injur(?:y|ies|ed)", "ruled out"]),
    TopicRule(slug="united", words=["manchester united", "united"]),       # catch-all
    TopicRule(slug="cricket", words=["wicket", "ashes"]),                    # dead
]


def test_evaluate_counts_hits_and_samples():
    stats = {s.slug: s for s in topicgen.evaluate(RULES, ARTICLES)}
    assert stats["transfers"].hits == 2 and stats["transfers"].share == pytest.approx(0.2)
    assert stats["injuries"].samples == [TITLES[2], TITLES[3]]
    assert stats["united"].hits == 4 and stats["cricket"].hits == 0


def test_evaluate_summary_alone_needs_two_hits():
    a = [art(0, "Quiet day at Carrington", "Hamstring injury update; he was injured on Sunday")]
    assert topicgen.evaluate([RULES[1]], a)[0].hits == 0   # one summary hit = 1 point < 2


def test_prune_drops_dead_and_catch_all():
    stats = topicgen.evaluate(RULES, ARTICLES)
    kept, reasons = topicgen.prune(RULES, stats, min_share=0.01, max_share=0.35)
    assert [r.slug for r in kept] == ["transfers", "injuries"]
    assert any("cricket" in r and "dead" in r for r in reasons)
    assert any("united" in r and "everything" in r for r in reasons)


def test_drop_generic_words_keeps_the_rest():
    rules = [TopicRule(slug="matches", words=["manchester united", "beat", "draw"])]
    out, reasons = topicgen.drop_generic_words(rules, ARTICLES, max_share=0.25)
    assert out[0].words == ["beat", "draw"]
    assert "manchester united" in reasons[0]


def test_untopiced_share():
    assert topicgen.untopiced_share(RULES[:2], ARTICLES) == pytest.approx(0.6)


# ---------------------------------------------------------------- write


def test_write_round_trip(tmp_path):
    rules = [
        TopicRule(slug="transfers", label="Transfers", words=["transfers?", "£\\d+m", "a, b", "[ab]c",
                                                              "it's", "#tag", "x: y"] + [f"word{i}" for i in range(30)]),
        TopicRule(slug="frauen", label="Frauen: Team", words=["frauen\\w*", "wsl"], case_words=["WSL", "U21"]),
        TopicRule(slug="yes", label="yes", words=["no", "on", "null", "1"]),
    ]
    path = tmp_path / "topics.yml"
    topicgen.write_topics(path, rules)
    text = path.read_text()
    assert text.startswith("# Topics:")
    assert "  words: [" in text
    assert max(len(line) for line in text.splitlines()) <= 100
    back = config.load_topics(path)
    assert [r.model_dump() for r in back] == [r.model_dump() for r in rules]


def test_write_empty(tmp_path):
    path = tmp_path / "topics.yml"
    topicgen.write_topics(path, [], header="# For My Site.\nEdit freely.\n")
    text = path.read_text()
    assert text.startswith("# For My Site.\n# Edit freely.\n#\n# Topics:")
    assert config.load_topics(path) == []


# ---------------------------------------------------------------- CLI


def test_cli_generate_needs_key(monkeypatch, capsys, tmp_path):
    use_config(monkeypatch, tmp_path / "cfg", SITE)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert topicgen.main(["topics", "generate"]) == 2
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_cli_generate_needs_articles(monkeypatch, capsys, tmp_path):
    use_config(monkeypatch, tmp_path / "cfg", SITE)
    assert topicgen.main(["topics", "generate"]) == 1
    assert "tomopress collect" in capsys.readouterr().err


def test_cli_generate_write_and_force(monkeypatch, capsys, tmp_path):
    cfg = use_config(monkeypatch, tmp_path / "cfg", SITE)
    store.save_articles(ARTICLES)
    client = FakeClient(answer(GOOD))
    monkeypatch.setattr(topicgen, "make_client", lambda: client)

    assert topicgen.main(["topics", "generate"]) == 0          # preview only
    out = capsys.readouterr().out
    assert "Transfers (transfers)" in out and "Preview only" in out
    assert not (cfg / "topics.yml").exists()

    assert topicgen.main(["topics", "generate", "--write", "--n", "8"]) == 0
    written = config.load_topics(cfg / "topics.yml")
    assert {"transfers", "injuries"} <= {r.slug for r in written}

    assert topicgen.main(["topics", "generate", "--write"]) == 1   # refuses to overwrite
    assert "--force" in capsys.readouterr().err
    assert topicgen.main(["topics", "generate", "--write", "--force"]) == 0


def test_cli_check(monkeypatch, capsys, tmp_path):
    topics_yml = ("- slug: transfers\n  words: ['transfers?', 'sign(?:s|ed|ing)?']\n"
                  "- slug: cricket\n  words: [wicket]\n"
                  "- slug: everything\n  words: [manchester united, the, of, in, with, for, after]\n")
    use_config(monkeypatch, tmp_path / "cfg", SITE, topics=topics_yml)
    store.save_articles(ARTICLES)
    monkeypatch.delenv("ANTHROPIC_API_KEY")                     # check needs no key
    assert topicgen.main(["topics", "check"]) == 0
    out = capsys.readouterr().out
    assert "warning: cricket: dead topic" in out
    assert "warning: everything: catch-all" in out
    assert "of articles get no topic" in out


def test_cli_check_without_topics(monkeypatch, capsys, tmp_path):
    use_config(monkeypatch, tmp_path / "cfg", SITE)
    assert topicgen.main(["topics", "check"]) == 0
    assert "Top + Latest only" in capsys.readouterr().out


def test_cli_usage_error(capsys):
    assert topicgen.main(["topics"]) == 2
    assert topicgen.main(["topics", "--help"]) == 0
