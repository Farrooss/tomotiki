"""Cluster stage: group articles about the same event into ranked Stories.

Reads data/articles.json (+ previous data/stories.json), writes data/stories.json.

Embeddings
----------
fastembed (ONNX, CPU) on ``title + ". " + summary[:300]``; the model comes from
config/site.yml (``embedding_model: auto`` = ``BAAI/bge-small-en-v1.5`` for English,
``paraphrase-multilingual-MiniLM-L12-v2`` for any other language). L2-normalised so a dot
product is cosine similarity. Vectors are cached by article id in
``.cache/embeddings-<model>.npz`` so a run only embeds new articles; the model itself is
cached in ``.cache/fastembed``. Tests replace ``embed_texts``.

Clustering (average linkage with a pairwise floor)
--------------------------------------------------
1. Walk articles oldest -> newest. Each article joins the existing cluster with
   the highest MEAN cosine similarity to its members (dot product with the
   unnormalised mean vector) if that mean is >= THRESHOLD, no single member is
   below THRESHOLD - PAIR_SLACK, and the cluster's time span stays <= the pace's span.
   Otherwise it starts a new cluster.
2. Merge pass: repeatedly merge the pair of clusters with the highest mean
   cross-pair similarity while it is >= THRESHOLD, under the same floor and
   span rules. This fixes order effects (two early articles that started
   separate clusters).

Why: comparing with a *normalised* centroid inflates similarity as a cluster
grows more diverse (cos to mean/|mean| = mean-sim/|mean|), which on real feeds
snowballed whole topics ("everything Nvidia today") into 200-article blobs.
Plain mean similarity (average linkage) has no such inflation, and the
pairwise floor stops loosely-related hitchhikers (complete-linkage-ish), so
there is no single-linkage chaining either.

THRESHOLD comes from site.yml `threshold` or env TOMOPRESS_THRESHOLD; the default `auto` takes
the model's base (0.74 for bge-small-en) and raises it for narrow subjects, measured as the
length of the mean article vector (config.auto_threshold): a one-club football site, where every
article shares "Manchester United", needs ~0.78. PAIR_SLACK is 0.10. The English value was tuned on
2,314 real articles (Dec 2026): 0.72 merged topic blobs ("Gemini anything"),
0.77+ split single events across several stories. bge-small similarities: random
tech pairs ~0.47, same-company-different-event up to ~0.72, same event 0.75-0.95.

Story fields
------------
- id: id of the previous run's story whose id is still a member (largest overlap
  wins), else the earliest article's id. first_seen is carried over from any
  overlapping previous story (earliest wins), else the earliest fetch time.
- lead: highest source_weight, tie -> earliest. first_reported_by: earliest article.
- outlets: distinct source names, by weight desc. A source posting twice counts once.
- topics: detected per article from its own text (tomopress/topics.py + config/topics.yml), kept if shared by >=30% of members.
- pulse: articles per 15-min bucket over the last 2h, 8 buckets, oldest -> newest.
- headline = original_headline = lead title; description = lead summary trimmed
  to ~220 chars (the rewrite stage may replace both).

Owner edits (config/edits.yml, tomopress/edits.py): `block` drops articles before grouping;
`split` and `merge` change the groups before stories are built.

An article's time is min(published, fetched) (guards against future-dated feeds).

Ranking score
-------------
Each distinct outlet adds heat that fades with the age of ITS first article on the story
(H = half-life, S = stale-after, SH = stale half-life; all from the pace in site.yml,
"fast" = 12h / 6h / 6h):

    w'(source) = 1 + (weight - 1) * D             # D = pace weight_damp: fast 0.15 (3.0 wire -> 1.3)
    heat       = sum over distinct sources of  w' * 0.5 ** (hours since that source's first article / H)
    stale      = 0.5 ** (max(0, hours since the story's NEWEST article - S) / SH)
    score      = heat * stale

With few sources (a small niche) most stories have one outlet; the same formula then ranks
them by recency and source weight, which is what a reader expects.

Why (tomotiki owner feedback, 2026-12-03): the old formula (W**0.8 * decay-from-newest * velocity) let
a few prestige outlets, or one fresh straggler article, push older and smaller stories above
newer stories with more outlets. Now the number of outlets matters most, newer coverage counts
more than older coverage, source prestige only nudges, and a story with no new coverage for
6h+ fades quickly. On live data this cut "newer story with more outlets ranked below an older
one with fewer" pairs in the top 30 from 11 to 5 (the rest are near-ties).
Stories are sorted by score and the top MAX_STORIES are kept.
"""

from __future__ import annotations

import logging
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import numpy as np

from . import config, store
from .topics import story_topics
from .edits import Edits, regroup
from .edits import load_active as load_edits
from .models import Article, Story, utcnow

log = logging.getLogger("tomopress.cluster")

PAIR_SLACK = 0.10  # every member pair must still be >= THRESHOLD - PAIR_SLACK
MAX_STORIES = 200
PULSE_BUCKETS = 8
PULSE_STEP = timedelta(minutes=15)
DESCRIPTION_MAX = 220


# --------------------------------------------------------------------------- embeddings

def model_name() -> str:
    return config.load().site.embedding


_last_threshold: float | None = None


def narrowness(vecs: np.ndarray) -> float:
    """Length of the mean normalised vector: ~0.7 for a broad subject, ~0.8+ for one club."""
    if vecs.ndim != 2 or len(vecs) == 0:
        return 0.0
    return float(np.linalg.norm(vecs.mean(axis=0)))


def similarity_threshold(vecs: np.ndarray | None = None) -> float:
    """The fixed threshold from config, or (threshold: auto) one measured from the articles."""
    fixed = config.load().site.similarity_threshold
    if fixed is not None:
        return fixed
    model = model_name()
    if vecs is None or len(vecs) < 20:   # too few articles to measure: use the model's base
        return config.THRESHOLDS.get(model, config.DEFAULT_THRESHOLD)
    return config.auto_threshold(model, narrowness(vecs))


def _pace():
    return config.load().site.pace_settings


def span() -> timedelta:
    """Max time between a story's first and last article."""
    return timedelta(hours=_pace().span_h)


_models: dict = {}


def cache_dir():
    return store.ROOT / ".cache"


def embed_texts(texts: list[str]) -> np.ndarray:
    """Embed texts with fastembed. Replaced in tests with a fake."""
    name = model_name()
    if name not in _models:
        from fastembed import TextEmbedding

        _models[name] = TextEmbedding(name, cache_dir=str(cache_dir() / "fastembed"))
    return np.array(list(_models[name].embed(texts)), dtype=np.float32)


def _cache_file():
    """One vector cache per model: switching models must not mix vector spaces."""
    slug = re.sub(r"[^a-z0-9]+", "-", model_name().lower()).strip("-")
    return cache_dir() / f"embeddings-{slug}.npz"


def article_text(a: Article) -> str:
    return f"{a.title}. {a.summary[:300]}"


def _normalise(m: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return (m / n).astype(np.float32)


def get_vectors(articles: list[Article]) -> np.ndarray:
    """Normalised embedding per article (rows aligned with `articles`), cached on disk."""
    path = _cache_file()
    cached: dict[str, np.ndarray] = {}
    if path.exists():
        try:
            with np.load(path, allow_pickle=False) as z:
                cached = dict(zip(z["ids"].tolist(), z["vecs"]))
        except Exception:  # corrupt cache: rebuild
            log.warning("embedding cache unreadable; rebuilding")
    missing = [a for a in articles if a.id not in cached]
    if missing:
        vecs = _normalise(np.asarray(embed_texts([article_text(a) for a in missing]), dtype=np.float32))
        for a, v in zip(missing, vecs):
            cached[a.id] = v
    log.info("embeddings: %d cached, %d new", len(articles) - len(missing), len(missing))
    if not articles:
        return np.zeros((0, 0), dtype=np.float32)
    out = _normalise(np.stack([cached[a.id] for a in articles]))
    if missing or len(cached) != len(articles):
        path.parent.mkdir(parents=True, exist_ok=True)
        ids = np.array([a.id for a in articles])
        tmp = path.with_name(path.stem + ".tmp.npz")
        np.savez(tmp, ids=ids, vecs=out)
        tmp.replace(path)
    return out


# --------------------------------------------------------------------------- clustering


def atime(a: Article) -> datetime:
    return min(a.published, a.fetched)


@dataclass
class _Cluster:
    members: list[int] = field(default_factory=list)
    vsum: np.ndarray | None = None
    t_min: datetime | None = None
    t_max: datetime | None = None

    def add(self, i: int, v: np.ndarray, t: datetime) -> None:
        self.members.append(i)
        self.vsum = v.copy() if self.vsum is None else self.vsum + v
        self.t_min = t if self.t_min is None else min(self.t_min, t)
        self.t_max = t if self.t_max is None else max(self.t_max, t)

    def centroid(self) -> np.ndarray:
        """Unnormalised mean vector: v @ centroid == mean cosine similarity to members."""
        return self.vsum / len(self.members)


def group(articles: list[Article], vecs: np.ndarray, threshold: float | None = None) -> list[list[int]]:
    """Return clusters as lists of indices into `articles`."""
    thr = similarity_threshold(vecs) if threshold is None else threshold
    window = span()
    order = sorted(range(len(articles)), key=lambda i: atime(articles[i]))
    clusters: list[_Cluster] = []
    cents = np.zeros((len(articles), vecs.shape[1] if vecs.ndim == 2 else 0), dtype=np.float32)
    for i in order:
        t = atime(articles[i])
        best = -1
        if clusters:
            sims = cents[: len(clusters)] @ vecs[i]
            cand = np.nonzero(sims >= thr)[0]
            for j in cand[np.argsort(-sims[cand])]:
                c = clusters[j]
                if (max(c.t_max, t) - min(c.t_min, t) <= window
                        and float((vecs[c.members] @ vecs[i]).min()) >= thr - PAIR_SLACK):
                    best = int(j)
                    break
        if best < 0:
            best = len(clusters)
            clusters.append(_Cluster())
        clusters[best].add(i, vecs[i], t)
        cents[best] = clusters[best].centroid()

    # merge pass: best pair first, until nothing is above threshold
    k = len(clusters)
    if k > 1:
        C = cents[:k].copy()
        S = C @ C.T
        np.fill_diagonal(S, -1.0)
        dead = np.zeros(k, dtype=bool)
        while True:
            idx = int(np.argmax(S))
            a, b = divmod(idx, k)
            if S[a, b] < thr:
                break
            ca, cb = clusters[a], clusters[b]
            if not _compatible(ca, cb, vecs, thr):
                S[a, b] = S[b, a] = -1.0
                continue
            for m in cb.members:
                ca.add(m, vecs[m], atime(articles[m]))
            dead[b] = True
            S[b, :] = S[:, b] = -1.0
            C[a] = ca.centroid()
            row = C @ C[a]
            row[dead] = -1.0
            row[row < thr] = -1.0
            S[a, :] = S[:, a] = row
            S[a, a] = -1.0
        return [clusters[i].members for i in range(k) if not dead[i]]
    return [c.members for c in clusters]


def _span(a: _Cluster, b: _Cluster) -> timedelta:
    return max(a.t_max, b.t_max) - min(a.t_min, b.t_min)


def _compatible(a: _Cluster, b: _Cluster, vecs: np.ndarray, thr: float) -> bool:
    """Merged span stays within the pace's span and no cross pair is below thr - PAIR_SLACK."""
    if _span(a, b) > span():
        return False
    return float((vecs[a.members] @ vecs[b.members].T).min()) >= thr - PAIR_SLACK


# --------------------------------------------------------------------------- stories


def trim_text(text: str, limit: int = DESCRIPTION_MAX) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s|$)", cut)]
    if ends and ends[-1] >= limit * 0.5:
        return cut[: ends[-1]].strip()
    sp = cut.rfind(" ")
    if sp > limit * 0.5:
        cut = cut[:sp]
    return cut.rstrip(" ,;:-") + "…"


def pulse(times: list[datetime], now: datetime) -> list[int]:
    start = now - PULSE_STEP * PULSE_BUCKETS
    out = [0] * PULSE_BUCKETS
    for t in times:
        if start <= t <= now:
            k = min(int((t - start) / PULSE_STEP), PULSE_BUCKETS - 1)
            out[k] += 1
    return out


def score(members: list[Article], now: datetime) -> float:
    """Decayed sum of distinct outlets (see module docstring)."""
    first_by_source: dict[str, tuple[datetime, float]] = {}
    for a in members:
        t = atime(a)
        prev = first_by_source.get(a.source_id)
        if prev is None or t < prev[0]:
            first_by_source[a.source_id] = (t, a.source_weight)
    pace = _pace()
    heat = 0.0
    for t, w in first_by_source.values():
        age_h = max(0.0, (now - t).total_seconds() / 3600)
        heat += (1 + (w - 1) * pace.weight_damp) * 0.5 ** (age_h / pace.half_life_h)
    newest_h = max(0.0, (now - max(atime(a) for a in members)).total_seconds() / 3600)
    stale = 0.5 ** (max(0.0, newest_h - pace.stale_after_h) / pace.stale_half_life_h)
    return heat * stale


def build_story(members: list[Article], previous: dict[str, Story], prev_by_article: dict[str, Story], now: datetime) -> Story:
    by_time = sorted(members, key=lambda a: (atime(a), a.id))
    earliest = by_time[0]
    lead = sorted(by_time, key=lambda a: -a.source_weight)[0]  # stable sort keeps earliest on ties

    ids = {a.id for a in members}
    overlap = Counter(prev_by_article[a.id].id for a in members if a.id in prev_by_article)
    story_id = earliest.id
    for pid, _ in overlap.most_common():
        if pid in ids:
            story_id = pid
            break
    first_seen = min(atime(a) for a in members)  # when the story broke (publish time), not when we fetched it
    for pid in overlap:
        first_seen = min(first_seen, previous[pid].first_seen)

    src_weight: dict[str, tuple[float, str]] = {}
    for a in members:
        w, _ = src_weight.get(a.source_id, (-1.0, ""))
        if a.source_weight > w:
            src_weight[a.source_id] = (a.source_weight, a.source_name)
    outlets = [name for _, (w, name) in sorted(src_weight.items(), key=lambda kv: (-kv[1][0], kv[1][1]))]
    outlets = list(dict.fromkeys(outlets))

    topics = story_topics(by_time)  # detected from the articles' own text, see topics.py

    return Story(
        id=story_id,
        article_ids=[a.id for a in by_time],
        lead_article_id=lead.id,
        url=lead.url,
        source_name=lead.source_name,
        first_reported_by=earliest.source_name,
        original_headline=lead.title,
        headline=lead.title,
        rewritten=False,
        description=trim_text(lead.summary),
        outlets=outlets,
        outlet_count=len(outlets),
        topics=topics,
        score=round(score(members, now), 6),
        first_seen=first_seen,
        last_updated=max(atime(a) for a in members),
        pulse=pulse([atime(a) for a in members], now),
    )


def cluster_articles(articles: list[Article], previous: list[Story] | None = None,
                     now: datetime | None = None, vecs: np.ndarray | None = None,
                     owner_edits: Edits | None = None) -> list[Story]:
    """owner_edits (config/edits.yml): `block` drops articles, `split`/`merge` fix the grouping."""
    now = now or utcnow()
    if not articles:
        return []
    # one entry per article id (collector dedups, but be safe); blog posts are listed
    # separately by the build stage and never clustered or ranked
    articles = list({a.id: a for a in articles if a.kind == "news"}.values())
    if owner_edits and owner_edits.block:
        keep = [i for i, a in enumerate(articles) if not owner_edits.blocked(a)]
        if vecs is not None:
            vecs = vecs[keep]
        articles = [articles[i] for i in keep]
    if not articles:
        return []
    if vecs is None:
        vecs = get_vectors(articles)
    global _last_threshold
    _last_threshold = similarity_threshold(vecs)   # remembered for the log line in main()
    prev = {s.id: s for s in previous or []}
    prev_by_article = {aid: s for s in previous or [] for aid in s.article_ids}
    groups = group(articles, vecs, threshold=_last_threshold)
    if owner_edits:
        groups = regroup(groups, articles, owner_edits)
    stories = [build_story([articles[i] for i in grp], prev, prev_by_article, now) for grp in groups]
    stories.sort(key=lambda s: (-s.score, s.id))
    return stories[:MAX_STORIES]


def debug_dump(stories: list[Story], articles: list[Article], n: int = 15) -> None:
    by_id = {a.id: a for a in articles}
    for rank, s in enumerate(stories[:n], 1):
        log.info("#%d score=%.3f outlets=%d %s | %s", rank, s.score, s.outlet_count, s.topics, s.headline)
        for aid in s.article_ids:
            a = by_id.get(aid)
            if a:
                log.info("      - [%s] %s", a.source_name, a.title)


def main() -> None:
    articles = store.load_articles()
    stories = cluster_articles(articles, store.load_stories(), owner_edits=load_edits())
    store.save_stories(stories)
    multi = sum(1 for s in stories if len(s.article_ids) > 1)
    log.info("cluster: %d articles -> %d stories (%d multi-article), model %s, threshold %.2f",
             len(articles), len(stories), multi, model_name(), _last_threshold or 0.0)
    if log.isEnabledFor(logging.DEBUG) or "--explain" in sys.argv:
        debug_dump(stories, articles)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
