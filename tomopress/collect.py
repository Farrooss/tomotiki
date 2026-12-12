"""Collect stage: read every feed in config/sources.yml into data/articles.json.

Flow: load enabled sources -> fetch all feeds concurrently (conditional GET with
ETag/Last-Modified kept in data/feed_state.json) -> parse each feed into
Articles -> merge with the existing window (pace setting: 48h for "fast") -> save.

One broken feed never fails the run: it is logged and skipped.

Filtering rules (deliberately conservative, see is_sponsored):
- entries without a title or link are skipped, and so are aggregator
  (Google News) entries whose title is under three words (section pages);
- sponsored / partner / advertorial posts and obvious shopping-deal posts
  are skipped;
- entries older than the window are skipped;
- duplicates are dropped by article id (sha1 of the canonical URL) and by
  near-identical title within the same source.
"""

from __future__ import annotations

import asyncio
import base64
import calendar
import hashlib
import html
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import httpx

from . import config, store
from .models import Article, Source, utcnow

log = logging.getLogger("tomopress.collect")

SUMMARY_MAX = 600
CONCURRENCY = 16
TIMEOUT = 15.0


def window(kind: str = "news") -> timedelta:
    """How long articles are kept: the pace setting in config/site.yml (blogs: 60 days)."""
    if kind == "blog":
        return timedelta(hours=max(config.BLOG_WINDOW_H, config.load().site.pace_settings.window_h))
    return timedelta(hours=config.load().site.pace_settings.window_h)


def keep(title: str, summary: str, source: Source) -> bool:
    """Apply the require/exclude patterns from sources.yml and site.yml.

    Why: a general feed (all of ESPN football) brings stories about other clubs; `require`
    keeps only articles that mention the subject. `exclude` drops spam such as betting tips.
    Site-wide `require` applies to news sources only (blogs are on-topic by choice).
    """
    site = config.load().site
    text = f"{title} {summary}"
    for pattern in (source.exclude, site.exclude):
        if pattern and re.search(pattern, text, re.IGNORECASE):
            return False
    required = [source.require] + ([site.require] if source.kind == "news" else [])
    return all(re.search(p, text, re.IGNORECASE) for p in required if p)

# --- URLs ---------------------------------------------------------------------

TRACKING_PARAMS = {
    "fbclid", "gclid", "dclid", "msclkid", "yclid", "igshid", "mc_cid", "mc_eid",
    "ref", "ref_src", "ref_url", "referrer", "cmpid", "cmp", "ito", "smid", "smtyp",
    "sr_share", "taid", "ocid", "rss", "mbid", "guccounter", "guce_referrer",
    "guce_referrer_sig", "_hsenc", "_hsmi", "mkt_tok", "oc", "tpcc", "at_medium",
    "at_campaign",
}
TRACKING_PREFIXES = ("utm_", "itm_", "pk_", "stm_", "syn-", "__twitter")
# Any parameter whose value just says "this came from the feed" (?partner=rss).
TRACKING_VALUES = {"rss", "feed", "rss_feed", "rssfeed"}

# Redirector hosts whose real target sits in a query parameter.
REDIRECT_PARAMS = {
    "news.google.com": ("url",),
    "www.google.com": ("url", "q"),
    "google.com": ("url", "q"),
    "l.facebook.com": ("u",),
    "out.reddit.com": ("url",),
}


def _unwrap_google_news_article(path: str) -> str | None:
    """Decode an old-style news.google.com/rss/articles/<base64> link.

    Older ids embed the target URL directly in a base64 protobuf. Newer ids
    ("AU_yqL...") are opaque and need a network round trip, so they are kept.
    """
    token = path.rsplit("/", 1)[-1]
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
    except ValueError:
        return None
    match = re.search(rb"https?://[\x21-\x7e]+", raw)
    if not match or b"AU_yqL" in raw:
        return None
    return match.group(0).decode("ascii")


def canonical_url(url: str) -> str:
    """Return a normalised URL used for dedupe and for the article id.

    Lowercases scheme and host, drops default ports, fragments, tracking
    query parameters and trailing slashes, and unwraps redirect links
    (Google, Google News, Facebook) when the real URL is embedded.
    """
    url = url.strip()
    for _ in range(3):  # unwrap at most a few nested redirects
        parts = urlsplit(url)
        host = parts.hostname or ""
        target = None
        for key in REDIRECT_PARAMS.get(host, ()):
            target = dict(parse_qsl(parts.query)).get(key)
            if target:
                break
        if not target and host == "news.google.com" and "/articles/" in parts.path:
            target = _unwrap_google_news_article(parts.path)
        if not target or not target.startswith(("http://", "https://")):
            break
        url = target

    parts = urlsplit(url)
    scheme = parts.scheme.lower() or "https"
    host = (parts.hostname or "").lower()
    if parts.port and (scheme, parts.port) not in {("http", 80), ("https", 443)}:
        host = f"{host}:{parts.port}"
    path = parts.path.rstrip("/") or "/"
    query = urlencode(
        [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() not in TRACKING_PARAMS
            and not k.lower().startswith(TRACKING_PREFIXES)
            and v.lower() not in TRACKING_VALUES
        ]
    )
    return urlunsplit((scheme, host, path, query, ""))


def article_id(url: str) -> str:
    """sha1 hex digest of a canonical URL."""
    return hashlib.sha1(url.encode("utf-8")).hexdigest()


# --- Text ---------------------------------------------------------------------

_DROP_BLOCKS = re.compile(r"<(script|style|figure|figcaption)\b.*?</\1\s*>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")
# WordPress and newsletter boilerplate at the end of summaries, in the built-in languages
# (tomopress/locales): WordPress's "The post X appeared first on Y" and "Read more" links.
_BOILERPLATE = re.compile(
    r"(The post .{1,300}? appeared first on .{1,120}?\.?"
    r"|Der Beitrag .{1,300}? erschien zuerst auf .{1,120}?\.?"
    r"|L[’'](?:article|entrée) .{1,300}? est apparu en premier sur .{1,120}?\.?"
    r"|La entrada .{1,300}? se publicó primero en .{1,120}?\.?"
    r"|L[’']articolo .{1,300}? proviene da .{1,120}?\.?"
    r"|O post .{1,300}? apareceu primeiro em .{1,120}?\.?"
    r"|Het bericht .{1,300}? verscheen eerst op .{1,120}?\.?"
    r"|Wpis .{1,300}? pochodzi z serwisu .{1,120}?\.?"
    r"|Inlägget .{1,300}? dök först upp på .{1,120}?\.?"
    r"|\b(Continue reading|Read more|Read the full story|Read full article"
    r"|Weiterlesen|Mehr lesen|Lire la suite|Leer más|Seguir leyendo|Continuar leyendo"
    r"|Leggi tutto|Leggi di più|Continua a leggere|Leia mais|Continue lendo|Continuar a ler"
    r"|Lees meer|Lees verder|Czytaj dalej|Czytaj więcej|Läs mer|Läs vidare)\b.*"
    r"|\[(…|\.\.\.)\])\s*$",
    re.I | re.S,
)


def clean_text(text: str | None, max_len: int | None = None) -> str:
    """Strip HTML, unescape entities and collapse whitespace.

    With max_len, cut at the last word boundary that fits and append "…".
    """
    if not text:
        return ""
    text = _DROP_BLOCKS.sub(" ", text)
    text = _TAG.sub(" ", text)
    text = html.unescape(html.unescape(text))  # some feeds double-escape
    text = _SPACE.sub(" ", text.replace("\xa0", " ")).strip()
    text = _BOILERPLATE.sub("", text).strip()
    if max_len and len(text) > max_len:
        cut = text[: max_len - 1]
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        text = cut.rstrip(" ,;:.-–—") + "…"
    return text


def _title_key(title: str) -> str:
    """Key for near-exact title comparison: lowercase letters and digits only."""
    return re.sub(r"[\W_]+", "", title.lower())


# --- Filters ------------------------------------------------------------------

_SPONSORED_TEXT = re.compile(
    r"\[sponsor(ed)?\]|\(sponsor(ed)?\)|^sponsor(ed)?\b|\bsponsored (post|content|by)\b"
    r"|\bpartner content\b|\bpaid (post|content)\b|\badvertorial\b|\bbrandvoice\b"
    # the same explicit markers in the built-in languages (never a bare "sponsored" word in news)
    r"|^\[?(anzeige|werbung|publicité|publicidad|pubblicità|publicidade|advertentie|reklama|annons)\b\]?\s*[:\-–|\]]"
    r"|\[(anzeige|werbung|publicité|publicidad|pubblicità|publicidade|advertentie|reklama|annons)\]"
    r"|\bgesponserter? (beitrag|inhalt|artikel)\b|\bcontenu sponsorisé\b|\barticle sponsorisé\b|\bpublireportage\b"
    r"|\bcontenido patrocinado\b|\bartículo patrocinado\b|\bpublirreportaje\b"
    r"|\bcontenuto sponsorizzato\b|\barticolo sponsorizzato\b|\bpubbliredazionale\b"
    r"|\bconteúdo patrocinado\b|\bpublieditorial\b"
    r"|\bgesponsorde? (inhoud|artikel|bericht)\b|\bbetaalde samenwerking\b"
    r"|\bartykuł sponsorowany\b|\bmateriał partnera\b|\bsponsrad (artikel|text)\b",
    re.I,
)
_DEAL_TITLE = re.compile(
    r"\bdeals? (of the day|alert)\b|\b(best|today'?s|top) deals\b"
    r"|\b(black friday|cyber monday|prime day)\b.*\bdeals?\b"
    r"|\b\d{1,2}% off\b|\b(lowest|all-time low|record low) price\b|^deal:",
    re.I,
)
_SPONSORED_TAGS = {"sponsored", "sponsored content", "sponsor", "partner content", "deals", "deal"}


def is_sponsored(title: str, summary: str = "", tags: list[str] | None = None) -> bool:
    """True for ads and shopping-deal posts.

    Conservative on purpose: matches explicit sponsor markers in the title or
    summary ("[Sponsor]", "Sponsored by", "partner content", "BrandVoice"...),
    a feed category of exactly "Sponsored"/"Deals", or a title that is clearly
    a shopping deal ("today's deals", "30% off", "lowest price", "Black Friday
    ... deals"). News that merely mentions a deal or Black Friday is kept.
    """
    if _SPONSORED_TEXT.search(title) or _SPONSORED_TEXT.search(summary[:200]):
        return True
    if any(t.strip().lower() in _SPONSORED_TAGS for t in tags or []):
        return True
    return bool(_DEAL_TITLE.search(title))


# --- Parsing ------------------------------------------------------------------

def _entry_time(entry, now: datetime) -> datetime:
    """Entry publish time in UTC; falls back to now and is clamped to now."""
    struct = entry.get("published_parsed") or entry.get("updated_parsed")
    if not struct:
        return now
    published = datetime.fromtimestamp(calendar.timegm(struct), tz=timezone.utc)
    return min(published, now)


def parse_feed(content: bytes, source: Source, now: datetime) -> list[Article]:
    """Parse raw RSS/Atom bytes into Articles inside the window.

    Skips entries without title/link, sponsored posts and old items, and
    drops duplicates (same id or near-identical title) within the feed.
    """
    feed = feedparser.parse(content)
    articles: list[Article] = []
    seen_ids: set[str] = set()
    seen_titles: set[str] = set()
    for entry in feed.entries:
        link = entry.get("feedburner_origlink") or entry.get("link")
        title = clean_text(entry.get("title"))
        if not link or not title:
            continue
        # Aggregators (Google News) append " - Outlet" to every title.
        outlet = (entry.get("source") or {}).get("title")
        if outlet and title.endswith(f" - {outlet}"):
            title = title[: -len(outlet) - 3].rstrip()
            if len(title.split()) < 3:
                continue  # section/landing pages ("Tech Regulation - Axios")

        raw_summary = entry.get("summary") or ""
        if not raw_summary and entry.get("content"):
            raw_summary = entry["content"][0].get("value", "")
        summary = clean_text(raw_summary, SUMMARY_MAX)
        if _title_key(summary).startswith(_title_key(title)) and len(summary) < len(title) + 40:
            summary = ""  # aggregator summaries that only repeat the headline

        tags = [t.get("term", "") for t in entry.get("tags") or []]
        if is_sponsored(title, summary, tags) or not keep(title, summary, source):
            continue
        published = _entry_time(entry, now)
        if published < now - window(source.kind):
            continue

        url = canonical_url(link)
        aid = article_id(url)
        tkey = _title_key(title)
        if aid in seen_ids or tkey in seen_titles:
            continue
        seen_ids.add(aid)
        seen_titles.add(tkey)
        articles.append(
            Article(
                id=aid,
                url=url,
                title=title,
                summary=summary,
                source_id=source.id,
                source_name=source.name,
                source_weight=source.weight,
                kind=source.kind,
                topics=list(source.topics),
                published=published,
                fetched=now,
            )
        )
    return articles


def merge(existing: list[Article], new: list[Article], now: datetime) -> list[Article]:
    """Combine stored and freshly parsed articles.

    Existing articles win (their first `fetched` time is kept), duplicates by
    id or by near-identical title from the same source are dropped, anything
    published before the window is removed. Newest first.
    """
    cutoffs = {"news": now - window("news"), "blog": now - window("blog")}
    by_id: dict[str, Article] = {}
    title_keys: set[tuple[str, str]] = set()
    for article in [*existing, *new]:
        if article.published < cutoffs.get(article.kind, cutoffs["news"]) or article.id in by_id:
            continue
        key = (article.source_id, _title_key(article.title))
        if key in title_keys:
            continue
        title_keys.add(key)
        by_id[article.id] = article
    return sorted(by_id.values(), key=lambda a: a.published, reverse=True)


# --- Fetching -----------------------------------------------------------------

def load_sources() -> list[Source]:
    """Enabled sources from config/sources.yml."""
    return config.load().enabled_sources()


def _window_h(kind: str) -> int:
    return int(window(kind).total_seconds() // 3600)


def _state_path():
    return store.DATA / "feed_state.json"


def load_feed_state() -> dict[str, dict]:
    """Per-feed-URL cache validators ({"etag": ..., "last_modified": ..., "window_h": ...})."""
    path = _state_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        log.warning("unreadable %s; starting with empty feed state", path)
        return {}


async def _fetch(client: httpx.AsyncClient, sem: asyncio.Semaphore, source: Source, cached: dict):
    """Fetch one feed. Returns (status, response-or-None); status is ok/not-modified/failed."""
    headers = {}
    # Validators saved under a shorter window would hide older entries that the wider window
    # now keeps (a pace change, or a news feed turned into a blog), so fetch the whole feed once.
    if cached.get("window_h", 0) < _window_h(source.kind):
        cached = {}
    if cached.get("etag"):
        headers["If-None-Match"] = cached["etag"]
    if cached.get("last_modified"):
        headers["If-Modified-Since"] = cached["last_modified"]
    async with sem:
        try:
            response = await client.get(source.feed, headers=headers)
        except httpx.HTTPError as exc:
            log.warning("feed %s failed: %s: %s", source.id, type(exc).__name__, exc)
            return "failed", None
    if response.status_code == 304:
        return "not-modified", None
    if response.status_code != 200:
        log.warning("feed %s failed: HTTP %s", source.id, response.status_code)
        return "failed", None
    return "ok", response


async def fetch_all(sources: list[Source], state: dict, transport: httpx.AsyncBaseTransport | None = None):
    """Fetch every source concurrently; returns a list of (source, status, response)."""
    sem = asyncio.Semaphore(CONCURRENCY)
    async with httpx.AsyncClient(
        timeout=TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": config.user_agent()},
        transport=transport,
    ) as client:
        results = await asyncio.gather(
            *(_fetch(client, sem, s, state.get(s.feed, {})) for s in sources)
        )
    return [(s, status, resp) for s, (status, resp) in zip(sources, results)]


def main(transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Run the collect stage. `transport` lets tests replace the network."""
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one INFO line per request is noise
    now = utcnow()
    sources = load_sources()
    state = load_feed_state()
    # Articles from sources that were removed or disabled leave with them.
    by_id = {s.id: s for s in sources}
    # Re-apply require/exclude to stored articles too, so a filter added today takes effect now
    # (not only for new articles, and also for feeds that answer "not modified").
    existing = [a for a in store.load_articles()
                if a.source_id in by_id and keep(a.title, a.summary, by_id[a.source_id])]

    counts = {"ok": 0, "not-modified": 0, "failed": 0}
    fresh: list[Article] = []
    for source, status, response in asyncio.run(fetch_all(sources, state, transport)):
        if status == "ok":
            try:
                fresh.extend(parse_feed(response.content, source, now))
            except Exception as exc:  # a malformed feed must not stop the run
                log.warning("feed %s failed to parse: %s", source.id, exc)
                status = "failed"
            else:
                validators = {
                    "etag": response.headers.get("etag"),
                    "last_modified": response.headers.get("last-modified"),
                }
                validators = {k: v for k, v in validators.items() if v}
                if validators:
                    state[source.feed] = {**validators, "window_h": _window_h(source.kind)}
                else:
                    state.pop(source.feed, None)
        counts[status] += 1

    known = {a.id for a in existing}
    merged = merge(existing, fresh, now)
    # config/edits.yml `block:` drops articles for good (stored ones too)
    from . import edits as edits_mod

    owner_edits = edits_mod.load_active(now)
    if owner_edits.block:
        before = len(merged)
        merged = [a for a in merged if not owner_edits.blocked(a)]
        if before != len(merged):
            log.info("collect: %d article(s) blocked by edits.yml", before - len(merged))
    added = sum(1 for a in merged if a.id not in known)
    store.save_articles(merged)
    # Only keep validators for feeds still configured.
    feeds = {s.feed for s in sources}
    store.write_json(_state_path(), {k: v for k, v in sorted(state.items()) if k in feeds})
    log.info(
        "collect: %d feeds ok, %d not modified, %d failed; %d new articles, %d in window",
        counts["ok"], counts["not-modified"], counts["failed"], added, len(merged),
    )
