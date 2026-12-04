"""Per-article topic detection from the article's own text.

Topics are defined by the site owner in config/topics.yml (slug, label, words, case_words);
with no topics file the site simply has Top + Latest and no topic pages. Matching:

    title match   -> 2 points for that topic
    summary match -> 1 point
    a topic is kept for the article at >= MIN_POINTS (so one title hit, or two summary hits)

Fallback: if no rule fires, a *specialist* source's default topics (sources with at most
SPECIALIST_MAX topics) are used; broad sources give nothing.

Story topics (cluster.build_story) = topics found in at least STORY_SHARE of the story's
articles, most common first, max 3.

`words` are case-insensitive regexes, `case_words` case-sensitive ones (acronyms like AI,
EU). Words must stand alone (not inside a longer word), except for languages written
without spaces (Chinese, Japanese, Korean, Thai ...), where plain substring matching is used.
"""

from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache

from . import config
from .models import Article

MIN_POINTS = 2
SPECIALIST_MAX = 2
STORY_SHARE = 0.3
MAX_TOPICS = 3


Patterns = dict[str, tuple[re.Pattern | None, re.Pattern | None]]


def _compile(words: list[str], flags: int, bounded: bool) -> re.Pattern | None:
    if not words:
        return None
    body = "(?:" + "|".join(words) + ")"
    return re.compile(r"(?<![\w-])" + body + r"(?![\w-])" if bounded else body, flags)


def compile_rules(rules: list[config.TopicRule], lang: str = "en") -> Patterns:
    """Compiled (case-insensitive, case-sensitive) patterns per topic slug for an explicit rule list."""
    bounded = lang.split("-")[0].lower() not in config.NO_SPACE_LANGS
    return {r.slug: (_compile(r.words, re.IGNORECASE, bounded), _compile(r.case_words, 0, bounded))
            for r in rules}


@lru_cache(maxsize=4)
def _patterns(cfg: config.Config) -> Patterns:
    return compile_rules(cfg.topics, cfg.site.lang)


def patterns() -> Patterns:
    """Patterns for the loaded config's topics."""
    return _patterns(config.load())


def _hits(text: str, pats: tuple[re.Pattern | None, re.Pattern | None]) -> bool:
    ci, cs = pats
    return bool((ci and ci.search(text)) or (cs and cs.search(text)))


def topic_points(title: str, summary: str = "", pats: Patterns | None = None) -> dict[str, int]:
    """Points per topic for one article's text (title hit = 2, summary hit = 1).

    `pats` defaults to the loaded config's topics (see compile_rules for an explicit list)."""
    points: dict[str, int] = {}
    for slug, p_ in (patterns() if pats is None else pats).items():
        p = (2 if _hits(title, p_) else 0) + (1 if summary and _hits(summary, p_) else 0)
        if p:
            points[slug] = p
    return points


def detect(article: Article, pats: Patterns | None = None, fallback: bool = True) -> list[str]:
    """Topics for one article, strongest first (max MAX_TOPICS).

    With `fallback`, a specialist source's own topics are used when no rule fires."""
    points = topic_points(article.title, article.summary, pats)
    found = [t for t, p in sorted(points.items(), key=lambda kv: -kv[1]) if p >= MIN_POINTS]
    if not found and fallback and len(article.topics) <= SPECIALIST_MAX:
        found = list(article.topics)  # specialist source fallback (e.g. a Linux blog -> open-source)
    return found[:MAX_TOPICS]


def matches(article: Article, pats: Patterns) -> list[str]:
    """Every topic whose rules reach MIN_POINTS on the article's own text (no fallback, no cap)."""
    return [t for t, p in topic_points(article.title, article.summary, pats).items() if p >= MIN_POINTS]


def story_topics(members: list[Article]) -> list[str]:
    """Topics shared by at least STORY_SHARE of a story's articles, most common first."""
    counts: Counter[str] = Counter()
    for a in members:
        counts.update(detect(a))
    if not counts:
        return []
    need = max(1, round(STORY_SHARE * len(members)))
    ranked = [t for t, n in counts.most_common() if n >= need]
    return ranked[:MAX_TOPICS] or [counts.most_common(1)[0][0]]
