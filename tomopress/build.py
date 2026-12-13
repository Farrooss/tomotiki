"""Build stage: render data/stories.json into the static site under site/.

Everything subject-specific (name, tagline, language, labels, topics, colours) comes from
config/ via tomopress.config. Outputs (all asset links relative, so the site works under
/<repo>/ on GitHub Pages and on a custom domain):
    index.html          "Top": lead story, "Also big" 02-15, right rail   -> /
    latest/index.html   every story, newest first                         -> /latest/
    <topic>/index.html  one page per topic that has stories, by score     -> /<topic-slug>/
Clean URLs: every page is a folder with an index.html, and all internal links are relative
(`root` = "../" per folder level), so the site works under a GitHub Pages project path and
at the root of a (sub)domain.
    feed.xml       RSS 2.0, top 30 stories
    sitemap.xml    every page above, for search engines; robots.txt points to it
    404.html       "page not found" (GitHub Pages serves it for missing addresses)
    static/*       copied to the site root (style.css); favicon.svg is generated (brand.py)
    config/favicon.svg, config/logo.html, config/custom.css
                   optional owner branding: replace the generated favicon and wordmark, and add a
                   stylesheet loaded after the theme (see docs/CONFIG.md "Your own logo")
    theme.css      the site's theme, generated from static/themes/<theme>.yml (+ .css); none for
                   pulse, whose tokens are style.css's own
    themes/*.css   every built-in theme with its fonts, for the ?theme=<name> preview and the
                   optional visitor picker (site.yml theme_picker)
    themes/        a gallery of every theme with live preview links (site.yml theme_gallery: true)
    archive/index.html              every archived day, newest first          -> /archive/
    archive/YYYY-MM-DD/index.html   that day's top stories (tomopress/archive.py)
    blogs/index.html    every recent post of the kind: blog sources, newest first (site.yml
                        blogs_page; only when the site has blog sources)        -> /blogs/
    links/index.html    config/links.yml, grouped (only when the file has links) -> /links/
The rail ends with the blogs box, a links box and, when site.yml `patreon:` is enabled, a
support box; the footer links to /blogs/, /links/ and the Patreon page.

Owner edits (config/edits.yml, tomopress/edits.py) apply to every page: hidden stories are
dropped, fixed headlines replace the automatic ones, pinned stories lead the front page, their
topic pages and the feed. Archive pages get hide and headline fixes, never pins.

Ages are computed at build time from `now`; a tiny optional inline script
refreshes them from `data-ts` attributes so an open tab stays correct.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import date
import shutil
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from . import archive as archive_mod
from . import brand, config, store, themes, tracker_build
from . import edits as edits_mod
from .models import Article, Story, utcnow
from .topics import detect as detect_topics

log = logging.getLogger("tomopress.build")

PKG_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = PKG_ROOT / "templates"
STATIC = PKG_ROOT / "static"

TOP_ROWS = 15        # index shows lead + 02..15
JUST_IN = 12
TICKER = 8
BLOGS_RAIL = 8       # newest post per blog in the rail
BLOGS_PAGE = 60      # posts on /blogs/
LINKS_RAIL = 8       # links in the rail box (all of them on /links/)
HEATING = 5
FEED_ITEMS = 30
OUTLET_CHIPS = 5
HEAT_DOTS = 6
HEAT_FULL_AT = 15    # outlet_count that fills all heat dots
NAV_TOPICS = 8       # topic links in the nav; every topic still gets a page (linked from chips)

# Topic chips cycle through these (css class, bar colour) pairs in topics.yml order.
TOPIC_STYLES: list[tuple[str, str]] = [
    ("c-1", "var(--cool)"), ("c-2", "var(--hot2)"), ("c-3", "var(--violet)"),
    ("c-4", "var(--hot)"), ("c-5", "var(--green)"), ("c-6", "var(--soft)"),
]
# Source letter badges. The two accent slots follow the site's accent (set by brand.accent_css);
# the others are fixed, readable with dark text in both themes.
BADGE_COLOURS = ["var(--badge-hot)", themes.BADGE_FIXED[0], themes.BADGE_FIXED[1], "var(--badge-warm)",
                 themes.BADGE_FIXED[2], themes.BADGE_FIXED[3]]
# Right-to-left scripts: the page gets dir="rtl" and the layout mirrors.
RTL_LANGS = {"ar", "he", "iw", "fa", "ur", "ps", "sd", "ug", "yi", "dv", "ckb"}
RESERVED_PAGES = {"index", "latest", "feed", "style", "favicon", "static", "blogs", "sitemap", "robots",
                  "404", "theme", "themes", "archive", "links"} | tracker_build.RESERVED
NEARBY_DAYS = 14        # days listed beside an archive day
DESCRIPTION_MAX = 160   # search engines cut meta descriptions around here
JSONLD_ITEMS = 10       # stories listed in each page's structured data
# og:locale needs language_TERRITORY; used when site.yml's language has no region
OG_TERRITORY = {"en": "US", "de": "DE", "fr": "FR", "es": "ES", "it": "IT", "pt": "PT", "nl": "NL",
                "pl": "PL", "sv": "SE", "da": "DK", "nb": "NO", "no": "NO", "fi": "FI", "cs": "CZ",
                "el": "GR", "ja": "JP", "ko": "KR", "zh": "CN", "uk": "UA", "ar": "AR", "he": "IL",
                "fa": "IR", "hi": "IN", "vi": "VN"}


# ---------- helpers (also exposed to templates) ----------

def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def iso(d: datetime) -> str:
    return _aware(d).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def fmt_age(d: datetime, now: datetime, style: str = "long", labels: dict[str, str] | None = None) -> str:
    """style: short "6m"/"2h" | long "6 min"/"2h" | ago "6 min ago"/"2h ago"."""
    L = labels or config.DEFAULT_LABELS
    minutes = max(0, int((now - _aware(d)).total_seconds() // 60))
    if minutes < 1:
        return L["just_now"] if style == "ago" else L["now"]
    if minutes < 60:
        val = L["age_m"].format(n=minutes) if style == "short" else f"{minutes} {L['min']}"
    elif minutes < 48 * 60:
        val = L["age_h"].format(n=minutes // 60)
    else:
        val = L["age_d"].format(n=minutes // 1440)
    return L["ago"].format(age=val) if style == "ago" else val


def _topic_order() -> dict[str, int]:
    return {r.slug: i for i, r in enumerate(config.load().topics)}


def _topic_labels() -> dict[str, str]:
    return {r.slug: r.label for r in config.load().topics}


def topic_label(slug: str) -> str:
    labels = _topic_labels()
    if slug in labels:
        return labels[slug]
    words = slug.replace("_", " ").replace("-", " ").strip()
    return words[:1].upper() + words[1:] if words else slug


def topic_class(slug: str) -> str:
    i = _topic_order().get(slug)
    return "c-def" if i is None else TOPIC_STYLES[i % len(TOPIC_STYLES)][0]


def topic_colour(slug: str) -> str:
    i = _topic_order().get(slug)
    return "var(--soft)" if i is None else TOPIC_STYLES[i % len(TOPIC_STYLES)][1]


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


def og_locale(language: str) -> str:
    """'pt-BR' -> 'pt_BR'; 'de' -> 'de_DE' (Open Graph wants a territory)."""
    parts = language.replace("_", "-").split("-")
    lang = parts[0].lower()
    region = next((p.upper() for p in parts[1:] if len(p) == 2 and p.isalpha()), "")
    return f"{lang}_{region or OG_TERRITORY.get(lang, lang.upper())}"


def short_description(text: str, limit: int = DESCRIPTION_MAX) -> str:
    """One line, cut at a word boundary to fit a search result snippet."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:.-–—·") + "…"


def page_jsonld(site: config.SiteConfig, base_url: str, page_url: str, title: str, description: str,
                stories: list[Story], home: bool) -> list[dict]:
    """schema.org data for search engines: the WebSite (home page) and this page's story list.

    Stories link to their publishers, so they are listed as an ItemList of links, not as our
    own NewsArticles (we don't publish the articles)."""
    lang = site.language
    out: list[dict] = []
    if home:
        out.append({"@context": "https://schema.org", "@type": "WebSite", "name": site.name,
                    "url": base_url, "description": description, "inLanguage": lang})
    page = {"@context": "https://schema.org", "@type": "CollectionPage", "name": title,
            "url": page_url, "description": description, "inLanguage": lang,
            "isPartOf": {"@type": "WebSite", "name": site.name, "url": base_url}}
    if stories:
        page["mainEntity"] = {"@type": "ItemList", "itemListElement": [
            {"@type": "ListItem", "position": i, "url": s.url, "name": s.headline}
            for i, s in enumerate(stories[:JSONLD_ITEMS], 1)]}
    out.append(page)
    return out


def sitemap(base_url: str, pages: list[str], now: datetime, lastmod: dict[str, datetime] | None = None) -> bytes:
    """lastmod: pages that changed earlier than now (past archive days)."""
    ns = "http://www.sitemaps.org/schemas/sitemap/0.9"
    root = ET.Element("urlset", xmlns=ns)
    lastmod = lastmod or {}
    for page in pages:
        u = ET.SubElement(root, "url")
        ET.SubElement(u, "loc").text = base_url + page
        ET.SubElement(u, "lastmod").text = iso(lastmod.get(page, now))
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"


def robots_txt(base_url: str) -> str:
    """Allow everything and point to the sitemap. Crawlers only read /robots.txt at the root of a
    host, so on a GitHub Pages project address (user.github.io/repo/) this file is ignored; submit
    the sitemap in Google Search Console instead (docs/GUIDE.md)."""
    return f"User-agent: *\nAllow: /\n\nSitemap: {base_url}sitemap.xml\n"


def text_dir(language: str) -> str:
    return "rtl" if language.split("-")[0].lower() in RTL_LANGS else "ltr"


def name_width(name: str) -> float:
    """Visual width of a name in "Latin letters": wide (CJK) characters count double."""
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in name)


def wordmark_class(name: str) -> str:
    """Size class for the wordmark so long names fit at desktop and phone width."""
    w = name_width(name)
    if w <= 12:
        return "w-s"
    if w <= 18:
        return "w-m"
    if w <= 26:
        return "w-l"
    return "w-xl"


def long_date(d: date, labels: dict[str, str] | None = None) -> str:
    """'4 December 2026' in the site's language (labels date_long and months)."""
    L = labels or config.DEFAULT_LABELS
    months = [m.strip() for m in L["months"].split(",")]
    month = months[d.month - 1] if len(months) == 12 else f"{d.month:02d}"
    return L["date_long"].format(day=d.day, month=month, year=d.year)


def local_stamp(d: datetime, day_iso: str, tz=timezone.utc) -> str:
    """'14:05' in the site's time zone, with the date when it is not day_iso ('3 Dec 14:05' style: 12-03 14:05)."""
    t = _aware(d).astimezone(tz)
    return t.strftime("%H:%M") if t.date().isoformat() == day_iso else t.strftime("%m-%d %H:%M")


def plural(n: int, word: str) -> str:
    return word if n == 1 else word + "s"


# ---------- data shaping ----------

def ranked(stories: list[Story]) -> list[Story]:
    return sorted(stories, key=lambda s: s.score, reverse=True)


def newest(stories: list[Story]) -> list[Story]:
    return sorted(stories, key=lambda s: _aware(s.last_updated), reverse=True)


def topic_slugs(stories: list[Story]) -> list[str]:
    counts = Counter(t for s in stories for t in dict.fromkeys(s.topics))
    order = _topic_order()
    known = [t for t in order if t in counts]
    other = sorted((t for t in counts if t not in order), key=lambda t: (-counts[t], t))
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
    counts = Counter(t for a in articles if a.kind == "news" and _aware(a.published) >= since
                     for t in detect_topics(a))
    top = counts.most_common(HEATING)
    if not top:
        return []
    peak = top[0][1]
    return [{"slug": t, "label": topic_label(t), "count": n, "pct": max(2, round(n * 100 / peak)),
             "colour": topic_colour(t)} for t, n in top]


def stats(articles: list[Article], now: datetime) -> dict:
    since = now - timedelta(hours=24)
    articles = [a for a in articles if a.kind == "news"]
    # the sources the site reads (sources.yml), not just those that posted inside the window:
    # on a slow niche most feeds are quiet on any given day
    configured = len(config.load().enabled_sources(kind="news"))
    return {
        "sources": configured or len({a.source_id for a in articles}),
        "today": sum(1 for a in articles if _aware(a.published) >= since),
    }


# ---------- rendering ----------

def blog_posts(articles: list[Article], limit: int = BLOGS_RAIL) -> list[Article]:
    """Newest post per blog (kind: blog sources), newest first."""
    seen: set[str] = set()
    out = []
    for a in sorted((a for a in articles if a.kind == "blog"), key=lambda a: _aware(a.published), reverse=True):
        if a.source_id not in seen:
            seen.add(a.source_id)
            out.append(a)
    return out[:limit]


def all_blog_posts(articles: list[Article], limit: int = BLOGS_PAGE) -> list[Article]:
    """Every blog post, newest first (for /blogs/); one per address."""
    seen: set[str] = set()
    out = []
    for a in sorted((a for a in articles if a.kind == "blog"), key=lambda a: _aware(a.published), reverse=True):
        if a.url not in seen:
            seen.add(a.url)
            out.append(a)
    return out[:limit]


def link_host(url: str) -> str:
    """example.com for https://www.example.com/path (shown beside a link)."""
    from urllib.parse import urlsplit

    host = urlsplit(url).hostname or url
    return host[4:] if host.startswith("www.") else host


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "xml"]),
                      trim_blocks=True, lstrip_blocks=True)
    env.globals.update(iso=iso, fmt_age=fmt_age, topic_label=topic_label, topic_class=topic_class,
                       topic_page=topic_page, badge_colour=badge_colour, badge_letter=badge_letter,
                       heat_dots=heat_dots, pulse_bars=pulse_bars, plural=plural, link_host=link_host)
    env.filters["thousands"] = lambda n: f"{n:,}"
    return env


BRAND_FILES = ("favicon.svg", "logo.html", "custom.css")


def owner_branding() -> dict[str, str]:
    """Optional files in config/ that replace the generated favicon and wordmark or add CSS.

    logo.html is the inside of the wordmark link (trusted: only the site owner edits config/);
    custom.css loads after style.css and the theme. Empty files count as absent."""
    out = {}
    for name in BRAND_FILES:
        path = config.config_dir() / name
        if path.is_file():
            text = path.read_text(encoding="utf-8").strip()
            if text:
                out[name] = text + ("\n" if name != "logo.html" else "")
    return out


def theme_css(site: config.SiteConfig) -> str | None:
    """The site theme's stylesheet (tokens for both modes + its structural CSS), or None for
    pulse, which style.css already is."""
    t = site.theme_info
    return None if t.is_base and not t.extra_css.strip() else themes.render_css(t)


def heat(story: Story, top: float) -> float:
    """0..1: how hot a story is next to the hottest one, exposed to themes as --heat. Square
    root, because the lead story usually scores far above the rest: plain ratios would leave
    everything below it looking equally cold."""
    if top <= 0:
        return 0.0
    return round(max(0.0, min(1.0, story.score / top)) ** 0.5, 2)


def theme_cards(site: config.SiteConfig) -> list[dict]:
    """Every theme for the gallery page, grouped by kind, with its contrast check."""
    cards = []
    for t in themes.THEMES.values():
        cards.append({
            "t": t, "current": t.name == site.theme,
            "weakest": themes.weakest_text(t),
            "ok": not themes.problems(t.dark, t.light),
            "swatch_css": themes.swatch_css(t),
        })
    return cards


def _feed(stories: list[Story], base_url: str, now: datetime, site: config.SiteConfig) -> bytes:
    atom = "http://www.w3.org/2005/Atom"
    ET.register_namespace("atom", atom)
    rss = ET.Element("rss", version="2.0")
    ch = ET.SubElement(rss, "channel")
    ET.SubElement(ch, "title").text = site.name
    ET.SubElement(ch, f"{{{atom}}}link", href=base_url + "feed.xml", rel="self", type="application/rss+xml")
    ET.SubElement(ch, "link").text = base_url
    ET.SubElement(ch, "description").text = site.meta_description
    ET.SubElement(ch, "language").text = site.language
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
          base_url: str | None = None, owner_edits: edits_mod.Edits | None = None,
          archive: dict[date, list[Story]] | None = None) -> list[Path]:
    """Render the whole site into `out`. Returns the written paths.

    owner_edits: config/edits.yml (default: read it). archive: day -> stories (default: none;
    main() passes the archived days)."""
    now = _aware(now)
    site = config.load().site
    owner_edits = owner_edits if owner_edits is not None else edits_mod.load_active(now)
    stories = edits_mod.apply_text(stories, owner_edits)
    archive = archive or {}
    base_url = base_url or config.base_url(site)
    if not base_url.endswith("/"):
        base_url += "/"
    out.mkdir(parents=True, exist_ok=True)
    env = _env()
    sep = site.thousands_sep
    env.filters["thousands"] = lambda n: f"{n:,}".replace(",", sep)
    L = site.all_labels
    env.globals["fmt_age"] = lambda d, n, style="long": fmt_age(d, n, style, L)
    brand_files = owner_branding()
    favicon = brand_files.get("favicon.svg") or brand.favicon_svg(site)

    by_score = edits_mod.pinned_first(ranked(stories), owner_edits)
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
    env.globals["local_stamp"] = lambda d, day_iso: local_stamp(d, day_iso, site.tz)
    by_time = newest(stories)
    topics = topic_slugs(stories)
    # small niches: when no story has a second outlet, outlet counts and heat dots are noise
    solo = bool(stories) and all(s.outlet_count <= 1 for s in stories)
    hot_topics = heating(articles, now) if config.load().topics else []
    # cache-busting: browsers may keep style.css for a while (GitHub Pages: 10 min), so the link
    # carries a short hash of the file; it changes whenever the CSS changes.
    asset_v = {name: hashlib.sha1((STATIC / name).read_bytes()).hexdigest()[:8]
               for name in ("style.css",) if (STATIC / name).exists()}
    asset_v["favicon.svg"] = hashlib.sha1(favicon.encode()).hexdigest()[:8]
    theme_text = theme_css(site)
    if theme_text:
        asset_v["theme.css"] = hashlib.sha1(theme_text.encode()).hexdigest()[:8]
    preview_css = {name: themes.render_css(t, with_fonts_import=True) for name, t in themes.THEMES.items()}
    asset_v["themes"] = hashlib.sha1("".join(preview_css.values()).encode()).hexdigest()[:8]
    top_score = max((s.score for s in stories), default=0.0)
    env.globals["heat"] = lambda s: heat(s, top_score)
    cfg = config.load()
    blogs_on = site.blogs_page and bool(cfg.enabled_sources(kind="blog"))
    links_flat = cfg.all_links
    custom_css = brand_files.get("custom.css")
    if custom_css:
        asset_v["custom.css"] = hashlib.sha1(custom_css.encode()).hexdigest()[:8]
    common = {
        "site": site,
        "L": L,
        "accent_css": brand.accent_css(site),
        "owner_css": brand.owner_css(site),
        "theme": site.theme_info,
        "theme_css": bool(theme_text),
        "fonts_url": themes.fonts_url(site.font_families),
        "default_mode": site.default_mode,
        "theme_names": list(themes.THEMES),
        "theme_modes": {n: t.color_mode for n, t in themes.THEMES.items() if t.color_mode != "auto"},
        "picker": [{"name": n, "label": themes.THEMES[n].label} for n in site.picker_themes],
        "custom_css": bool(custom_css),
        "logo_html": Markup(brand_files["logo.html"]) if brand_files.get("logo.html") else None,
        "blogs": blog_posts(articles),
        "blogs_page": blogs_on,
        "rail_links": links_flat[:LINKS_RAIL],
        "links_more": len(links_flat) > LINKS_RAIL or len(cfg.links) > 1,
        "links_page": bool(links_flat),
        "patreon": site.patreon if site.patreon.on else None,
        "asset_v": asset_v,
        "now": now,
        "base_url": base_url,
        "stats": stats(articles, now),
        "ticker": by_time[:TICKER],
        "nav": [{"slug": t, "label": topic_label(t), "page": topic_page(t)} for t in nav_topics(stories, topics)],
        # with few stories "Just in" would only repeat the Top list
        "just_in": by_time[:JUST_IN] if len(stories) > TOP_ROWS else [],
        "pulse_on": site.pace_settings.show_pulse,
        "heating": hot_topics if len(hot_topics) >= 2 else [],
        "solo": solo,
        "dir": text_dir(site.language),
        "og_locale": og_locale(site.language),
        "wordmark_class": wordmark_class(site.name),
        "empty": not stories,
        "has_archive": bool(archive),
        "data_nav": [],
        "data_boxes": [],
    }
    # data pages (config/tracker.yml): prices, firmware, games, release dates and their JSON
    archived = [s for day in sorted(archive, reverse=True) for s in archive[day]]
    tv = tracker_build.prepare(by_score + archived, now, base_url)
    if tv:
        common["data_nav"] = tv["nav"]
        common["data_boxes"] = tv["boxes"]
        common["tv"] = tv

    written: list[Path] = []

    site_desc = short_description(site.meta_description)
    pages: list[str] = []

    def render(template: str, page: str, listed: list[Story] | None = None, **ctx) -> None:
        """page is the folder path relative to the site root: "" (home), "latest/", "ai/"."""
        root = "../" * page.count("/") or "./"
        title = ctx.get("title")
        desc = short_description(f"{title} · {site.meta_description}") if title else site_desc
        if "description" in ctx:   # a page's own summary (data pages)
            desc = short_description(ctx.pop("description"))
        full_title = f"{title} · {site.name}" if title else site.name
        jsonld = page_jsonld(site, base_url, base_url + page, full_title, desc, listed or [], home=page == "")
        jsonld += ctx.pop("jsonld_extra", [])
        html = env.get_template(template).render({**common, **ctx, "page": page, "root": root,
                                                  "description": desc, "jsonld": jsonld})
        path = out / page / "index.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
        written.append(path)
        pages.append(page)

    render("index.html", "", by_score, current="top", title=None,
           lead=by_score[0] if by_score else None, rows=by_score[1:TOP_ROWS], first_rank=2)
    render("list.html", "latest/", by_time, current="latest", title=L["latest"],
           label=L["latest"], rows=by_time, first_rank=1)
    for t in topics:
        members = [s for s in by_score if t in s.topics]
        render("index.html", topic_page(t), members, current=t, title=topic_label(t),
               lead=members[0], rows=members[1:], first_rank=2,
               lead_label=L["biggest_in"].format(topic=topic_label(t)),
               rows_label=L["more_in"].format(topic=topic_label(t)))

    if tv:
        render_data_pages(render, tv, site, base_url)
        for rel, obj in tracker_build.api_files(tv, site.name, base_url).items():
            path = out / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(obj, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
            written.append(path)
        (out / "llms.txt").write_text(tracker_build.llms_txt(tv, site.name, base_url, site_desc), encoding="utf-8")
        written.append(out / "llms.txt")
    else:
        for folder in (*tracker_build.PAGES, "api"):
            shutil.rmtree(out / folder, ignore_errors=True)   # tracking switched off since the last build
        (out / "llms.txt").unlink(missing_ok=True)

    if blogs_on:
        render("blogs.html", "blogs/", None, current="blogs", title=L["blogs_title"],
               posts=all_blog_posts(articles))
    if links_flat:
        render("links.html", "links/", None, current="links", title=L["links"], groups=cfg.links)
    for folder, on in (("blogs", blogs_on), ("links", bool(links_flat))):
        if not on:
            shutil.rmtree(out / folder, ignore_errors=True)   # switched off since the last build

    lastmod: dict[str, datetime] = {}
    if archive:
        day_keys = sorted(archive)
        info = [{"iso": d.isoformat(), "label": long_date(d, L)} for d in day_keys]
        today = archive_mod.local_day(now, site)
        index_rows = []
        for i, d in enumerate(day_keys):
            shown = edits_mod.apply_text(archive[d], owner_edits)[:archive_mod.DAY_SHOW]
            label = info[i]["label"]
            index_rows.append({**info[i], "top": shown[0].headline if shown else ""})
            lo = max(0, min(i - NEARBY_DAYS // 2, len(day_keys) - NEARBY_DAYS))
            page = f"archive/{d.isoformat()}/"
            render("archive_day.html", page, shown, current="archive",
                   title=L["archive_title"].format(date=label), heading=L["archive_title"].format(date=label),
                   intro=L["archive_intro"].format(date=label, zone=site.timezone),
                   rows=shown, day_iso=d.isoformat(),
                   prev_day=info[i - 1] if i > 0 else None,
                   next_day=info[i + 1] if i + 1 < len(day_keys) else None,
                   nearby=list(reversed(info[lo:lo + NEARBY_DAYS])))
            seen = [getattr(s, "last_seen", None) for s in archive[d]]
            seen = [_aware(x) for x in seen if x]
            if d < today and seen:
                lastmod[page] = max(seen)
        render("archive_index.html", "archive/", None, current="archive", title=L["archive"],
               day_list=list(reversed(index_rows)))

    # 404 page: GitHub Pages serves it for any missing address, at that address, so its links
    # must be absolute. Not indexed, not in the sitemap.
    nf = env.get_template("404.html").render(**common, page="404.html", root=base_url, current="",
                                             title=L["not_found_title"], description=site_desc,
                                             jsonld=[], noindex=True)
    (out / "404.html").write_text(nf, encoding="utf-8")
    written.append(out / "404.html")
    (out / "sitemap.xml").write_bytes(sitemap(base_url, pages, now, lastmod))
    (out / "robots.txt").write_text(robots_txt(base_url), encoding="utf-8")
    written += [out / "sitemap.xml", out / "robots.txt"]

    feed = out / "feed.xml"
    feed.write_bytes(_feed(by_score, base_url, now, site))
    written.append(feed)
    icon = out / "favicon.svg"
    icon.write_text(favicon, encoding="utf-8")
    written.append(icon)

    if theme_text:
        (out / "theme.css").write_text(theme_text, encoding="utf-8")
        written.append(out / "theme.css")
    else:
        (out / "theme.css").unlink(missing_ok=True)   # switched back to the default theme

    # every theme as one file with its fonts: ?theme=<name> previews and the visitor picker
    tdir = out / "themes"
    tdir.mkdir(exist_ok=True)
    for old in tdir.glob("*.css"):
        if old.stem not in preview_css:
            old.unlink()
    for name, css in preview_css.items():
        (tdir / f"{name}.css").write_text(css, encoding="utf-8")
        written.append(tdir / f"{name}.css")
    gallery = tdir / "index.html"
    if site.theme_gallery:
        families = [themes.fonts_url(t.fonts) for t in themes.THEMES.values() if t.fonts]
        html = env.get_template("themes.html").render(
            **common, page="themes/", root="../", current="", title=L["themes_title"],
            description=site_desc, jsonld=[], noindex=True, cards=theme_cards(site),
            kinds=themes.KINDS, gallery_fonts=list(dict.fromkeys(families)),
            sample=by_score[0] if by_score else None)
        gallery.write_text(html, encoding="utf-8")
        written.append(gallery)
    else:
        gallery.unlink(missing_ok=True)

    if custom_css:
        (out / "custom.css").write_text(custom_css, encoding="utf-8")
        written.append(out / "custom.css")
    else:
        (out / "custom.css").unlink(missing_ok=True)

    if STATIC.is_dir():
        for f in STATIC.iterdir():
            if f.is_file() and f.name != "favicon.svg":
                shutil.copy2(f, out / f.name)
                written.append(out / f.name)
    return written


def render_data_pages(render, tv: dict, site: config.SiteConfig, base_url: str) -> None:
    """The tracker's pages (tomopress/tracker_build.py), with the site's own rail minus the data boxes."""
    T = tv["L"]
    P = tracker_build.PAGES
    no_boxes = {"data_boxes": []}
    render("devices.html", P["devices"], None, current="devices", title=T["devices_title"], **no_boxes,
           description=T["devices_intro"])
    for v in tv["devices"]:
        d = v["d"]
        price = f" {tv['money'](v['best']['price'])} now." if v["best"] else ""
        low = f" Lowest tracked {tv['money'](v['lowest']['price'])}." if v["lowest"] else ""
        render("device.html", v["page"], v["news"], current="devices", title=d.name, v=v, **no_boxes,
               description=f"{d.name}: price{price}{low} Price history, firmware updates and news.",
               jsonld_extra=[tracker_build.device_jsonld(v, base_url, tv["currency"])])
    render("changes.html", P["changes"], None, current="changes", title=T["changes_title"], **no_boxes,
           description=T["changes_intro"])
    render("firmware.html", P["firmware"], None, current="firmware", title=T["firmware_title"], **no_boxes,
           description=T["firmware_intro"])
    if tv["cfg"].games.steam_deck:
        render("games.html", P["games"], None, current="games", title=T["games_title"], **no_boxes,
               description=T["games_intro"].format(n=len(tv["games"])))
    render("calendar.html", P["calendar"], None, current="calendar", title=T["calendar_title"], **no_boxes,
           description=T["calendar_intro"])
    render("data.html", P["data"], None, current="data", title=T["data_title"], **no_boxes,
           jsonld_extra=[tracker_build.dataset_jsonld(tv, site.name, base_url)])


def main() -> None:
    stories = store.load_stories()
    articles = store.load_articles()
    written = build(stories, articles, store.SITE, utcnow(), archive=archive_mod.load_all())
    log.info("built %d files from %d stories into %s", len(written), len(stories), store.SITE)
