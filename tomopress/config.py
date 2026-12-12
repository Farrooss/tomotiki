"""Site configuration: everything a site owner chooses lives in config/ as YAML.

    config/site.yml      name, tagline, subject, language, colours, pace, labels ...
    config/sources.yml   the feeds to read
    config/topics.yml    topic rules (optional; no topics = just Top + Latest)
    config/links.yml     links for the Links box and /links/ page (optional)

The engine never hard-codes a subject. Every stage asks this module.

Paths: the project root is env TOMOPRESS_ROOT (default: the repo containing this package);
the config folder is env TOMOPRESS_CONFIG (default: <root>/config). Tests point both at
fixtures. `load()` is cached; call `reset()` after changing the environment.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote_plus

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from . import themes
from .models import Source


class ConfigError(Exception):
    """A config file is missing or invalid. The message is meant for the site owner."""


# --------------------------------------------------------------------------- pace


@dataclass(frozen=True)
class Pace:
    window_h: float          # how long articles are kept (collect)
    span_h: float            # max time span of one story (cluster)
    half_life_h: float       # each outlet's heat halves this often
    stale_after_h: float     # no new coverage for this long -> story fades fast
    stale_half_life_h: float
    update_every_h: float    # default update interval
    weight_damp: float       # how much a source's weight counts in ranking (0 = all equal)
    show_pulse: bool         # the lead card's "last 2 hours" chart only means something when fast


PACES: dict[str, Pace] = {
    # tomotiki's tuned settings: busy subjects with many outlets (tech, politics, big clubs)
    "fast": Pace(48, 36, 12, 6, 6, 2, 0.15, True),
    # most niches: a few stories a day
    "normal": Pace(96, 72, 24, 12, 12, 3, 0.25, True),
    # quiet niches: a few stories a week (a hobby, a small town, a research field). Few stories
    # are covered by more than one outlet, so the source's weight matters more.
    "slow": Pace(240, 120, 72, 36, 36, 6, 0.45, False),
}

BLOG_WINDOW_H = 60 * 24   # blogs post rarely: keep their posts for 60 days (they are never ranked)


# --------------------------------------------------------------------------- embeddings

ENGLISH_MODEL = "BAAI/bge-small-en-v1.5"
MULTILINGUAL_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
# Same-event similarity threshold per model (scales differ between models), for a BROAD
# subject. `threshold: auto` (the default) raises it for narrow subjects, see auto_threshold().
THRESHOLDS = {
    ENGLISH_MODEL: 0.74,        # tuned on 2,314 tech articles (tomotiki, Dec 2026)
    MULTILINGUAL_MODEL: 0.72,   # first estimate; re-tune on real data
}
DEFAULT_THRESHOLD = 0.74
# How narrow a site is = length of the mean of its normalised article vectors (0 = articles point
# every which way, 1 = all identical). Measured with bge-small-en (Dec 2026): tech 0.70 (best
# threshold 0.74), one football club 0.81 (best 0.78), one programming language 0.80 (0.78-0.80).
# On a narrow site every article shares the subject ("Manchester United ..."), which lifts all
# similarities, so the threshold must rise with it. Per model: (spread of a broad site, slope).
NARROWNESS = {
    ENGLISH_MODEL: (0.70, 0.40),
    MULTILINGUAL_MODEL: (0.70, 0.40),
}
AUTO_MAX_RAISE = 0.08


def auto_threshold(model: str, narrowness: float) -> float:
    """Threshold for `threshold: auto`: the model's base, raised for narrow subjects (capped)."""
    base = THRESHOLDS.get(model, DEFAULT_THRESHOLD)
    ref, slope = NARROWNESS.get(model, (0.70, 0.40))
    return round(base + min(AUTO_MAX_RAISE, max(0.0, narrowness - ref) * slope), 3)

# Languages written without spaces between words: topic rules match substrings there.
NO_SPACE_LANGS = {"zh", "ja", "ko", "th", "lo", "km", "my"}


# --------------------------------------------------------------------------- labels

DEFAULT_LABELS: dict[str, str] = {
    "live": "LIVE",
    "listening": "Listening to the feeds…",
    "skip": "Skip to stories",
    "top": "Top",
    "latest": "Latest",
    "rss": "RSS",
    "sources": "sources",
    "source": "source",
    "articles_today": "articles today",
    "updated_utc": "updated UTC",
    "since_refresh": "since refresh",
    "biggest": "Biggest story right now",
    "also_big": "Also big",
    "biggest_in": "Biggest in {topic} right now",
    "more_in": "More {topic}",
    "just_in": "Just in",
    "heating": "Heating up today",
    "outlet": "outlet",
    "outlets": "outlets",
    "covering": "covering",
    "first_to_report": "first to report",
    "first_reported_by": "first reported by {source}",
    "rewritten": "rewritten",
    "rewritten_short": "rw",
    "rewritten_title": "Headline rewritten to be specific; original below",
    "original_headline": "Original headline:",
    "warming_title": "Warming up",
    "warming_body": "First stories arrive with the next update. The site is reading the feeds and working out what everyone is covering.",
    "footer_ranked": "Ranked automatically from {count} {sources} · every headline links to its publisher",
    "built": "Built",
    "now": "now",
    "just_now": "just now",
    "ago": "{age} ago",
    "min": "min",
    "theme_auto": "Auto",
    "theme_light": "Light",
    "theme_dark": "Dark",
    "contact": "Contact",
    "credit": "Runs on tomopress",
    "blogs": "From the bloggers",
    "age_m": "{n}m",
    "age_h": "{n}h",
    "age_d": "{n}d",
    "home_aria": "{name}, home",
    "nav_aria": "Sections",
    "ticker_aria": "Newest headlines",
    "top_aria": "Top stories",
    "rail_aria": "Just in, topics and blogs",
    "theme_aria": "Colour theme: {mode}. Click to change.",
    "theme_auto_long": "automatic (follows your system)",
    "pulse_aria": "Articles per 15 minutes over the last 2 hours: {counts}",
    "outlet_story": "{outlet}’s story",
    "more_outlets": "Show {n} more outlets",
    "reported_by": "Reported by",
    "read_story": "Read the story",
    "not_found_title": "Page not found",
    "not_found_body": "This page doesn’t exist, or it has moved. Today’s stories are on the front page.",
    "back_home": "Go to the front page",
    "density_aria": "Text size and spacing",
    "density_smaller": "More compact",
    "density_bigger": "Bigger",
    "density_compact": "Compact",
    "density_comfortable": "Comfortable",
    "density_big": "Big",
    "archive": "Archive",
    "archive_title": "Top stories of {date}",
    "archive_intro": "The stories that ranked highest on {date}. Times are {zone}.",
    "archive_index_intro": "The top stories of every day since the site began.",
    "archive_empty": "Nothing archived yet. The first day appears after the next update.",
    "archive_prev": "Previous day",
    "archive_next": "Next day",
    "archive_more": "Earlier days",
    "date_long": "{day} {month} {year}",
    "months": "January, February, March, April, May, June, July, August, September, October, November, December",
    "look": "Look",
    "look_aria": "Look of this site",
    "themes_title": "Themes",
    "themes_intro": "Every look this site can wear, each with a dark and a light mode. Preview one on the front page with today’s stories; visitors keep seeing the site’s own theme.",
    "themes_preview": "Preview",
    "themes_current": "In use",
    "themes_contrast": "Text contrast {ratio}:1",
    "blogs_title": "Blogs",
    "blogs_intro": "The newest posts from the blogs this site follows, newest first. Blog posts are listed, not ranked.",
    "blogs_all": "All blog posts",
    "blogs_empty": "No blog posts yet. They appear after the next update.",
    "links": "Links",
    "links_intro": "Other places worth a visit.",
    "links_all": "All links",
    "patreon_title": "Support {name}",
    "patreon_text": "{name} is free to read and has no ads. If it is useful to you, you can support it on Patreon.",
    "patreon_button": "Support on Patreon",
    # theme-builder: add new labels above this line
}


# --------------------------------------------------------------------------- languages

LOCALES = Path(__file__).resolve().parent / "locales"


@lru_cache(maxsize=None)
def locale_pack(language: str) -> dict:
    """The built-in translation for a language code, or {} for English / unknown languages.

    Looks for tomopress/locales/<code>.yml with the full code first (pt-br.yml), then the
    primary subtag (pt.yml). A pack holds `name` (the language's own name), `labels` (every
    DEFAULT_LABELS key) and `thousands` (the digit-group separator)."""
    code = language.strip().lower().replace("_", "-")
    for name in dict.fromkeys((code, code.split("-")[0])):
        path = LOCALES / f"{name}.yml"
        if name and path.is_file():
            return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {}


def builtin_languages() -> dict[str, str]:
    """Language code -> its own name, for every built-in translation (English included)."""
    out = {"en": "English"}
    for path in sorted(LOCALES.glob("*.yml")):
        out[path.stem] = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("name", path.stem)
    return out


# --------------------------------------------------------------------------- models


class Accent(BaseModel):
    """Two accent colours per theme. Defaults are tomotiki's orange and amber."""

    hot: str = "#ff6a3d"
    warm: str = "#ffb347"
    hot_light: str = "#d4451a"   # same accents, darker for the light theme
    warm_light: str = "#b86e05"

    @field_validator("*")
    @classmethod
    def _hex(cls, v: str) -> str:
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
            raise ValueError(f"colour must look like #ff6a3d, got {v!r}")
        return v.lower()


PATREON_URL = re.compile(r"https://(www\.)?patreon\.com/[A-Za-z0-9_\-./?=&%]+")


class Patreon(BaseModel):
    """An optional "Support us on Patreon" box in the rail and a link in the footer. Off by default."""

    enabled: bool = False
    url: str = ""        # your Patreon page, e.g. https://www.patreon.com/yourname
    text: str = ""       # one or two sentences; default: the patreon_text label
    button: str = ""     # the button's words; default: the patreon_button label

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = (v or "").strip()
        if v and not PATREON_URL.fullmatch(v):
            raise ValueError(f"url must be your Patreon page, like https://www.patreon.com/yourname (got {v!r})")
        return v

    @model_validator(mode="after")
    def _needs_url(self) -> "Patreon":
        if self.enabled and not self.url:
            raise ValueError("enabled: true needs url: your Patreon page, like https://www.patreon.com/yourname")
        return self

    @property
    def on(self) -> bool:
        return self.enabled and bool(self.url)


class SiteConfig(BaseModel):
    name: str                                  # shown as the wordmark, in titles and the feed
    tagline: str = ""                          # one or two short lines (use \n for a break)
    subject: str                               # one sentence: what the site covers (rewrite prompt, docs)
    description: str = ""                      # meta description; default built from tagline/subject
    language: str = "en"                       # BCP-47 code, e.g. en, de, pt-BR, ja
    base_url: str = ""                         # e.g. https://example.com/ ; default from GITHUB_REPOSITORY
    pace: Literal["fast", "normal", "slow"] = "normal"
    update_every_hours: float | None = None    # default: the pace's interval
    theme: str = themes.DEFAULT_THEME          # look of the site: docs/THEMES.md
    accent: Accent = Field(default_factory=Accent)   # overrides the theme's accent colours
    palette: dict[str, dict[str, str]] = Field(default_factory=dict)  # any theme colour, per mode
    fonts: dict[str, str] = Field(default_factory=dict)   # headline/body/mono/brand: Google Fonts family
    color_mode: Literal["auto", "light", "dark", "theme"] = "theme"   # first visit; theme = the theme's own
    theme_gallery: bool = False                # build /themes/: every theme, with a live preview link
    theme_picker: bool | list[str] = False     # let visitors pick a look (true = all themes)
    entities: str = "people, organisations, places and numbers"   # what headlines should name
    embedding_model: str = "auto"              # auto = English model for en, multilingual otherwise
    threshold: float | Literal["auto"] = "auto"  # same-event similarity; auto = per model + subject narrowness
    require: str = ""                          # regex; keep only news articles matching it (title + summary)
    exclude: str = ""                          # regex; drop articles matching it (e.g. betting spam)
    rewrite: bool = True                       # use Claude when ANTHROPIC_API_KEY is set
    model: str = "claude-haiku-5-5"            # Claude model for rewriting / setup helpers
    contact: str = ""                          # email or URL shown in the footer (takedown requests)
    credit: bool = True                        # small "Runs on tomopress" link in the footer
    google_site_verification: str = ""         # Search Console "HTML tag" code (content="..." only)
    bing_site_verification: str = ""           # Bing Webmaster Tools msvalidate.01 code
    timezone: str = "UTC"                      # IANA name, e.g. Europe/Berlin: when an archive day starts
    labels: dict[str, str] = Field(default_factory=dict)  # override any DEFAULT_LABELS entry
    blogs_page: bool = True                    # /blogs/: every recent post of the kind: blog sources
    patreon: Patreon = Field(default_factory=Patreon)   # optional support box (off by default)

    @field_validator("name", "subject")
    @classmethod
    def _not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("must not be empty")
        return v.strip()

    @field_validator("theme")
    @classmethod
    def _known_theme(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in themes.THEMES:
            raise ValueError(f"unknown theme {v!r}; choose one of: {', '.join(themes.THEMES)}")
        return v

    @field_validator("palette")
    @classmethod
    def _palette(cls, v: dict) -> dict:
        unknown = sorted(set(v) - {"dark", "light"})
        if unknown:
            raise ValueError(f"palette takes dark: and light:, not {unknown}")
        try:
            return themes.check_modes(v, "palette.", required=False)
        except themes.ThemeError as e:
            raise ValueError(str(e)) from None

    @field_validator("fonts")
    @classmethod
    def _fonts(cls, v: dict) -> dict:
        unknown = sorted(set(v) - set(themes.FONT_ROLES))
        if unknown:
            raise ValueError(f"fonts takes {', '.join(themes.FONT_ROLES)}, not {unknown}")
        try:
            return {k: themes.check_family(f) for k, f in v.items()}
        except themes.ThemeError as e:
            raise ValueError(str(e)) from None

    @field_validator("theme_picker")
    @classmethod
    def _picker(cls, v):
        if isinstance(v, list):
            names = [str(n).strip().lower() for n in v]
            unknown = [n for n in names if n not in themes.THEMES]
            if unknown:
                raise ValueError(f"unknown theme(s) {unknown}; choose from: {', '.join(themes.THEMES)}")
            return names
        return v

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, v: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        v = (v or "UTC").strip()
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"unknown time zone {v!r}; use a name like Europe/Berlin or America/New_York") from None
        return v

    @property
    def tz(self):
        from zoneinfo import ZoneInfo

        return ZoneInfo(self.timezone)

    @field_validator("google_site_verification", "bing_site_verification")
    @classmethod
    def _verification(cls, v: str) -> str:
        v = v.strip()
        m = re.search(r'content=["\']([^"\']+)["\']', v)   # the whole <meta> tag pasted: keep the code
        v = m.group(1) if m else v
        if v and not re.fullmatch(r"[A-Za-z0-9_\-]{8,120}", v):
            raise ValueError("paste the code from the verification tag (letters, digits, - and _)")
        return v

    @field_validator("require", "exclude")
    @classmethod
    def _regex(cls, v: str) -> str:
        if v:
            try:
                re.compile(v)
            except re.error as e:
                raise ValueError(f"not a valid pattern: {e}") from e
        return v

    @field_validator("labels")
    @classmethod
    def _known_labels(cls, v: dict[str, str]) -> dict[str, str]:
        unknown = sorted(set(v) - set(DEFAULT_LABELS))
        if unknown:
            raise ValueError(f"unknown label(s) {unknown}; known: {sorted(DEFAULT_LABELS)}")
        import string

        for key, text in v.items():
            # a translated label must use the same {placeholders} as the English one
            wanted = {f for _, f, _, _ in string.Formatter().parse(DEFAULT_LABELS[key]) if f}
            try:
                used = {f for _, f, _, _ in string.Formatter().parse(text) if f}
            except ValueError as e:
                raise ValueError(f"label {key!r}: {e} (use {{{{ and }}}} for literal braces)") from e
            if used - wanted:
                hint = ", ".join("{" + w + "}" for w in sorted(wanted)) or "none"
                raise ValueError(f"label {key!r} uses {sorted(used - wanted)}; allowed placeholders: {hint}")
        return v

    # ---- derived
    @property
    def lang(self) -> str:
        """Primary language subtag: 'pt-BR' -> 'pt'."""
        return self.language.split("-")[0].lower()

    @property
    def pace_settings(self) -> Pace:
        return PACES[self.pace]

    @property
    def update_interval_h(self) -> float:
        return self.update_every_hours or self.pace_settings.update_every_h

    @property
    def embedding(self) -> str:
        if self.embedding_model != "auto":
            return self.embedding_model
        return ENGLISH_MODEL if self.lang == "en" else MULTILINGUAL_MODEL

    @property
    def similarity_threshold(self) -> float | None:
        """A fixed threshold, or None for auto (the cluster stage measures the articles)."""
        env = os.environ.get("TOMOPRESS_THRESHOLD")
        if env:
            return float(env)
        if self.threshold != "auto":
            return float(self.threshold)
        return None

    @property
    def theme_info(self) -> themes.Theme:
        return themes.get(self.theme)

    @property
    def picker_themes(self) -> list[str]:
        """Themes a visitor may pick (the site's own first); [] = no picker."""
        if not self.theme_picker:
            return []
        names = list(themes.THEMES) if self.theme_picker is True else list(self.theme_picker)
        return [self.theme] + [n for n in names if n != self.theme]

    @property
    def default_mode(self) -> str:
        """auto, light or dark: what a first-time visitor sees."""
        return self.theme_info.color_mode if self.color_mode == "theme" else self.color_mode

    @property
    def owner_accent(self) -> dict[str, str]:
        """Only the accent colours written in site.yml."""
        return {k: getattr(self.accent, k) for k in self.accent.model_fields_set}

    @property
    def font_stacks(self) -> dict[str, str]:
        """Font stacks with site.yml `fonts:` on top of the theme's."""
        out = dict(self.theme_info.stacks)
        for role, fam in self.fonts.items():
            name = fam.split(":")[0].strip()
            out[role] = f'"{name}",' + out.get(role, "system-ui,sans-serif")
        return out

    @property
    def font_families(self) -> tuple[str, ...]:
        """Google Fonts to load: the theme's families, then any named in site.yml `fonts:`."""
        return tuple(dict.fromkeys([*self.theme_info.fonts, *self.fonts.values()]))

    @property
    def tokens(self) -> tuple[dict[str, str], dict[str, str]]:
        """Dark and light colour tokens in use (theme + palette + accent)."""
        return themes.merged(self.theme_info, self.palette, self.owner_accent)

    @property
    def colours(self) -> Accent:
        """The accent colours in use: the theme's, with any set in site.yml on top."""
        chosen = {k: getattr(self.accent, k) for k in self.accent.model_fields_set}
        return Accent(**{**self.theme_info.accent, **chosen})

    @property
    def all_labels(self) -> dict[str, str]:
        """English defaults, then the built-in translation for the site language, then site.yml."""
        return {**DEFAULT_LABELS, **locale_pack(self.language).get("labels", {}), **self.labels}

    @property
    def thousands_sep(self) -> str:
        return locale_pack(self.language).get("thousands", ",")

    @property
    def tagline_lines(self) -> list[str]:
        return [line.strip() for line in self.tagline.splitlines() if line.strip()]

    @property
    def meta_description(self) -> str:
        return self.description or " ".join(self.tagline_lines) or self.subject


class GoogleNews(BaseModel):
    """A Google News search feed, for outlets without their own feed."""

    site: str = ""                 # e.g. reuters.com/technology  (site: search)
    keywords: str = ""             # extra search words, e.g. 'intitle:"Manchester United"'
    lang: str = ""                 # default: the site language
    country: str = ""              # default: US for English, else the language code upper-cased
    days: int | None = None        # look-back; default: the site's pace window (2 days for fast)

    def url(self, site_lang: str, default_days: int = 2) -> str:
        lang = self.lang or site_lang
        primary = lang.split("-")[0].lower()
        country = (self.country or (lang.split("-")[1] if "-" in lang else ("US" if primary == "en" else primary))).upper()
        # Google News returns far fewer results for a bare "en" than for "en-US" (seen Dec 2026),
        # so English always gets a country; other languages use the plain code, as Google does.
        hl = lang if "-" in lang else (f"en-{country}" if primary == "en" else primary)
        terms = []
        if self.site:
            terms.append(f"site:{self.site}")
        if self.keywords:
            terms.append(self.keywords)
        terms.append(f"when:{self.days or default_days}d")
        q = quote_plus(" ".join(terms))
        return f"https://news.google.com/rss/search?q={q}&hl={hl}&gl={country}&ceid={country}:{primary}"


class SourceEntry(BaseModel):
    """One line of sources.yml. Give `feed`, or `google_news`."""

    name: str
    feed: str = ""
    google_news: GoogleNews | None = None
    id: str = ""                   # default: slug of the name
    weight: float = 1.0            # 0.5 minor blog .. 3.0 major outlet
    topics: list[str] = Field(default_factory=list)
    kind: Literal["news", "blog"] = "news"
    enabled: bool = True
    site: str = ""                 # the website this feed belongs to (informational)
    require: str = ""              # regex: keep only articles matching it (for general feeds)
    exclude: str = ""              # regex: drop articles matching it

    @field_validator("require", "exclude")
    @classmethod
    def _regex(cls, v: str) -> str:
        if v:
            try:
                re.compile(v)
            except re.error as e:
                raise ValueError(f"not a valid pattern: {e}") from e
        return v

    @field_validator("weight")
    @classmethod
    def _weight(cls, v: float) -> float:
        if not 0.1 <= v <= 5:
            raise ValueError("weight must be between 0.1 and 5 (usual: 0.5 .. 3)")
        return v

    @model_validator(mode="after")
    def _has_feed(self) -> "SourceEntry":
        if not self.feed and not self.google_news:
            raise ValueError(f"source {self.name!r} needs a `feed:` URL or a `google_news:` block")
        if not self.id:
            self.id = slugify(self.name)
        return self

    def to_source(self, site: "SiteConfig | str") -> Source:
        """The engine's Source. `site` is the SiteConfig (or just a language code: 2-day look-back)."""
        if isinstance(site, str):
            lang, days = site, 2
        else:
            lang, days = site.language, max(1, round(site.pace_settings.window_h / 24))
        feed = self.feed or self.google_news.url(lang, days)  # type: ignore[union-attr]
        return Source(id=self.id, name=self.name, feed=feed, weight=self.weight,
                      topics=list(self.topics), enabled=self.enabled, kind=self.kind,
                      require=self.require, exclude=self.exclude)


class Link(BaseModel):
    """One entry of config/links.yml."""

    name: str
    url: str
    note: str = ""        # a few words shown under the name

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("must not be empty")
        return v.strip()

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        if not re.fullmatch(r"https?://[^\s<>\"']+", v):
            raise ValueError(f"url must start with https:// (got {v!r})")
        return v


class LinkGroup(BaseModel):
    """A titled group of links in config/links.yml."""

    title: str = ""
    links: list[Link] = Field(min_length=1)


class TopicRule(BaseModel):
    slug: str
    label: str = ""
    words: list[str] = Field(default_factory=list)       # case-insensitive regexes/words
    case_words: list[str] = Field(default_factory=list)  # case-sensitive (acronyms: AI, EU)

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str) -> str:
        s = slugify(v)
        if not s:
            raise ValueError("topic slug must contain letters or digits")
        return s

    @model_validator(mode="after")
    def _fill(self) -> "TopicRule":
        if not self.label:
            words = self.slug.replace("-", " ")
            self.label = words[:1].upper() + words[1:]
        for w in [*self.words, *self.case_words]:
            try:
                re.compile(w)
            except re.error as e:
                raise ValueError(f"topic {self.slug!r}: bad pattern {w!r}: {e}") from e
        return self


@dataclass(frozen=True, eq=False)  # eq=False: hash by identity (used as a cache key)
class Config:
    root: Path
    config_dir: Path
    site: SiteConfig
    sources: list[SourceEntry]
    topics: list[TopicRule]
    links: list[LinkGroup] = ()

    @property
    def all_links(self) -> list[Link]:
        return [link for g in self.links for link in g.links]

    def enabled_sources(self, kind: str | None = None) -> list[Source]:
        return [e.to_source(self.site) for e in self.sources
                if e.enabled and (kind is None or e.kind == kind)]


# --------------------------------------------------------------------------- helpers


def slugify(text: str) -> str:
    s = re.sub(r"[^\w]+", "-", text.lower(), flags=re.UNICODE).strip("-_")
    return re.sub(r"-{2,}", "-", s)


def root_dir() -> Path:
    return Path(os.environ.get("TOMOPRESS_ROOT") or Path(__file__).resolve().parent.parent)


def config_dir() -> Path:
    env = os.environ.get("TOMOPRESS_CONFIG")
    if env:
        p = Path(env)
        return p if p.is_absolute() else root_dir() / p
    return root_dir() / "config"


def _read_yaml(path: Path, default):
    if not path.exists():
        return default
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ConfigError(f"{path.name}: not valid YAML: {e}") from e
    return default if data is None else data


def _explain(path: Path, err: ValidationError, items: list | None = None) -> ConfigError:
    lines = []
    for e in err.errors():
        loc = list(e["loc"])
        where = ""
        if items is not None and loc and isinstance(loc[0], int):
            i = loc.pop(0)
            name = items[i].get("name") if isinstance(items[i], dict) else None
            where = f"entry {i + 1}" + (f" ({name})" if name else "")
        field = ".".join(str(x) for x in loc)
        lines.append(f"  - {where + ': ' if where else ''}{field + ': ' if field else ''}{e['msg']}")
    return ConfigError(f"{path.name} has problems:\n" + "\n".join(lines))


def load_site(path: Path) -> SiteConfig:
    raw = _read_yaml(path, None)
    if raw is None:
        raise ConfigError(f"{path} is missing. Run the 'Set up my site' workflow or `uv run tomopress init`.")
    if not isinstance(raw, dict):
        raise ConfigError(f"{path.name} must be a mapping of settings (name: ..., subject: ...)")
    try:
        return SiteConfig(**raw)
    except ValidationError as e:
        raise _explain(path, e) from None


def _load_list(path: Path, model, key: str) -> list:
    raw = _read_yaml(path, [])
    if isinstance(raw, dict):
        raw = raw.get(key, [])
    if not isinstance(raw, list):
        raise ConfigError(f"{path.name} must be a list (each entry starting with '- ')")
    from pydantic import TypeAdapter

    try:
        return TypeAdapter(list[model]).validate_python(raw)
    except ValidationError as e:
        raise _explain(path, e, raw) from None


def load_sources(path: Path) -> list[SourceEntry]:
    entries = _load_list(path, SourceEntry, "sources")
    seen: dict[str, str] = {}
    for e in entries:
        if e.id in seen:
            raise ConfigError(f"{path.name}: two sources share the id {e.id!r} ({seen[e.id]} and {e.name}); give one an `id:`")
        seen[e.id] = e.name
    return entries


def load_links(path: Path) -> list[LinkGroup]:
    """config/links.yml (optional): groups with a title and links, or a plain list of links."""
    raw = _read_yaml(path, [])
    if isinstance(raw, dict):
        raw = raw.get("links", raw.get("groups", []))
    if not isinstance(raw, list):
        raise ConfigError(f"{path.name} must be a list (each entry starting with '- ')")
    if raw and all(isinstance(x, dict) and "url" in x for x in raw):
        raw = [{"title": "", "links": raw}]   # a plain list of links: one group without a title
    from pydantic import TypeAdapter

    try:
        return TypeAdapter(list[LinkGroup]).validate_python(raw)
    except ValidationError as e:
        raise _explain(path, e, raw) from None


def load_topics(path: Path) -> list[TopicRule]:
    rules = _load_list(path, TopicRule, "topics")
    slugs = [r.slug for r in rules]
    dupes = sorted({s for s in slugs if slugs.count(s) > 1})
    if dupes:
        raise ConfigError(f"{path.name}: duplicate topic slug(s) {dupes}")
    return rules


@lru_cache(maxsize=1)
def _load_cached(root: str, cdir: str) -> Config:
    c = Path(cdir)
    return Config(root=Path(root), config_dir=c, site=load_site(c / "site.yml"),
                  sources=load_sources(c / "sources.yml"), topics=load_topics(c / "topics.yml"),
                  links=load_links(c / "links.yml"))


def load() -> Config:
    return _load_cached(str(root_dir()), str(config_dir()))


def reset() -> None:
    _load_cached.cache_clear()


def base_url(site: SiteConfig | None = None) -> str:
    """Public URL of the site, always ending in '/'.

    Order: env TOMOPRESS_BASE_URL, site.yml base_url, GitHub Pages URL from GITHUB_REPOSITORY,
    else a localhost placeholder.
    """
    site = site or load().site
    url = os.environ.get("TOMOPRESS_BASE_URL") or site.base_url
    if not url:
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        if "/" in repo:
            owner, name = repo.split("/", 1)
            owner = owner.lower()
            url = f"https://{owner}.github.io/" if name.lower() == f"{owner}.github.io" else f"https://{owner}.github.io/{name}/"
        else:
            url = "http://localhost:8000/"
    return url if url.endswith("/") else url + "/"


def user_agent() -> str:
    from . import __version__

    repo = os.environ.get("GITHUB_REPOSITORY")
    where = f"https://github.com/{repo}" if repo else "https://github.com/Farrooss/tomopress-template"
    return f"tomopress/{__version__} (+{where})"
