"""Build stage: render data/stories.json into the static site under site/.

Outputs (all asset links relative, so the site works under /tomotiki/ on GitHub
Pages and on a custom domain):
    index.html          "Top": lead story, "Also big" 02-15, right rail   -> /
    latest/index.html   every story, newest first                         -> /latest/
    <topic>/index.html  one page per topic that has stories, by score     -> /ai/, /chips/ ...
Clean URLs: every page is a folder with an index.html, and all internal links are relative
(`root` = "../" per folder level), so the site works under /tomotiki/ on GitHub Pages and at
the root of a (sub)domain such as tech.tomotiki.com/ai/.
    feed.xml       RSS 2.0, top 30 stories
    static/*       copied to the site root (style.css, favicon.svg)

Ages are computed at build time from `now`; a tiny optional inline script
refreshes them from `data-ts` attributes so an open tab stays correct.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import store
from .models import Article, Story, utcnow
from .topics import detect as detect_topics

log = logging.getLogger("tomotiki.build")

PKG_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = PKG_ROOT / "templates"
STATIC = PKG_ROOT / "static"
DEFAULT_BASE_URL = "https://farrooss.github.io/tomotiki/"

TOP_ROWS = 15        # index shows lead + 02..15
JUST_IN = 12
TICKER = 8
HEATING = 5
FEED_ITEMS = 30
OUTLET_CHIPS = 5
HEAT_DOTS = 6
HEAT_FULL_AT = 15    # outlet_count that fills all heat dots
NAV_TOPICS = 8       # topic links in the nav; every topic still gets a page (linked from chips)

# Known topic slugs -> (label, chip css class, bar colour). Nav order follows this dict.
TOPICS: dict[str, tuple[str, str, str]] = {
    "ai": ("AI", "c-ai", "var(--cool)"),
    "chips": ("Chips", "c-chips", "var(--hot2)"),
    "security": ("Security", "c-sec", "#b9a8ff"),
    "policy": ("Policy", "c-pol", "var(--hot)"),
    "business": ("Business", "c-chips", "var(--hot2)"),
    "opensource": ("Open source", "c-os", "#9edc8c"),
    "open-source": ("Open source", "c-os", "#9edc8c"),
    "cloud": ("Cloud", "c-ai", "var(--cool)"),
    "apple": ("Apple", "c-def", "var(--soft)"),
    "mobile": ("Mobile", "c-def", "var(--soft)"),
    "gaming": ("Gaming", "c-sec", "#b9a8ff"),
    "science": ("Science", "c-os", "#9edc8c"),
    "space": ("Space", "c-sec", "#b9a8ff"),
    "startups": ("Startups", "c-chips", "var(--hot2)"),
    "apps": ("Apps", "c-def", "var(--soft)"),
    "dev": ("Dev", "c-os", "#9edc8c"),
    "hardware": ("Hardware", "c-chips", "var(--hot2)"),
    "telecom": ("Telecom", "c-def", "var(--soft)"),
    "transport": ("Transport", "c-def", "var(--soft)"),
    "crypto": ("Crypto", "c-pol", "var(--hot)"),
}
BADGE_COLOURS = ["#ff6a3d", "#b9a8ff", "#6fd3c1", "#ffb347", "#efe9dd", "#9edc8c"]
RESERVED_PAGES = {"index", "latest", "feed", "style", "favicon", "static", "blogs"}


# ---------- helpers (also exposed to templates) ----------

def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def iso(d: datetime) -> str:
    return _aware(d).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def fmt_age(d: datetime, now: datetime, style: str = "long") -> str:
    """style: short "6m"/"2h" | long "6 min"/"2h" | ago "6 min ago"/"2h ago"."""
    minutes = max(0, int((now - _aware(d)).total_seconds() // 60))
    if minutes < 1:
        return {"short": "now", "long": "now", "ago": "just now"}[style]
    if minutes < 60:
        val = f"{minutes}m" if style == "short" else f"{minutes} min"
    elif minutes < 48 * 60:
        val = f"{minutes // 60}h"
    else:
        val = f"{minutes // 1440}d"
    return val + " ago" if style == "ago" else val


def topic_label(slug: str) -> str:
    if slug in TOPICS:
        return TOPICS[slug][0]
    words = slug.replace("_", " ").replace("-", " ").strip()
    return words[:1].upper() + words[1:] if words else slug


def topic_class(slug: str) -> str:
    return TOPICS.get(slug, ("", "c-def", ""))[1]


def topic_colour(slug: str) -> str:
    return TOPICS.get(slug, ("", "", "var(--soft)"))[2]


def topic_page(slug: str) -> str:
    safe = "".join(c if c.isalnum() or c == "-" else "-" for c in slug.lower()).strip("-") or "topic"
    if safe in RESERVED_PAGES:
        safe = f"topic-{safe}"
    return f"{safe}/"


def badge_colour(name: str) -> str:
    h = int(hashlib.sha1(name.encode()).hexdigest(), 16)
    return BADGE_COLOURS[h % len(BADGE_COLOURS)]


def badge_letter(name: str) -> str:
    for c in name:
        if c.isalnum():
            return c.upper()
    return "?"


def heat_dots(outlet_count: int) -> list[str]:
    """Six dots: 'f' full (hot), 'w' warm (amber), '' empty, scaled by outlet count."""
    value = min(HEAT_DOTS, outlet_count * HEAT_DOTS / HEAT_FULL_AT)
    full = int(value)
    dots = ["f"] * full
    if full < HEAT_DOTS and value - full >= 0.5:
        dots.append("w")
    return dots + [""] * (HEAT_DOTS - len(dots))


def pulse_bars(pulse: list[int]) -> list[int]:
    """Heights in percent relative to the busiest bucket (min 4% so empty buckets show)."""
    if not pulse:
        return []
    top = max(pulse) or 1
    return [max(4, round(v * 100 / top)) for v in pulse]


def plural(n: int, word: str) -> str:
    return word if n == 1 else word + "s"


# ---------- data shaping ----------

def ranked(stories: list[Story]) -> list[Story]:
    return sorted(stories, key=lambda s: s.score, reverse=True)


def newest(stories: list[Story]) -> list[Story]:
    return sorted(stories, key=lambda s: _aware(s.last_updated), reverse=True)


def topic_slugs(stories: list[Story]) -> list[str]:
    counts = Counter(t for s in stories for t in dict.fromkeys(s.topics))
    known = [t for t in TOPICS if t in counts]
    other = sorted((t for t in counts if t not in TOPICS), key=lambda t: (-counts[t], t))
    seen_pages: set[str] = set()
    out = []
    for t in known + other:
        page = topic_page(t)
        if page not in seen_pages:   # "opensource" and "open-source" etc. never share a file
            seen_pages.add(page)
            out.append(t)
    return out


def nav_topics(stories: list[Story], topics: list[str]) -> list[str]:
    """The busiest topics (by story count) for the nav, kept in topic_slugs order."""
    counts = Counter(t for s in stories for t in dict.fromkeys(s.topics))
    busiest = sorted(topics, key=lambda t: -counts[t])[:NAV_TOPICS]
    return [t for t in topics if t in busiest]


def heating(articles: list[Article], now: datetime) -> list[dict]:
    since = now - timedelta(hours=24)
    counts = Counter(t for a in articles if _aware(a.published) >= since for t in detect_topics(a))
    top = counts.most_common(HEATING)
    if not top:
        return []
    peak = top[0][1]
    return [{"slug": t, "label": topic_label(t), "count": n, "pct": max(2, round(n * 100 / peak)),
             "colour": topic_colour(t)} for t, n in top]


def stats(articles: list[Article], now: datetime) -> dict:
    since = now - timedelta(hours=24)
    return {
        "sources": len({a.source_id for a in articles}),
        "today": sum(1 for a in articles if _aware(a.published) >= since),
    }


# ---------- rendering ----------

def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "xml"]),
                      trim_blocks=True, lstrip_blocks=True)
    env.globals.update(iso=iso, fmt_age=fmt_age, topic_label=topic_label, topic_class=topic_class,
                       topic_page=topic_page, badge_colour=badge_colour, badge_letter=badge_letter,
                       heat_dots=heat_dots, pulse_bars=pulse_bars, plural=plural)
    env.filters["thousands"] = lambda n: f"{n:,}"
    return env


def _feed(stories: list[Story], base_url: str, now: datetime) -> bytes:
    rss = ET.Element("rss", version="2.0")
    ch = ET.SubElement(rss, "channel")
    ET.SubElement(ch, "title").text = "tomotiki"
    ET.SubElement(ch, "link").text = base_url
    ET.SubElement(ch, "description").text = "Tech news with a pulse. What’s hot rises to the top."
    ET.SubElement(ch, "language").text = "en"
    ET.SubElement(ch, "lastBuildDate").text = format_datetime(_aware(now), usegmt=True)
    for s in stories[:FEED_ITEMS]:
        it = ET.SubElement(ch, "item")
        ET.SubElement(it, "title").text = s.headline
        ET.SubElement(it, "link").text = s.url
        ET.SubElement(it, "description").text = s.description
        ET.SubElement(it, "guid", isPermaLink="false").text = s.id
        ET.SubElement(it, "pubDate").text = format_datetime(_aware(s.first_seen).astimezone(timezone.utc), usegmt=True)
    ET.indent(rss)
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True) + b"\n"


def build(stories: list[Story], articles: list[Article], out: Path, now: datetime,
          base_url: str = DEFAULT_BASE_URL) -> list[Path]:
    """Render the whole site into `out`. Returns the written paths."""
    now = _aware(now)
    if not base_url.endswith("/"):
        base_url += "/"
    out.mkdir(parents=True, exist_ok=True)
    env = _env()

    by_score = ranked(stories)
    # outlet name -> link to THAT outlet's own article on the story (its earliest one)
    by_id = {a.id: a for a in articles}

    def outlet_links(story: Story) -> dict[str, str]:
        links: dict[str, tuple[datetime, str]] = {}
        for aid in story.article_ids:
            a = by_id.get(aid)
            if a and (a.source_name not in links or _aware(a.published) < links[a.source_name][0]):
                links[a.source_name] = (_aware(a.published), a.url)
        return {name: url for name, (_, url) in links.items()}

    env.globals["outlet_links"] = outlet_links
    by_time = newest(stories)
    topics = topic_slugs(stories)
    # cache-busting: browsers may keep style.css for a while (GitHub Pages: 10 min), so the link
    # carries a short hash of the file; it changes whenever the CSS changes.
    asset_v = {name: hashlib.sha1((STATIC / name).read_bytes()).hexdigest()[:8]
               for name in ("style.css", "favicon.svg") if (STATIC / name).exists()}
    common = {
        "asset_v": asset_v,
        "now": now,
        "base_url": base_url,
        "stats": stats(articles, now),
        "ticker": by_time[:TICKER],
        "nav": [{"slug": t, "label": topic_label(t), "page": topic_page(t)} for t in nav_topics(stories, topics)],
        "just_in": by_time[:JUST_IN],
        "heating": heating(articles, now),
        "empty": not stories,
    }

    written: list[Path] = []

    def render(template: str, page: str, **ctx) -> None:
        """page is the folder path relative to the site root: "" (home), "latest/", "ai/"."""
        root = "../" * page.count("/") or "./"
        html = env.get_template(template).render(**common, **ctx, page=page, root=root)
        path = out / page / "index.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
        written.append(path)

    render("index.html", "", current="top", title=None,
           lead=by_score[0] if by_score else None, rows=by_score[1:TOP_ROWS], first_rank=2)
    render("list.html", "latest/", current="latest", title="Latest",
           label="Latest", rows=by_time, first_rank=1)
    for t in topics:
        members = [s for s in by_score if t in s.topics]
        render("index.html", topic_page(t), current=t, title=topic_label(t),
               lead=members[0], rows=members[1:], first_rank=2,
               lead_label=f"Biggest in {topic_label(t)} right now", rows_label=f"More {topic_label(t)}")

    feed = out / "feed.xml"
    feed.write_bytes(_feed(by_score, base_url, now))
    written.append(feed)

    if STATIC.is_dir():
        for f in STATIC.iterdir():
            if f.is_file():
                shutil.copy2(f, out / f.name)
                written.append(out / f.name)
    return written


def main() -> None:
    stories = store.load_stories()
    articles = store.load_articles()
    base_url = os.environ.get("TOMOTIKI_BASE_URL") or DEFAULT_BASE_URL
    written = build(stories, articles, store.SITE, utcnow(), base_url)
    log.info("built %d files from %d stories into %s", len(written), len(stories), store.SITE)
