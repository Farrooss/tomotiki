from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from tomopress import rewrite, store
from tomopress.models import Article, Rewrite, Story, utcnow

NOW = utcnow()


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ROOT", tmp_path)
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("TOMOPRESS_MODEL", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")


def make_story(i, headline=None, score=None):
    t = NOW - timedelta(minutes=i)
    return Story(
        id=f"s{i}", article_ids=[f"a{i}", f"b{i}"], lead_article_id=f"a{i}", url=f"https://x/{i}",
        source_name="Verge", first_reported_by="Verge",
        original_headline=headline or f"Headline {i}", headline=headline or f"Headline {i}",
        description="placeholder", outlets=["Verge", "Wired"], outlet_count=2,
        score=score if score is not None else 100 - i, first_seen=t, last_updated=t,
    )


def make_articles(stories):
    out = []
    for s in stories:
        for aid, src in ((s.lead_article_id, "Verge"), (s.article_ids[1], "Wired")):
            out.append(Article(id=aid, url=f"https://x/{aid}", title=f"{src} title for {s.id}",
                               summary=f"Summary of {s.id}.", source_id=src.lower(), source_name=src,
                               published=s.first_seen, fetched=s.first_seen))
    return out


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


def ids_in(kw):
    import json
    text = kw["messages"][0]["content"]
    return [d["id"] for d in json.loads(text[text.index("["):])]


def usage():
    return SimpleNamespace(input_tokens=1000, output_tokens=200, cache_read_input_tokens=0,
                           cache_creation_input_tokens=0)


def clickbait_everything(kw):
    items = [rewrite.StoryRewrite(id=i, clickbait=True, headline=f"Plain headline for {i}.",
                                  description=f"Extra facts {i}") for i in ids_in(kw)]
    return SimpleNamespace(stop_reason="end_turn", parsed_output=rewrite.RewriteBatch(stories=items), usage=usage())


def not_clickbait(kw):
    items = [rewrite.StoryRewrite(id=i, clickbait=False, headline="SOMETHING ELSE", description="More facts")
             for i in ids_in(kw)]
    return SimpleNamespace(stop_reason="end_turn", parsed_output=rewrite.RewriteBatch(stories=items), usage=usage())


def install(monkeypatch, behaviour):
    client = FakeClient(behaviour)
    monkeypatch.setattr(rewrite, "make_client", lambda: client)
    return client


def seed(n):
    stories = [make_story(i) for i in range(n)]
    store.save_stories(stories)
    store.save_articles(make_articles(stories))
    return stories


def test_skips_without_key(monkeypatch, caplog):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    seed(3)
    client = install(monkeypatch, clickbait_everything)
    with caplog.at_level("INFO"):
        rewrite.main()
    assert "rewrite skipped: no API key" in caplog.text
    assert client.messages.calls == []
    assert store.load_rewrites() == {}


def test_rewrites_batches_and_request_shape(monkeypatch):
    seed(25)
    client = install(monkeypatch, clickbait_everything)
    rewrite.main()
    calls = client.messages.calls
    assert [len(ids_in(c)) for c in calls] == [10, 10, 5]
    kw = calls[0]
    assert kw["model"] == "claude-haiku-5-5"
    assert kw["output_format"] is rewrite.RewriteBatch
    assert kw["output_config"] == {"effort": "low"}
    for banned in ("thinking", "temperature", "top_p", "top_k"):
        assert banned not in kw
    assert "Wired: Wired title for s0" in kw["messages"][0]["content"]
    s = {x.id: x for x in store.load_stories()}["s0"]
    assert s.rewritten and s.headline == "Plain headline for s0"  # trailing period stripped
    assert s.original_headline == "Headline 0"
    assert s.description == "Extra facts s0"
    assert len(store.load_rewrites()) == 25


def test_model_env_override(monkeypatch):
    monkeypatch.setenv("TOMOPRESS_MODEL", "claude-opus-5-5")
    seed(1)
    client = install(monkeypatch, clickbait_everything)
    rewrite.main()
    assert client.messages.calls[0]["model"] == "claude-opus-5-5"
    assert store.load_rewrites()[rewrite.cache_key(make_story(0))].model == "claude-opus-5-5"


def test_cache_hits_are_not_resent(monkeypatch):
    seed(5)
    client = install(monkeypatch, clickbait_everything)
    rewrite.main()
    assert len(client.messages.calls) == 1
    # cluster stage rewrites stories.json with original headlines on the next run
    seed(6)
    rewrite.main()
    assert len(client.messages.calls) == 2
    assert ids_in(client.messages.calls[1]) == ["s5"]
    assert all(s.rewritten for s in store.load_stories())


def test_only_shown_stories_are_sent(monkeypatch):
    stories = [make_story(i, score=1000 - i) for i in range(100)]
    store.save_stories(stories)
    store.save_articles(make_articles(stories))
    client = install(monkeypatch, clickbait_everything)
    rewrite.main()
    sent = [i for c in client.messages.calls for i in ids_in(c)]
    # top 40 by score are s0..s39, newest 25 are also s0..s24 here -> 40 distinct
    assert len(sent) == 40 and set(sent) == {f"s{i}" for i in range(40)}


def test_old_cache_entries_pruned(monkeypatch):
    seed(1)
    store.save_rewrites({"old": Rewrite(key="old", clickbait=False, headline="x", description="",
                                        model="m", created=NOW - timedelta(days=4))})
    install(monkeypatch, clickbait_everything)
    rewrite.main()
    assert "old" not in store.load_rewrites()


def test_not_clickbait_keeps_original_headline(monkeypatch):
    seed(2)
    install(monkeypatch, not_clickbait)
    rewrite.main()
    for s in store.load_stories():
        assert s.headline == s.original_headline and not s.rewritten
        assert s.description == "More facts"


def test_refusal_keeps_original(monkeypatch):
    seed(3)
    client = install(monkeypatch, lambda kw: SimpleNamespace(stop_reason="refusal", parsed_output=None, usage=usage()))
    rewrite.main()
    for s in store.load_stories():
        assert s.headline == s.original_headline and not s.rewritten
        assert s.description == "placeholder"
    rewrite.main()  # refusal is cached, not resent
    assert len(client.messages.calls) == 1


def _req():
    return httpx.Request("POST", "https://api.anthropic.com/v1/messages")


@pytest.mark.parametrize("exc", [
    lambda: anthropic.RateLimitError("slow down", response=httpx.Response(429, request=_req()), body=None),
    lambda: anthropic.InternalServerError("boom", response=httpx.Response(500, request=_req()), body=None),
    lambda: anthropic.APIConnectionError(request=_req()),
])
def test_api_errors_do_not_crash(monkeypatch, exc):
    seed(15)
    n = {"calls": 0}

    def behaviour(kw):
        n["calls"] += 1
        if n["calls"] == 1:
            raise exc()
        return clickbait_everything(kw)

    install(monkeypatch, behaviour)
    rewrite.main()
    stories = {s.id: s for s in store.load_stories()}
    assert not stories["s0"].rewritten  # first batch failed, not cached
    assert stories["s12"].rewritten     # second batch still ran
    assert len(store.load_rewrites()) == 5


def test_missing_ids_and_overlong_headlines_fall_back(monkeypatch):
    seed(2)

    def behaviour(kw):
        items = [rewrite.StoryRewrite(id="s0", clickbait=True, headline="x" * 300, description="d")]
        return SimpleNamespace(stop_reason="end_turn", parsed_output=rewrite.RewriteBatch(stories=items), usage=usage())

    install(monkeypatch, behaviour)
    rewrite.main()
    s = {x.id: x for x in store.load_stories()}
    assert s["s0"].headline == "Headline 0" and not s["s0"].rewritten
    assert rewrite.cache_key(make_story(1)) not in store.load_rewrites()


def test_cost_estimate():
    u = rewrite.Usage()
    u.add(SimpleNamespace(input_tokens=1_000_000, output_tokens=1_000_000))
    assert u.cost("claude-haiku-5-5") == pytest.approx(0.60)
    assert u.cost("claude-opus-5-5") == pytest.approx(24.0)


def test_no_key_still_applies_cache(monkeypatch):
    seed(2)
    install(monkeypatch, clickbait_everything)
    rewrite.main()
    seed(2)  # cluster stage resets headlines
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    rewrite.main()
    assert all(s.rewritten for s in store.load_stories())
