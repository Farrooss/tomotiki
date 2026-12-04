"""Find the RSS/Atom feed behind a website, and check that a feed works.

A site owner usually knows a website, not its feed. `resolve()` turns either into a
verified feed URL, trying (cheapest and most reliable first):

1. the input is already a feed                                  method "feed"
2. <link rel="alternate" type="application/rss+xml|atom+xml">   method "autodiscovery"
   (the site's main feed is preferred over comment feeds)
3. well-known platforms recognised by host (YouTube, Reddit,     method "platform"
   Medium, Substack): their feed URL follows a fixed pattern, so we try it before
   guessing paths (guessing /feed on youtube.com only wastes requests)
4. common paths: /feed, /feed/, /rss, /rss.xml, /atom.xml ...    method "common-path"
5. path patterns: WordPress category/tag feeds (/category/x/feed/), Ghost /rss/
                                                                  method "platform"
6. a Google News `site:` search feed, as a fallback              method "google-news"
   (headlines arrive through news.google.com links; the result says so)

Rules: an honest User-Agent (config.user_agent()), ~15 s timeouts, redirects followed.
HTML is fetched only to find <link> tags and the site's name, never to extract
articles. robots.txt is honoured for those HTML page fetches; feeds are published for
machines, so they are fetched directly.

A feed counts as OK when it parses and has entries. An old newest entry (> 30 days) is a
warning, not a failure: some good sources are quiet.
"""

from __future__ import annotations

import calendar
import re
import shlex
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import feedparser
import httpx

from . import config

TIMEOUT = 15.0
STALE_DAYS = 30            # newest entry older than this -> warning
MAX_TITLES = 10
MAX_DISCOVERED = 4         # feed <link>s tried per page

COMMON_PATHS = ["/feed", "/feed/", "/rss", "/rss.xml", "/atom.xml", "/index.xml", "/feed.xml", "/?feed=rss2"]
FEED_TYPES = {"application/rss+xml", "application/atom+xml", "application/rdf+xml",
              "application/feed+xml", "application/x-rss+xml", "text/xml", "application/xml"}
ACCEPT = ("application/rss+xml, application/atom+xml, application/xml;q=0.9, "
          "text/xml;q=0.9, text/html;q=0.8, */*;q=0.5")


@dataclass
class Resolved:
    """The outcome of resolving one input. `ok` means a working feed was found."""

    input: str
    ok: bool
    feed: str = ""
    name: str = ""
    site: str = ""
    method: str = ""   # "feed" | "autodiscovery" | "common-path" | "platform" | "google-news"
    error: str = ""    # human-readable reason when not ok
    titles: list[str] = field(default_factory=list)  # up to 10 recent entry titles
    latest: datetime | None = None
    items: int = 0
    google_news: dict | None = None   # set when method == "google-news": {"site": ...} for sources.yml
    warning: str = ""  # set when ok but worth a look (stale feed, Google News fallback, whole-site feed)
    suggestion: dict | None = None    # a ready google_news block when the feed is the whole site's, not the section's

    def to_dict(self) -> dict:
        """JSON-friendly form (datetimes as ISO strings)."""
        d = {k: getattr(self, k) for k in self.__dataclass_fields__}
        d["latest"] = self.latest.isoformat() if self.latest else None
        return d


# --------------------------------------------------------------------------- HTTP


def make_client() -> httpx.Client:
    """A sync client with the same manners as the collect stage."""
    return httpx.Client(timeout=TIMEOUT, follow_redirects=True,
                        headers={"User-Agent": config.user_agent(), "Accept": ACCEPT})


@contextmanager
def _client(client: httpx.Client | None):
    """Use the caller's client, or open (and close) our own."""
    if client is not None:
        yield client
        return
    with make_client() as own:
        yield own


def _get(client: httpx.Client, url: str) -> tuple[httpx.Response | None, str]:
    """GET that never raises. Returns (response, "") or (None, reason)."""
    try:
        resp = client.get(url)
    except httpx.HTTPError as exc:
        return None, f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    if resp.status_code != 200:
        return None, f"HTTP {resp.status_code}"
    return resp, ""


def normalize_url(url: str) -> str:
    """'example.com' -> 'https://example.com/'. Keeps paths and queries as given."""
    url = url.strip()
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url.lstrip("/")
    parts = urlsplit(url)
    if not parts.hostname or "." not in parts.hostname and parts.hostname != "localhost":
        return ""
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), _tidy_path(parts.path) or "/", parts.query, ""))


def _tidy_path(path: str) -> str:
    """'//feed.xml' -> '/feed.xml': sites often publish feed links with a doubled slash."""
    return re.sub(r"/{2,}", "/", path)


def tidy_url(url: str) -> str:
    """Collapse doubled slashes in the path of an absolute URL (query kept as is)."""
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, _tidy_path(p.path), p.query, p.fragment))


def _root(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}"


def _host(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


_SLD = {"co", "com", "org", "net", "gov", "ac", "edu", "ltd", "plc"}


def registrable_domain(url_or_host: str) -> str:
    """Simple registrable domain: last two labels, three for co.uk / com.au style suffixes."""
    host = urlsplit(url_or_host).hostname if "://" in url_or_host else url_or_host
    labels = (host or "").lower().strip(".").split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SLD:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


# --------------------------------------------------------------------------- feeds


_NAME_SUFFIX = re.compile(r"\s*[-–—|:»·]?\s*\b(rss|atom)?\s*(2\.0)?\s*(feeds?|rss|atom)\s*$", re.I)
_NAME_PREFIX = re.compile(r"^\s*(rss|atom)\s*(feed)?\s*[-–—|:»·]\s*", re.I)


_SECTIONED = re.compile(r"\s[|–—-]\s|\s:\s")


def outlet_part(name: str, url: str) -> str:
    """'Manchester United | The Guardian' on theguardian.com -> 'The Guardian'.

    Picks the part of a sectioned title whose letters appear in the site's host name; keeps
    the name unchanged when no part (or the whole name) matches.
    """
    parts = [p.strip() for p in _SECTIONED.split(name) if p.strip()]
    if len(parts) < 2:
        return name
    host = re.sub(r"[^a-z0-9]", "", (urlsplit(url).hostname or "").lower().removeprefix("www."))
    for part in parts:
        key = re.sub(r"[^a-z0-9]", "", part.lower())
        if len(key) >= 3 and key in host:
            return part
    return name


def clean_name(title: str) -> str:
    """Feed titles often carry noise: 'Example News - RSS Feed' -> 'Example News'."""
    name = " ".join((title or "").split())
    for _ in range(3):
        stripped = _NAME_PREFIX.sub("", _NAME_SUFFIX.sub("", name)).strip(" -–—|:»·")
        if stripped == name:
            break
        name = stripped
    return name


def _entry_time(entry) -> datetime | None:
    struct = entry.get("published_parsed") or entry.get("updated_parsed")
    if not struct:
        return None
    return datetime.fromtimestamp(calendar.timegm(struct), tz=timezone.utc)


def _parse(content: bytes):
    """feedparser result if the bytes are an RSS/Atom document, else None."""
    parsed = feedparser.parse(content)
    return parsed if parsed.get("version") else None


def feed_result(url: str, content: bytes, now: datetime | None = None) -> Resolved:
    """Judge already-fetched bytes as a feed: entries, titles, recency, name."""
    now = now or datetime.now(timezone.utc)
    parsed = _parse(content)
    if parsed is None:
        return Resolved(input=url, ok=False, feed=url, error="not an RSS/Atom feed")
    entries = parsed.entries
    meta = parsed.get("feed", {})
    r = Resolved(input=url, ok=bool(entries), feed=url, method="feed",
                 name=clean_name(meta.get("title", "")), site=meta.get("link", "") or "",
                 items=len(entries))
    if not entries:
        r.error = "the feed parses but has no entries"
        return r
    times = [t for t in (_entry_time(e) for e in entries) if t]
    r.latest = min(max(times), now) if times else None
    from .collect import clean_text  # same title cleanup as the site uses

    r.titles = [t for t in (clean_text(e.get("title")) for e in entries) if t][:MAX_TITLES]
    if r.latest is None:
        r.warning = "entries carry no dates"
    elif now - r.latest > timedelta(days=STALE_DAYS):
        r.warning = f"newest entry is {(now - r.latest).days} days old"
    return r


def check_feed(url: str, client: httpx.Client | None = None) -> Resolved:
    """Fetch a feed URL and report whether it works (parses, has entries, how recent)."""
    with _client(client) as c:
        resp, err = _get(c, url)
    if resp is None:
        return Resolved(input=url, ok=False, feed=url, error=err)
    r = feed_result(url, resp.content)
    r.input = url
    return r


# --------------------------------------------------------------------------- HTML


class _PageParser(HTMLParser):
    """Collects feed <link>s, the page title, og:site_name and the generator."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.feeds: list[tuple[str, str]] = []   # (href, title)
        self.title = ""
        self.site_name = ""
        self.generator = ""
        self.canonical = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "link":
            rel = a.get("rel", "").lower().split()
            if "alternate" in rel and a.get("type", "").lower().split(";")[0].strip() in FEED_TYPES and a.get("href"):
                self.feeds.append((a["href"].strip(), a.get("title", "")))
            if "canonical" in rel:
                self.canonical = a.get("href", "")
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key == "og:site_name":
                self.site_name = a.get("content", "").strip()
            elif key == "generator":
                self.generator = a.get("content", "")
        elif tag == "title" and not self.title:
            self._in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


@dataclass
class Page:
    url: str
    html: str
    info: _PageParser

    @property
    def site_name(self) -> str:
        """og:site_name, else the first meaningful part of <title> ('Example | News' -> 'Example')."""
        if self.info.site_name:
            return self.info.site_name
        parts = [p.strip() for p in re.split(r"\s+[|–—-]\s+|\s+:\s+", " ".join(self.info.title.split())) if p.strip()]
        parts = [p for p in parts if p.lower() not in {"home", "homepage", "home page", "start"}]
        return parts[0] if parts else ""


def parse_page(url: str, html: str) -> Page:
    p = _PageParser()
    try:
        p.feed(html)
    except Exception:  # broken HTML: keep whatever was collected
        pass
    return Page(url=url, html=html, info=p)


def discovered_feeds(page: Page) -> list[str]:
    """Feed URLs announced by the page, main feed first, comment feeds last."""
    def is_comments(item: tuple[str, str]) -> bool:
        href, title = item
        return bool(re.search(r"comment", href + " " + title, re.I))

    out: list[str] = []
    for href, _ in sorted(page.info.feeds, key=is_comments):  # stable: keeps page order otherwise
        full = tidy_url(urljoin(page.url, href))
        if full.startswith(("http://", "https://")) and full not in out:
            out.append(full)
    return out


def robots_allows(client: httpx.Client, url: str, cache: dict | None = None) -> bool:
    """True unless the site's robots.txt disallows our agent for this HTML page.

    Unreachable or missing robots.txt means allowed (the usual convention).
    """
    root = _root(url)
    cache = {} if cache is None else cache
    if root not in cache:
        rp = None
        resp, _ = _get(client, root + "/robots.txt")
        if resp is not None and "html" not in resp.headers.get("content-type", ""):
            rp = RobotFileParser()
            rp.parse(resp.text.splitlines())
        cache[root] = rp
    rp = cache[root]
    return True if rp is None else rp.can_fetch("tomopress", url)


# --------------------------------------------------------------------------- platforms

_YT_CHANNEL = re.compile(r"(?:channel_id=|/channel/|\"channelId\"\s*:\s*\"|\"externalId\"\s*:\s*\"|itemprop=\"(?:channelId|identifier)\"\s+content=\")(UC[\w-]{22})")


def host_platform_feeds(url: str, page: Page | None) -> list[str]:
    """Feed URLs for platforms recognisable by host, where the pattern is fixed."""
    host, path = _host(url), urlsplit(url).path.rstrip("/")
    segs = [s for s in path.split("/") if s]
    if host in {"youtube.com", "m.youtube.com"}:
        if len(segs) >= 2 and segs[0] == "channel":
            return [f"https://www.youtube.com/feeds/videos.xml?channel_id={segs[1]}"]
        m = _YT_CHANNEL.search(page.html) if page else None
        return [f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1)}"] if m else []
    if host in {"reddit.com", "old.reddit.com"} and len(segs) >= 2 and segs[0] in {"r", "user", "u"}:
        return [f"https://www.reddit.com/{segs[0]}/{segs[1]}/.rss"]
    if host == "medium.com" and segs:
        return [f"https://medium.com/feed/{segs[0]}"]
    if host.endswith(".substack.com") or host.endswith(".medium.com"):
        return [_root(url) + "/feed"]
    return []


def section_feeds(url: str) -> list[str]:
    """Feed URLs a section/tag page might have: its path + /feed, /rss ..., WordPress tag/category feeds."""
    base = tidy_url(url.split("?")[0]).rstrip("/")
    root = _root(url)
    if base == root:
        return []
    last = base.rsplit("/", 1)[-1]
    out = [base + "/feed", base + "/feed/", base + "/rss", base + "/rss/", base + ".rss", base + "/rss.xml"]
    if last:
        out += [f"{root}/tag/{last}/feed/", f"{root}/category/{last}/feed/"]
    return out


def path_platform_feeds(url: str, page: Page | None) -> list[str]:
    """Patterns tried after the common paths: WordPress section feeds and Ghost."""
    root = _root(url)
    return [u for u in section_feeds(url) if u.endswith(("/feed/", "/rss/"))] + [root + "/rss/"]


# Feed paths that belong to the whole site, not to a section.
_SITE_FEED_PATHS = {"", "/feed", "/rss", "/rss.xml", "/atom.xml", "/index.xml", "/feed.xml", "/rss.php",
                    "/feed.php", "/index.rss", "/feed/rss", "/feed/atom", "/rss/index.xml", "/rss/all",
                    "/atom", "/news/rss.xml", "/?feed=rss2"}
_GENERIC_SEGMENTS = {"blog", "blogs", "news", "articles", "posts", "home", "index", "latest", "updates",
                     "press", "feed", "rss", "archive", "all"}
_PLATFORM_HOSTS = ("youtube.com", "reddit.com", "medium.com", "substack.com")


def section_path(url: str) -> str:
    """The path of a section/tag page ('/tag/rust'), or '' for a homepage or a plain blog index."""
    path = tidy_url(urlsplit(url).path).rstrip("/")
    segs = [s for s in path.split("/") if s]
    if not segs or _looks_like_feed(url):
        return ""
    if len(segs) == 1 and (segs[0].lower() in _GENERIC_SEGMENTS or re.fullmatch(r"[a-z]{2}([-_][a-zA-Z]{2})?", segs[0])):
        return ""
    return path


def is_whole_site_feed(feed: str, input_url: str, method: str, discovered_on_page: bool = False) -> bool:
    """True when `feed` is the site's general feed (or another host's) rather than the input section's."""
    if registrable_domain(feed) != registrable_domain(input_url):
        return True
    fp = urlsplit(feed)
    path = (fp.path.rstrip("/") or "").lower()
    if path in _SITE_FEED_PATHS and (not fp.query or fp.query.startswith("feed=")):
        return True
    return method == "common-path"


def section_suggestion(url: str) -> dict:
    """The google_news block that follows a section page: site host+path, keywords from the last segment."""
    seg = section_path(url).rsplit("/", 1)[-1]
    seg = re.sub(r"\.\w{2,5}$", "", seg)
    words = " ".join(re.split(r"[-_+\s]+", seg)).strip()
    block = google_news_fallback(url)  # site: host + path; the section name also goes in as a title keyword
    if words:
        block["keywords"] = f'intitle:"{words}"'
    return block


def google_news_fallback(url: str) -> dict:
    """The `google_news:` block for sources.yml: site: search limited to host (+ path)."""
    host = _host(url)
    path = urlsplit(url).path.strip("/")
    return {"site": f"{host}/{path}" if path else host}


# --------------------------------------------------------------------------- resolve


class _Resolver:
    """One resolve() run: remembers what was tried so no URL is fetched twice."""

    def __init__(self, client: httpx.Client, lang: str):
        self.c = client
        self.lang = lang
        self.tried: set[str] = set()
        self.errors: list[str] = []
        self.robots: dict = {}

    def try_feed(self, url: str, method: str) -> Resolved | None:
        if url in self.tried:
            return None
        self.tried.add(url)
        r = check_feed(url, self.c)
        if r.ok:
            r.method = method
            r.feed = url
            return r
        self.errors.append(f"{url}: {r.error}")
        return None

    def try_all(self, urls: list[str], method: str) -> Resolved | None:
        for u in urls:
            if (r := self.try_feed(u, method)):
                return r
        return None

    def fetch_input(self, url: str) -> tuple[Resolved | None, Page | None]:
        """GET the input once: it is either a feed (done) or a page to inspect."""
        self.tried.add(url)
        if not _looks_like_feed(url) and not robots_allows(self.c, url, self.robots):
            self.errors.append(f"{url}: robots.txt disallows fetching this page; tried feed paths only")
            return None, None
        resp, err = _get(self.c, url)
        if resp is None:
            self.errors.append(f"{url}: {err}")
            return None, None
        final = str(resp.url)
        if _parse(resp.content) is not None:
            r = feed_result(final, resp.content)
            r.method = "feed"
            return r, None
        return None, parse_page(final, resp.text)

    def run(self, raw: str, allow_google_news: bool) -> Resolved:
        url = normalize_url(raw)
        if not url:
            return Resolved(input=raw, ok=False, error="not a website address")
        direct, page = self.fetch_input(url)
        if direct is not None:
            if direct.ok:
                return self._direct(direct, url)
            self.errors.append(f"{url}: {direct.error}")
        base = page.url if page else url
        found = (
            (page and self.try_all(discovered_feeds(page)[:MAX_DISCOVERED], "autodiscovery"))
            or self.try_all(host_platform_feeds(base, page), "platform")
            or self.try_all([_root(base) + p for p in COMMON_PATHS], "common-path")
            or self.try_all(path_platform_feeds(base, page), "platform")
        )
        if found:
            found = self._section_check(found, base, url)
            found.site = _root(base) + "/"
            if page and (not found.name or (page.info.site_name and _SECTIONED.search(found.name))):
                # Section feeds are titled "Manchester United | The Guardian" or "MEN - Manchester
                # United FC"; the page's og:site_name ("The Guardian") is the outlet's real name.
                found.name = page.site_name or found.name
            found.name = outlet_part(found.name, base)
            return found
        if allow_google_news:
            if (gn := self.google_news(base, page)):
                return gn
        return Resolved(input=raw, ok=False, site=_root(base) + "/",
                        name=page.site_name if page else "",
                        error="no feed found" + (f" (last tries: {'; '.join(self.errors[-3:])})" if self.errors else ""))

    def _direct(self, r: Resolved, url: str) -> Resolved:
        """The input is itself a working feed: keep it, tidy site/name, structure Google News searches."""
        gn = parse_google_news_url(r.feed)
        if gn:
            r.google_news = gn
            r.site = f"https://{gn['site'].split('/')[0]}/" if gn.get("site") else ""
            r.name = (gn["site"].split("/")[0] if gn.get("site") else f"Google News: {gn.get('keywords', '')[:40]}")
            if gn.get("site"):
                r.name += " (Google News)"
            r.method = "google-news"
            return r
        link = r.site
        if (link.startswith(("http://", "https://")) and registrable_domain(link) == registrable_domain(r.feed)
                and not _looks_like_feed(link)):
            r.site = link
        else:
            r.site = _root(r.feed) + "/"
        return r

    def _section_check(self, found: Resolved, base: str, given: str) -> Resolved:
        """A section/tag page that resolved to the whole site's feed: look for the section's own feed."""
        section = section_path(given)
        if not section or _host(base).endswith(_PLATFORM_HOSTS):
            return found
        if not is_whole_site_feed(found.feed, given, found.method):
            return found
        site_titles = found.titles[:5]
        for cand in section_feeds(base):
            if cand in self.tried:
                continue
            r = self.try_feed(cand, "platform")
            if r and r.titles[:5] != site_titles:
                return r
        found.suggestion = section_suggestion(given)
        kw = found.suggestion.get("keywords", "")
        found.warning = (f"This is the whole site's feed, not just {section}. Consider a Google News search: "
                         f"--keywords {shlex.quote(kw)}" if kw else
                         f"This is the whole site's feed, not just {section}.")
        return found

    def google_news(self, url: str, page: Page | None) -> Resolved | None:
        block = google_news_fallback(url)
        feed = config.GoogleNews(**block).url(self.lang)
        r = check_feed(feed, self.c)
        if not r.ok:
            self.errors.append(f"Google News site:{block['site']}: {r.error or 'no recent items'}")
            return None
        r.method = "google-news"
        r.google_news = block
        r.site = _root(url) + "/"
        r.name = (page.site_name if page else "") or _host(url)
        r.warning = ("fallback: no feed of its own, so this uses a Google News search for "
                     f"site:{block['site']} (links go through news.google.com)")
        return r


def parse_google_news_url(url: str) -> dict | None:
    """A news.google.com/rss/search URL as a `google_news:` block, or None if it cannot be expressed.

    q -> site: / keywords / when:Nd -> days; hl, gl -> lang, country.
    """
    p = urlsplit(url)
    if p.hostname != "news.google.com" or not p.path.startswith("/rss/search"):
        return None
    qs = parse_qs(p.query)
    q = (qs.get("q") or [""])[0]
    sites = re.findall(r"(?<!\S)site:(\S+)", q)
    whens = re.findall(r"(?<!\S)when:(\S+)", q)
    if len(sites) > 1 or len(whens) > 1 or (whens and not re.fullmatch(r"\d+d", whens[0])):
        return None
    rest = re.sub(r"(?<!\S)(site|when):\S+", " ", q)
    rest = " ".join(rest.split())
    if not sites and not rest:
        return None
    block: dict = {}
    if sites:
        block["site"] = sites[0].rstrip("/")
    if rest:
        block["keywords"] = rest
    if whens:
        block["days"] = int(whens[0][:-1])
    if qs.get("hl"):
        block["lang"] = qs["hl"][0]
    if qs.get("gl"):
        block["country"] = qs["gl"][0]
    return block


def _looks_like_feed(url: str) -> bool:
    parts = urlsplit(url)
    if parts.hostname == "news.google.com" and parts.path.startswith("/rss"):
        return True
    path = parts.path.lower().rstrip("/")
    return path.endswith((".xml", ".rss", ".atom", "/feed", "/rss", "/atom")) or "feed=" in url


def resolve(url: str, lang: str = "en", client: httpx.Client | None = None,
            allow_google_news: bool = True) -> Resolved:
    """Find and verify the feed for a website or feed URL. Never raises for network errors."""
    with _client(client) as c:
        r = _Resolver(c, lang).run(url, allow_google_news)
    r.input = url
    return r


def resolve_many(urls: list[str], lang: str = "en", client: httpx.Client | None = None,
                 allow_google_news: bool = True, workers: int = 8) -> list[Resolved]:
    """resolve() several inputs in parallel threads (httpx.Client is thread-safe). Keeps order."""
    with _client(client) as c, ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda u: resolve(u, lang, c, allow_google_news), urls))


def check_many(urls: list[str], client: httpx.Client | None = None, workers: int = 8) -> list[Resolved]:
    """check_feed() several feeds in parallel threads. Keeps order."""
    with _client(client) as c, ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda u: check_feed(u, c), urls))
