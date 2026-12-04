"""Rewrite stage: replace clickbait headlines with plain, specific ones (Claude API).

Reads data/stories.json + data/rewrites.json (+ data/articles.json for context),
writes both back. Optional: without ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN, or with
`rewrite: false` in config/site.yml, it logs "rewrite skipped" and returns.

The prompt is built from config/site.yml: the subject, the language headlines are written
in, and the kinds of names a good headline should contain (`entities`).

- Only stories that will be shown are considered: top SHOWN_TOP by score plus the
  SHOWN_NEWEST newest (by first_seen).
- Cache: data/rewrites.json keyed by sha1(lead_article_id + "|" + original_headline).
  Only uncached stories are sent; cached results are applied to every story each
  run; entries older than CACHE_DAYS are pruned.
- Requests: BATCH_SIZE stories per call via `client.messages.parse` with a Pydantic
  output model, effort "low", stable system prompt (cache_control set, though it is
  below the minimum cacheable size today), volatile story data in the user message.
- Model: env TOMOPRESS_MODEL, else site.yml `model` (default "claude-haiku-5-5"). No
  thinking/sampling params.
- Without a key, cached rewrites are still applied (nothing is sent).
- Token totals are logged with an estimated cost (an upper bound: cache reads are
  priced as normal input).
- Failure handling: a refusal keeps the original headlines for that batch (and is
  cached as "not clickbait" so it is not resent every run); rate-limit/API/network
  errors are logged and the batch is skipped (retried next run). Never raises.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from datetime import timedelta

import anthropic
from pydantic import BaseModel

from . import config, store
from .models import Article, Rewrite, Story, utcnow

log = logging.getLogger("tomopress.rewrite")

DEFAULT_MODEL = "claude-haiku-5-5"
SHOWN_TOP = 40
SHOWN_NEWEST = 25
BATCH_SIZE = 10
MAX_CONTEXT_TITLES = 4
CACHE_DAYS = 3
MAX_HEADLINE = 110
MAX_DESCRIPTION = 220
MAX_TOKENS = 8000

# $ per million tokens (input, output)
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-opus-5-5": (4.00, 20.00),
}

LANGUAGE_NAMES = {
    "en": "English", "de": "German", "fr": "French", "es": "Spanish", "pt": "Portuguese",
    "it": "Italian", "nl": "Dutch", "sv": "Swedish", "da": "Danish", "nb": "Norwegian",
    "no": "Norwegian", "fi": "Finnish", "pl": "Polish", "cs": "Czech", "tr": "Turkish",
    "ru": "Russian", "uk": "Ukrainian", "el": "Greek", "ar": "Arabic", "he": "Hebrew",
    "fa": "Persian", "hi": "Hindi", "ja": "Japanese", "ko": "Korean", "zh": "Chinese",
    "id": "Indonesian", "vi": "Vietnamese", "th": "Thai",
}

SYSTEM_PROMPT_TEMPLATE = """\
You edit headlines for a news front page about {subject}. It lists one headline and one \
short description per story. Readers should understand the news from the headline alone. \
Write headlines and descriptions in {language}.

For each story you receive its id, lead source, original headline, lead summary, and \
headlines from other outlets covering the same event. Return one result per story id.

clickbait: true if the original headline withholds the subject or the key fact, teases \
("here's why", "you won't believe", "this changes everything", "what you need to know"), \
leans on a vague "this"/"it"/"they" instead of naming the thing, or is phrased as a \
question. Otherwise false. A plain, informative headline is not clickbait even if dull.

headline:
- If clickbait is false, return the original headline exactly, unchanged.
- If clickbait is true, write ONE plain declarative sentence that names the \
{entities} involved. Aim for 14 words or fewer; never more than \
110 characters. Present tense, sentence case, no trailing period, no hype words \
(e.g. "huge", "massive", "game-changing", "shocking", "finally").
- Use only facts stated in the provided texts. Never invent names, numbers or outcomes. \
If the texts do not reveal the key fact, name what they do reveal.

description: 1-2 sentences, at most 220 characters, that ADD facts beyond the headline: \
who said it, how much, when, what happens next. Never restate the headline. Neutral tone, \
only facts from the provided texts. If the texts contain nothing beyond the headline, \
return an empty string."""


def system_prompt(site: config.SiteConfig | None = None) -> str:
    """The rewrite instructions for this site (subject, language, entity types from site.yml)."""
    site = site or config.load().site
    language = LANGUAGE_NAMES.get(site.lang, site.language)
    return SYSTEM_PROMPT_TEMPLATE.format(subject=site.subject, language=language, entities=site.entities)


class StoryRewrite(BaseModel):
    id: str
    clickbait: bool
    headline: str
    description: str


class RewriteBatch(BaseModel):
    stories: list[StoryRewrite]


def cache_key(story: Story) -> str:
    return hashlib.sha1(f"{story.lead_article_id}|{story.original_headline}".encode()).hexdigest()


def has_api_key() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def make_client() -> anthropic.Anthropic:
    return anthropic.Anthropic(max_retries=3, timeout=120)


def shown_stories(stories: list[Story]) -> list[Story]:
    top = sorted(stories, key=lambda s: -s.score)[:SHOWN_TOP]
    newest = sorted(stories, key=lambda s: s.first_seen, reverse=True)[:SHOWN_NEWEST]
    # The site's "Just in" rail and Latest page order by last_updated, so cover those too.
    updated = sorted(stories, key=lambda s: s.last_updated, reverse=True)[:SHOWN_NEWEST]
    return list({s.id: s for s in top + newest + updated}.values())


def apply_rewrite(story: Story, rw: Rewrite) -> None:
    if rw.clickbait and rw.headline and rw.headline != story.original_headline:
        story.headline = rw.headline
        story.rewritten = True
    else:
        story.headline = story.original_headline
        story.rewritten = False
    if rw.description:
        story.description = rw.description


def _clean_headline(h: str) -> str:
    h = " ".join(h.split()).strip().strip('"“”')
    return re.sub(r"(?<!\.)\.$", "", h).strip()


def _clean_description(d: str) -> str:
    d = " ".join(d.split()).strip()
    if len(d) > MAX_DESCRIPTION + 40:  # hard ceiling; small overshoots are tolerated
        from .cluster import trim_text

        d = trim_text(d, MAX_DESCRIPTION)
    return d


def story_payload(story: Story, articles: dict[str, Article]) -> dict:
    lead = articles.get(story.lead_article_id)
    others, seen = [], {story.source_name}
    for aid in story.article_ids:
        a = articles.get(aid)
        if not a or a.id == story.lead_article_id or a.source_name in seen:
            continue
        seen.add(a.source_name)
        others.append(f"{a.source_name}: {a.title}")
        if len(others) >= MAX_CONTEXT_TITLES:
            break
    return {
        "id": story.id,
        "lead_source": story.source_name,
        "original_headline": story.original_headline,
        "lead_summary": (lead.summary if lead else story.description)[:600],
        "other_headlines": others,
    }


def build_user_message(batch: list[Story], articles: dict[str, Article]) -> str:
    data = [story_payload(s, articles) for s in batch]
    return (
        f"Stories ({len(data)}), as JSON. Return exactly one result per id.\n\n"
        + json.dumps(data, ensure_ascii=False, indent=1)
    )


class Usage:
    def __init__(self) -> None:
        self.input = 0
        self.output = 0
        self.requests = 0

    def add(self, usage) -> None:
        if usage is None:
            return
        self.requests += 1
        self.input += (getattr(usage, "input_tokens", 0) or 0) + (getattr(usage, "cache_read_input_tokens", 0) or 0) \
            + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
        self.output += getattr(usage, "output_tokens", 0) or 0

    def cost(self, model: str) -> float:
        pin, pout = PRICES.get(model, PRICES["claude-opus-5-5"])
        return self.input / 1e6 * pin + self.output / 1e6 * pout


def rewrite_batch(client, model: str, batch: list[Story], articles: dict[str, Article],
                  usage: Usage) -> dict[str, Rewrite] | None:
    """One API call. Returns new cache entries, or None if the batch was skipped."""
    try:
        resp = client.messages.parse(
            model=model,
            max_tokens=MAX_TOKENS,
            system=[{"type": "text", "text": system_prompt(), "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": build_user_message(batch, articles)}],
            output_format=RewriteBatch,
            output_config={"effort": "low"},
        )
    except anthropic.RateLimitError as e:
        log.warning("rewrite batch skipped: rate limited (%s)", e)
        return None
    except anthropic.APIStatusError as e:
        log.warning("rewrite batch skipped: API error %s (%s)", e.status_code, e)
        return None
    except anthropic.APIConnectionError as e:
        log.warning("rewrite batch skipped: connection error (%s)", e)
        return None

    usage.add(getattr(resp, "usage", None))
    now = utcnow()
    out: dict[str, Rewrite] = {}
    if resp.stop_reason == "refusal":
        log.warning("rewrite batch refused; keeping original headlines for %d stories", len(batch))
        for s in batch:
            out[cache_key(s)] = Rewrite(key=cache_key(s), clickbait=False, headline=s.original_headline,
                                        description="", model=model, created=now)
        return out
    parsed = getattr(resp, "parsed_output", None)
    if parsed is None:
        log.warning("rewrite batch skipped: no parsed output (stop_reason=%s)", resp.stop_reason)
        return None

    by_id = {r.id: r for r in parsed.stories}
    for s in batch:
        r = by_id.get(s.id)
        if r is None:
            continue  # model skipped it; retried next run
        headline = _clean_headline(r.headline) if r.clickbait else s.original_headline
        clickbait = r.clickbait
        if not headline or len(headline) > MAX_HEADLINE + 30:
            headline, clickbait = s.original_headline, False
        out[cache_key(s)] = Rewrite(key=cache_key(s), clickbait=clickbait and headline != s.original_headline,
                                    headline=headline, description=_clean_description(r.description),
                                    model=model, created=now)
    return out


def main() -> None:
    stories = store.load_stories()
    cache = store.load_rewrites()
    site = config.load().site
    if not has_api_key() or not site.rewrite:
        log.info("rewrite skipped: %s", "turned off in site.yml" if not site.rewrite else "no API key")
        if stories and cache:  # still show what was already paid for
            for s in stories:
                if (rw := cache.get(cache_key(s))):
                    apply_rewrite(s, rw)
            store.save_stories(stories)
        return
    if not stories:
        log.info("rewrite: no stories")
        return
    model = os.environ.get("TOMOPRESS_MODEL") or site.model or DEFAULT_MODEL
    cutoff = utcnow() - timedelta(days=CACHE_DAYS)
    cache = {k: v for k, v in cache.items() if v.created >= cutoff}

    todo = [s for s in shown_stories(stories) if cache_key(s) not in cache]
    usage = Usage()
    if todo:
        articles = {a.id: a for a in store.load_articles()}
        client = make_client()
        for i in range(0, len(todo), BATCH_SIZE):
            got = rewrite_batch(client, model, todo[i:i + BATCH_SIZE], articles, usage)
            if got:
                cache.update(got)
                store.save_rewrites(cache)  # persist progress batch by batch

    applied = rewritten = 0
    for s in stories:
        rw = cache.get(cache_key(s))
        if rw:
            apply_rewrite(s, rw)
            applied += 1
            rewritten += s.rewritten
    store.save_stories(stories)
    store.save_rewrites(cache)
    log.info("rewrite: %d sent in %d requests, %d cached applied, %d rewritten; tokens in=%d out=%d, est. cost $%.4f (%s)",
             len(todo), usage.requests, applied, rewritten, usage.input, usage.output, usage.cost(model), model)
