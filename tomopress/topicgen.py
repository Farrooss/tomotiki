"""Topic generator: ask Claude for config/topics.yml rules, then test them on real articles.

    tomopress topics generate [--n 10] [--write] [--force]
    tomopress topics check

`generate` sends the site subject, language and ~200 recent headlines from
data/articles.json to Claude (`client.messages.parse` + a Pydantic output model, effort
low) and gets back 6-12 topics with patterns. Every returned pattern is checked: it must
compile and must not match the empty string. Slugs are slugified, de-duplicated (same slug
-> words merged) and kept clear of the site's page names (index, latest, ...).

The rules are then evaluated with the engine's own matcher (tomopress.topics: title hit 2
points, summary hit 1, keep at >= 2). Single patterns that alone match a big share of the
headlines are removed (usually the subject's own name), then whole topics that are dead
(< min_share of articles) or catch-alls (> max_share) are dropped.

`check` evaluates the existing config/topics.yml the same way and prints warnings.

Without a Claude key a site has no topics (Top + Latest only); there is no keyword-mining
fallback. Only `generate` needs ANTHROPIC_API_KEY.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import anthropic
import yaml
from pydantic import BaseModel

from . import config, store, topics
from .models import Article
from .rewrite import DEFAULT_MODEL, LANGUAGE_NAMES, Usage, has_api_key, make_client

log = logging.getLogger("tomopress.topicgen")

MAX_TITLES = 200
MAX_TOKENS = 16000
MAX_WORDS = 30          # per topic, after cleaning
MIN_TOPICS, MAX_TOPICS = 6, 12
WORD_MAX_SHARE = 0.25   # one pattern alone matching more headlines than this is too generic
# Page names the site builder uses at the top level; a topic slug must not collide with them.
RESERVED = {"index", "latest", "feed", "style", "favicon", "static", "blogs", "links", "top", "topics",
            "rss", "about", "404", "assets", "site"}

DEFAULT_HEADER = """\
Topics: the sections in the site's menu and the chips on each story.
Each topic: slug (used in the URL: /slug/), label (shown on the page),
words (case-insensitive patterns) and optional case_words (case-sensitive, for acronyms).
A title match gives 2 points, a summary match 1; an article gets a topic at 2 points.
Patterns are regular expressions: transfers? matches transfer and transfers,
injur(?:y|ies|ed) matches injury, injuries and injured; \\w* matches any word ending.
Put a pattern in single quotes if it contains ? : , # [ ] { } or starts with a symbol.
Check how well they work on real articles with: uv run tomopress topics check"""

SYSTEM_PROMPT = """\
You design the topic sections of a news website. The site covers one niche; its readers \
use topics to browse the kinds of news they care about. You get the site's subject, its \
language and a sample of real recent headlines from its sources.

Return between {lo} and {hi} topics (aim for about {n}) that a reader of THIS niche would \
browse by. Good topics are the recurring kinds of story in the niche, e.g. for a football \
club: transfers, injuries, matches, youth academy, women's team, finances; for \
birdwatching: rarities, migration, conservation, events. Avoid topics that would cover \
almost every article (the subject itself, "news", "updates") and topics that no headline \
in the sample would get.

For each topic:
- label: 1-3 words in {language}, as shown in the site menu. Sentence case.
- slug: short lowercase ASCII words joined by hyphens, for the URL.
- words: 8-25 case-insensitive patterns. Use names of people, teams, organisations, \
places, products or species that belong to the topic, plus its key terms. They are Python \
regular expressions matched as whole words, so cover inflections with simple regex, e.g. \
"transfers?", "injur(?:y|ies|ed)", "sign(?:s|ed|ing)?". Never use the subject's own name \
or words that appear in most headlines. Never use a pattern that can match an empty string \
or any word (no bare ".*" or "\\w+").
- case_words: case-sensitive patterns for acronyms only (e.g. "UEFA", "EU"); may be empty.

Write labels and patterns in {language} (patterns in the language the headlines use)."""


class GenTopicError(RuntimeError):
    """Topic generation failed (API error, refusal, unusable answer). Message is for the owner."""


# --------------------------------------------------------------------------- model output


class GeneratedTopic(BaseModel):
    slug: str
    label: str
    words: list[str]
    case_words: list[str]


class GeneratedTopics(BaseModel):
    topics: list[GeneratedTopic]


@dataclass
class TopicStats:
    slug: str
    label: str
    hits: int
    share: float                      # hits / number of articles evaluated
    samples: list[str] = field(default_factory=list)   # up to 3 matching titles


# --------------------------------------------------------------------------- cleaning


def clean_patterns(words: list[str], max_words: int = MAX_WORDS) -> list[str]:
    """Strip, de-duplicate and keep only patterns that compile and cannot match ''."""
    out: list[str] = []
    seen: set[str] = set()
    for w in words:
        w = (w or "").strip()
        if not w or w.lower() in seen:
            continue
        try:
            pat = re.compile(w)
            re.compile("(?:" + w + ")")  # also catches tricks like 'a)|(b' that break the joined form
        except re.error:
            log.info("dropped bad pattern %r", w)
            continue
        if pat.fullmatch("") or pat.fullmatch(" "):
            log.info("dropped empty-matching pattern %r", w)
            continue
        seen.add(w.lower())
        out.append(w)
        if len(out) >= max_words:
            break
    return out


def _safe_slug(slug: str, label: str) -> str:
    s = config.slugify(slug) or config.slugify(label)
    if not s:
        return ""
    if s in RESERVED:
        s = f"{s}-news"
    return s


def to_rules(generated: list[GeneratedTopic]) -> list[config.TopicRule]:
    """Turn the model's answer into valid TopicRules (bad patterns dropped, slugs made safe)."""
    by_slug: dict[str, dict] = {}
    for g in generated:
        slug = _safe_slug(g.slug, g.label)
        if not slug:
            continue
        entry = by_slug.setdefault(slug, {"slug": slug, "label": " ".join(g.label.split()), "words": [],
                                          "case_words": []})
        entry["words"] += g.words
        entry["case_words"] += g.case_words
    rules = []
    for e in by_slug.values():
        words, case_words = clean_patterns(e["words"]), clean_patterns(e["case_words"])
        if not words and not case_words:
            continue
        rules.append(config.TopicRule(slug=e["slug"], label=e["label"], words=words, case_words=case_words))
    return rules


# --------------------------------------------------------------------------- generate


def _default_model() -> str:
    env = os.environ.get("TOMOPRESS_MODEL")
    if env:
        return env
    try:
        return config.load().site.model or DEFAULT_MODEL
    except config.ConfigError:
        return DEFAULT_MODEL


def build_user_message(subject: str, language: str, titles: list[str], n: int) -> str:
    sample = list(dict.fromkeys(t.strip() for t in titles if t and t.strip()))[:MAX_TITLES]
    return (f"Subject: {subject}\nLanguage: {language}\nTopics wanted: about {n}\n\n"
            f"Recent headlines ({len(sample)}):\n" + "\n".join(f"- {t}" for t in sample))


def generate_topics(subject: str, language: str, titles: list[str], n: int = 10, client=None,
                    model: str | None = None) -> list[config.TopicRule]:
    """Ask Claude for topic rules for this niche. Raises GenTopicError on failure."""
    model = model or _default_model()
    client = client or make_client()
    lang_name = LANGUAGE_NAMES.get(language.split("-")[0].lower(), language)
    n = max(MIN_TOPICS, min(MAX_TOPICS, n))
    system = SYSTEM_PROMPT.format(lo=MIN_TOPICS, hi=MAX_TOPICS, n=n, language=lang_name)
    usage = Usage()
    try:
        resp = client.messages.parse(
            model=model,
            max_tokens=MAX_TOKENS,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": build_user_message(subject, lang_name, titles, n)}],
            output_format=GeneratedTopics,
            output_config={"effort": "low"},
        )
    except anthropic.RateLimitError as e:
        raise GenTopicError(f"Claude is rate limiting this key; try again in a minute ({e})") from e
    except anthropic.AuthenticationError as e:
        raise GenTopicError("Claude rejected the API key (check ANTHROPIC_API_KEY)") from e
    except anthropic.APIStatusError as e:
        raise GenTopicError(f"Claude API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise GenTopicError(f"could not reach the Claude API ({e})") from e
    usage.add(getattr(resp, "usage", None))
    log.info("topics: tokens in=%d out=%d, est. cost $%.4f (%s)", usage.input, usage.output, usage.cost(model), model)
    if resp.stop_reason == "refusal":
        raise GenTopicError("Claude declined to suggest topics for this subject")
    parsed = getattr(resp, "parsed_output", None)
    if parsed is None:
        raise GenTopicError(f"Claude returned no usable topics (stop_reason={resp.stop_reason})")
    rules = to_rules(parsed.topics)
    if not rules:
        raise GenTopicError("Claude's topics had no usable patterns")
    return rules


# --------------------------------------------------------------------------- evaluate / prune


def evaluate(rules: list[config.TopicRule], articles: list[Article], lang: str = "en") -> list[TopicStats]:
    """Hits per topic on real articles, with the engine's matcher (no specialist fallback)."""
    pats = topics.compile_rules(rules, lang)
    stats = {r.slug: TopicStats(r.slug, r.label, 0, 0.0) for r in rules}
    for a in articles:
        for slug in topics.matches(a, pats):
            s = stats[slug]
            s.hits += 1
            if len(s.samples) < 3:
                s.samples.append(a.title)
    total = len(articles)
    for s in stats.values():
        s.share = s.hits / total if total else 0.0
    return list(stats.values())


def untopiced_share(rules: list[config.TopicRule], articles: list[Article], lang: str = "en") -> float:
    """Share of articles that get no topic from these rules."""
    if not articles:
        return 0.0
    pats = topics.compile_rules(rules, lang)
    return sum(1 for a in articles if not topics.matches(a, pats)) / len(articles)


def drop_generic_words(rules: list[config.TopicRule], articles: list[Article], lang: str = "en",
                       max_share: float = WORD_MAX_SHARE) -> tuple[list[config.TopicRule], list[str]]:
    """Remove single patterns that alone match more than max_share of the titles."""
    if not articles:
        return rules, []
    titles = [a.title for a in articles]
    bounded = lang.split("-")[0].lower() not in config.NO_SPACE_LANGS
    out, reasons = [], []
    for r in rules:
        keep: dict[str, list[str]] = {"words": [], "case_words": []}
        for kind, flags in (("words", re.IGNORECASE), ("case_words", 0)):
            for w in getattr(r, kind):
                pat = topics._compile([w], flags, bounded)
                share = sum(1 for t in titles if pat.search(t)) / len(titles)
                if share > max_share:
                    reasons.append(f"{r.slug}: dropped pattern {w!r} (matches {share:.0%} of headlines)")
                else:
                    keep[kind].append(w)
        if keep["words"] or keep["case_words"]:
            out.append(r.model_copy(update=keep))
        else:
            reasons.append(f"{r.slug}: dropped (every pattern was too generic)")
    return out, reasons


def prune(rules: list[config.TopicRule], stats: list[TopicStats], min_share: float = 0.01,
          max_share: float = 0.5) -> tuple[list[config.TopicRule], list[str]]:
    """Drop dead topics (share < min_share or no hits) and catch-alls (share > max_share)."""
    by_slug = {s.slug: s for s in stats}
    kept, reasons = [], []
    for r in rules:
        s = by_slug.get(r.slug)
        if s is None:
            kept.append(r)
            continue
        if s.hits == 0 or s.share < min_share:
            reasons.append(f"{r.slug}: dropped, dead topic ({s.hits} hits, {s.share:.1%} of articles)")
        elif s.share > max_share:
            reasons.append(f"{r.slug}: dropped, catches almost everything ({s.share:.0%} of articles)")
        else:
            kept.append(r)
    return kept, reasons


# --------------------------------------------------------------------------- write


def _flow_item(w: str) -> str:
    return yaml.safe_dump([w], default_flow_style=True, allow_unicode=True, width=10**6).strip()[1:-1]


def _flow_list(items: list[str], key: str, width: int = 96) -> list[str]:
    parts = [_flow_item(w) for w in items]
    lines, cur = [], f"  {key}: ["
    indent = " " * 4
    for i, p in enumerate(parts):
        piece = p + (", " if i < len(parts) - 1 else "]")
        if len(cur) + len(piece.rstrip()) > width and not cur.endswith("["):
            lines.append(cur.rstrip())
            cur = indent
        cur += piece
    lines.append(cur.rstrip())
    return lines


def dump_topics(rules: list[config.TopicRule], header: str = DEFAULT_HEADER) -> str:
    out = [(line if line.lstrip().startswith("#") else f"# {line}").rstrip() for line in header.splitlines()]
    for r in rules:
        out.append(f"- slug: {_flow_item(r.slug)}")
        out.append(f"  label: {_flow_item(r.label)}")
        out += _flow_list(r.words, "words")
        if r.case_words:
            out += _flow_list(r.case_words, "case_words")
    if not rules:
        out.append("[]")
    return "\n".join(out) + "\n"


def write_topics(path: Path, rules: list[config.TopicRule], header: str = "") -> None:
    """Write readable topics.yml: `header` (lines may or may not start with '#'), then the
    format explanation, then the rules with flow-style word lists."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    full = (header.rstrip("\n") + "\n#\n" + DEFAULT_HEADER) if header.strip() else DEFAULT_HEADER
    path.write_text(dump_topics(rules, full), encoding="utf-8")


# --------------------------------------------------------------------------- CLI


def _short(text: str, n: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def print_table(stats: list[TopicStats], file=None) -> None:
    file = file or sys.stdout
    w = max([len(s.label) + len(s.slug) + 3 for s in stats] + [5])
    print(f"{'topic':<{w}}  {'hits':>5}  {'share':>6}  sample headlines", file=file)
    for s in stats:
        name = f"{s.label} ({s.slug})"
        samples = " | ".join(_short(t) for t in s.samples[:2]) or "-"
        print(f"{name:<{w}}  {s.hits:>5}  {s.share:>6.1%}  {samples}", file=file)


def _recent_titles(articles: list[Article], limit: int = MAX_TITLES) -> list[str]:
    ordered = sorted(articles, key=lambda a: a.published, reverse=True)
    return list(dict.fromkeys(a.title for a in ordered))[:limit]


def _load_articles_or_explain() -> list[Article] | None:
    articles = store.load_articles()
    if not articles:
        print("No articles yet (data/articles.json is empty or missing). "
              "Run `uv run tomopress collect` first, then try again.", file=sys.stderr)
        return None
    return articles


def cmd_generate(opts) -> int:
    if not has_api_key():
        print("Generating topics needs a Claude API key: set ANTHROPIC_API_KEY and try again.\n"
              "Without one the site simply has no topics (Top + Latest only).", file=sys.stderr)
        return 2
    cfg = config.load()
    path = cfg.config_dir / "topics.yml"
    if opts.write and path.exists() and not opts.force:
        print(f"{path} already exists; add --force to replace it.", file=sys.stderr)
        return 1
    articles = _load_articles_or_explain()
    if articles is None:
        return 1
    print(f"Asking Claude for topics on {len(_recent_titles(articles))} recent headlines…")
    try:
        rules = generate_topics(cfg.site.subject, cfg.site.language, _recent_titles(articles), n=opts.n)
    except GenTopicError as e:
        print(f"Topic generation failed: {e}", file=sys.stderr)
        return 1
    lang = cfg.site.lang
    rules, reasons = drop_generic_words(rules, articles, lang)
    stats = evaluate(rules, articles, lang)
    kept, pruned = prune(rules, stats)
    reasons += pruned
    print()
    print_table(stats)
    print()
    for r in reasons:
        print(f"- {r}")
    print(f"{len(kept)} topics kept; {untopiced_share(kept, articles, lang):.0%} of articles get no topic.")
    if not kept:
        print("No usable topics; nothing written.", file=sys.stderr)
        return 1
    if opts.write:
        write_topics(path, kept)
        print(f"Wrote {path}")
    else:
        print("\nPreview only. Add --write to save config/topics.yml:\n")
        print(dump_topics(kept, ""))
    return 0


def cmd_check(opts) -> int:
    cfg = config.load()
    if not cfg.topics:
        print("No topics in config/topics.yml: the site shows Top + Latest only.\n"
              "Generate some with `uv run tomopress topics generate --write` (needs ANTHROPIC_API_KEY).")
        return 0
    articles = _load_articles_or_explain()
    if articles is None:
        return 1
    lang = cfg.site.lang
    stats = evaluate(cfg.topics, articles, lang)
    print(f"{len(cfg.topics)} topics on {len(articles)} articles\n")
    print_table(stats)
    warnings = []
    for s in stats:
        if s.hits == 0 or s.share < opts.min_share:
            warnings.append(f"{s.slug}: dead topic ({s.hits} hits); add words or remove it")
        elif s.share > opts.max_share:
            warnings.append(f"{s.slug}: catch-all topic ({s.share:.0%} of articles); remove generic words")
    none = untopiced_share(cfg.topics, articles, lang)
    if none > 0.6:
        warnings.append(f"{none:.0%} of articles get no topic; topics may be too narrow")
    print()
    for w in warnings:
        print(f"warning: {w}")
    print(f"{none:.0%} of articles get no topic.")
    return 0


def main(args: list[str]) -> int:
    p = argparse.ArgumentParser(prog="tomopress topics", description="Generate or check config/topics.yml.")
    sub = p.add_subparsers(dest="action", required=True)
    g = sub.add_parser("generate", help="ask Claude for topics, test them on data/articles.json")
    g.add_argument("--n", type=int, default=10, help="how many topics to aim for (6-12)")
    g.add_argument("--write", action="store_true", help="write config/topics.yml")
    g.add_argument("--force", action="store_true", help="replace an existing config/topics.yml")
    c = sub.add_parser("check", help="test config/topics.yml on data/articles.json")
    c.add_argument("--min-share", type=float, default=0.01)
    c.add_argument("--max-share", type=float, default=0.5)
    try:
        opts = p.parse_args(args[1:] if args and args[0] == "topics" else args)
    except SystemExit as e:
        return int(e.code or 0)
    return cmd_generate(opts) if opts.action == "generate" else cmd_check(opts)
