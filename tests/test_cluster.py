from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from tomopress import cluster, store
from tomopress.models import Article

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
DIM = 16

# one base direction per "event"; articles about the same event get small noise
_rng = np.random.default_rng(0)
EVENTS = {name: _rng.normal(size=DIM) for name in "abcdefgh"}


def vec_for(text: str) -> np.ndarray:
    """Fake embedding: the event letter is encoded as '[x]' at the start of the title."""
    ev = text[1]
    seed = abs(hash(text)) % 2**32
    noise = np.random.default_rng(seed).normal(size=DIM) * 0.05
    return EVENTS[ev] + noise


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ROOT", tmp_path)
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    calls = []

    def fake_embed(texts):
        calls.append(list(texts))
        return np.stack([vec_for(t) for t in texts])

    monkeypatch.setattr(cluster, "embed_texts", fake_embed)
    return calls


def art(i, event, source, weight=1.0, mins_ago=60, topics=("ai",), title=None, summary="Summary text."):
    t = NOW - timedelta(minutes=mins_ago)
    return Article(
        id=f"a{i}", url=f"https://x/{i}", title=title or f"[{event}] story {i} from {source}",
        summary=summary, source_id=source, source_name=source.title(), source_weight=weight,
        topics=list(topics), published=t, fetched=t,
    )


def run(arts, previous=None, now=NOW):
    return cluster.cluster_articles(arts, previous, now=now)


def find(stories, aid):
    return next(s for s in stories if aid in s.article_ids)


def test_same_event_merges_and_different_events_do_not():
    arts = [art(1, "a", "verge"), art(2, "a", "wired"), art(3, "a", "ars"), art(4, "b", "verge"), art(5, "c", "tc")]
    stories = run(arts)
    assert len(stories) == 3
    assert sorted(find(stories, "a1").article_ids) == ["a1", "a2", "a3"]
    assert find(stories, "a4").article_ids == ["a4"]


def test_time_window_splits_far_apart_articles():
    arts = [art(1, "a", "verge", mins_ago=60), art(2, "a", "wired", mins_ago=60 * 40)]
    assert len(run(arts)) == 2


def test_source_posting_twice_counts_once():
    arts = [art(1, "a", "verge", 2.0), art(2, "a", "verge", 2.0, mins_ago=30), art(3, "a", "wired")]
    s = run(arts)[0]
    assert len(s.article_ids) == 3
    assert s.outlet_count == 2
    assert s.outlets == ["Verge", "Wired"]
    twice = run([art(1, "a", "verge", 2.0), art(2, "a", "verge", 2.0, mins_ago=30)])[0]
    once = run([art(1, "a", "verge", 2.0)])[0]  # an outlet counts from its FIRST article on the story
    assert twice.outlet_count == 1
    assert twice.score == pytest.approx(once.score, rel=0.02)


def test_lead_and_first_reported():
    arts = [
        art(1, "a", "blog", 0.5, mins_ago=120, title="[a] Blog got it first"),
        art(2, "a", "reuters", 3.0, mins_ago=60, title="[a] Reuters version"),
        art(3, "a", "bloomberg", 3.0, mins_ago=30, title="[a] Bloomberg version"),
    ]
    s = run(arts)[0]
    assert s.lead_article_id == "a2"  # highest weight, tie -> earliest
    assert s.headline == s.original_headline == "[a] Reuters version"
    assert s.source_name == "Reuters"
    assert s.first_reported_by == "Blog"
    assert s.id == "a1"
    assert s.outlets[-1] == "Blog"


def test_stable_ids_and_first_seen():
    first = run([art(2, "a", "verge", mins_ago=60), art(3, "a", "wired", mins_ago=50)])
    assert first[0].id == "a2"
    first[0].first_seen = NOW - timedelta(hours=5)
    # an older article arrives late (feed lag): id and first_seen stay put
    late = art(1, "a", "ars", mins_ago=90)
    second = run([late, art(2, "a", "verge", mins_ago=60), art(3, "a", "wired", mins_ago=50)], previous=first)
    s = find(second, "a1")
    assert s.id == "a2"
    assert s.first_seen == NOW - timedelta(hours=5)


def test_pulse_buckets():
    arts = [art(1, "a", "x", mins_ago=5), art(2, "a", "y", mins_ago=10), art(3, "a", "z", mins_ago=110),
            art(4, "a", "w", mins_ago=200)]
    s = run(arts)[0]
    assert s.pulse == [1, 0, 0, 0, 0, 0, 0, 2]


def test_many_big_outlets_beat_one_small_blog():
    arts = [art(1, "a", "blog", 0.5, mins_ago=5)] + [art(10 + i, "b", f"big{i}", 2.0, mins_ago=90) for i in range(4)]
    stories = run(arts)
    assert len(stories[0].article_ids) == 4
    assert stories[-1].article_ids == ["a1"]


def test_old_story_decays():
    arts = [art(i, "a", f"o{i}", 2.0, mins_ago=60 * 20) for i in range(3)] + \
           [art(10 + i, "b", f"n{i}", 2.0, mins_ago=30) for i in range(3)]
    stories = run(arts)
    assert "a10" in stories[0].article_ids
    assert stories[0].score > 5 * stories[1].score


def test_topics_and_description():
    long = "First sentence is here. " + "word " * 80
    arts = [art(1, "a", "x", topics=("ai", "chips"), summary=long), art(2, "a", "y", topics=("chips",)),
            art(3, "a", "z", topics=("chips", "policy"))]
    s = run(arts)[0]
    assert s.topics[0] == "chips" and set(s.topics) == {"ai", "chips", "policy"}
    assert len(s.description) <= 221


def test_trim_text():
    assert cluster.trim_text("Short.") == "Short."
    t = cluster.trim_text("One two three. " * 30, 100)
    assert len(t) <= 100 and t.endswith(".")
    t = cluster.trim_text("word " * 100, 50)
    assert t.endswith("…") and len(t) <= 51


def test_embedding_cache_only_embeds_new(tmp_store):
    calls = tmp_store
    arts = [art(1, "a", "x"), art(2, "b", "y")]
    run(arts)
    run(arts + [art(3, "c", "z")])
    assert [len(c) for c in calls] == [2, 1]
    assert (store.ROOT / ".cache" / "embeddings-baai-bge-small-en-v1-5.npz").exists()


def test_main_roundtrip():
    store.save_articles([art(1, "a", "x"), art(2, "a", "y")])
    cluster.main()
    stories = store.load_stories()
    assert len(stories) == 1 and stories[0].outlet_count == 2


def test_no_chaining_through_centroid():
    # A ~ B and B ~ C but A !~ C: single linkage would chain all three
    def at(deg):
        v = np.zeros(DIM)
        v[0], v[1] = np.cos(np.radians(deg)), np.sin(np.radians(deg))
        return v

    vecs = cluster._normalise(np.stack([at(0), at(35), at(70)]).astype(np.float32))
    assert vecs[0] @ vecs[1] > 0.8 and vecs[1] @ vecs[2] > 0.8 and vecs[0] @ vecs[2] < 0.8
    arts = [art(1, "a", "x", mins_ago=30), art(2, "a", "y", mins_ago=20), art(3, "a", "z", mins_ago=10)]
    groups = cluster.group(arts, vecs, threshold=0.8)
    assert max(len(g) for g in groups) <= 2


def test_fixture_loads_and_clusters_with_fake_vectors():
    import json
    from pathlib import Path

    raw = json.loads((Path(__file__).parent / "fixtures" / "articles_sample.json").read_text())
    arts = [Article(**r) for r in raw]
    events = sorted({r["_event"] for r in raw})
    onehot = {e: np.eye(len(events))[k] for k, e in enumerate(events)}
    vecs = cluster._normalise(np.stack([onehot[r["_event"]] for r in raw]).astype(np.float32))
    now = max(a.fetched for a in arts)
    stories = cluster.cluster_articles(arts, now=now, vecs=vecs)
    # perfect vectors: every labelled event becomes exactly one story
    assert len(stories) == len(events)
    assert all(s.outlet_count == len({a.source_id for a in arts if a.id in s.article_ids}) for s in stories)


def test_newer_story_with_more_outlets_ranks_higher():
    """Owner rule: more outlets + newer must beat fewer outlets + older; prestige only nudges."""
    old_few = [art(i, "c", src, 3.0, mins_ago=600) for i, src in enumerate(["reuters", "ft", "nyt"])]
    new_many = [art(10 + i, "d", src, 1.0, mins_ago=120) for i, src in enumerate(["v", "w", "x", "y", "z"])]
    stories = run(old_few + new_many)
    assert set(stories[0].article_ids) == {f"a{10 + i}" for i in range(5)}


def test_stale_story_fades():
    fresh = [art(i, "e", src, mins_ago=60) for i, src in enumerate(["p", "q", "r"])]
    stale = [art(10 + i, "f", src, mins_ago=60 * 14) for i, src in enumerate(["s", "t", "u", "v", "w", "x"])]
    stories = run(fresh + stale)
    assert set(stories[0].article_ids) == {"a0", "a1", "a2"}
