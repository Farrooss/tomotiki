"""Shared data model for the tomopress pipeline.

Every stage reads and writes these types through tomopress.store. Changing a
field here is a contract change: update docs/ARCHITECTURE.md and every stage.

Pipeline:  collect -> cluster/rank -> rewrite -> build
Files:     data/articles.json  (list[Article], rolling 48h window)
           data/stories.json   (list[Story], current ranked clusters)
           data/rewrites.json  (dict[str, Rewrite], cache keyed by Rewrite.key)
           site/               (generated HTML/RSS, never committed)
"""

from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Source(BaseModel):
    """One RSS/Atom feed (built from config/sources.yml by tomopress.config)."""

    id: str                      # short slug, e.g. "theverge"
    name: str                    # display name, e.g. "The Verge"
    feed: str                    # feed URL
    weight: float = 1.0          # importance, 0.5 (minor blog) .. 3.0 (wire/major outlet)
    topics: list[str] = Field(default_factory=list)  # default topics, e.g. ["ai"]
    enabled: bool = True
    kind: str = "news"           # "news" is clustered and ranked; "blog" is listed separately
    require: str = ""            # regex an article must match to be kept ("" = keep all)
    exclude: str = ""            # regex that drops an article


class Article(BaseModel):
    """One item from one feed, normalised."""

    id: str                      # sha1 of canonical URL (see collect.canonical_url)
    url: str                     # canonical URL, tracking params stripped
    title: str                   # original headline as published, whitespace-normalised
    summary: str = ""            # plain text, HTML stripped, <= 600 chars
    source_id: str
    source_name: str
    source_weight: float = 1.0
    kind: str = "news"
    topics: list[str] = Field(default_factory=list)
    published: datetime          # UTC; falls back to fetched time if feed has none
    fetched: datetime            # UTC, first time we saw it


class Story(BaseModel):
    """A cluster of articles about the same event, ranked."""

    id: str                      # stable: id of the earliest article in the cluster
    article_ids: list[str]
    lead_article_id: str         # article whose headline/link is shown (highest-weight source, then earliest)
    url: str                     # lead article URL
    source_name: str             # lead source
    first_reported_by: str       # source of the earliest article
    original_headline: str       # lead article's title as published
    headline: str                # what we display (rewritten if clickbait, else original)
    rewritten: bool = False
    description: str = ""        # 1-2 sentences that add facts beyond the headline
    outlets: list[str] = Field(default_factory=list)   # distinct source names, most important first
    outlet_count: int = 1
    topics: list[str] = Field(default_factory=list)
    score: float = 0.0           # ranking score, higher = more important
    first_seen: datetime
    last_updated: datetime
    pulse: list[int] = Field(default_factory=list)     # articles per 15-min bucket, oldest..newest, len 8 (2h)


class Rewrite(BaseModel):
    """Cached LLM output for one story's lead headline."""

    key: str                     # sha1 of (lead article id + original headline)
    clickbait: bool
    headline: str                # plain, specific headline (== original if not clickbait)
    description: str
    model: str
    created: datetime
