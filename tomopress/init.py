"""`tomopress init`: create config/ for a new site.

Three ways to use it:

  tomopress init                       ask the questions one by one (in a terminal)
  tomopress init --name ... --subject ... --sources "url1, url2"
                                       no questions (the "Set up my site" workflow uses this)
  tomopress init --example tech        copy a ready-made example into config/

It writes config/site.yml (with comments), config/sources.yml (only feeds that were found and
checked) and config/topics.yml (only when topics were generated with a Claude key).
An existing config/site.yml is never replaced unless you pass --force. With --force the old
sources stay and new ones are added (duplicates are skipped).

--report PATH writes a plain-language Markdown report: what was set up, which sources worked,
the first headlines and what to do next.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import config, themes

TEMPLATE_REPO = "Farrooss/tomopress-template"
PACES = ("fast", "normal", "slow")
PACE_HELP = {
    "fast": "busy subjects with many outlets (stories move within hours)",
    "normal": "most subjects (a few stories a day)",
    "slow": "quiet subjects (a few stories a week)",
}
MAX_HEADLINES = 15


EXIT_EXISTS = 4   # config/site.yml exists and --force was not given (the setup workflow checks this code)


def _mod(name: str):
    """Import a sibling module late (tests swap them out through sys.modules)."""
    return importlib.import_module(f"tomopress.{name}")


def _has_key() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())


# --------------------------------------------------------------------------- answers


@dataclass
class Answers:
    name: str = ""
    subject: str = ""
    language: str = "en"
    sources: list[str] = field(default_factory=list)
    pace: str = "normal"
    tagline: str = ""
    theme: str = "pulse"
    accent: str = ""
    update_hours: float | None = None
    rewrite: bool = True
    contact: str = ""
    suggest: int = 0
    topics: bool = True
    collect: bool = False


def split_sources(text: str | list[str] | None) -> list[str]:
    """'a.com, b.com\\nc.com' -> ['a.com', 'b.com', 'c.com'] (order kept, duplicates dropped)."""
    if not text:
        return []
    if isinstance(text, list):
        text = "\n".join(text)
    out: list[str] = []
    for part in re.split(r"[,\n\s]+", text):
        part = part.strip().strip("<>\"'")
        if part and part not in out:
            out.append(part)
    return out


def _hex(c: str) -> tuple[int, int, int]:
    return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)


def _mix(c: str, other: tuple[int, int, int], t: float) -> str:
    r, g, b = _hex(c)
    return "#{:02x}{:02x}{:02x}".format(*(round(x + (o - x) * t) for x, o in zip((r, g, b), other)))


def accent_block(color: str) -> dict[str, str] | None:
    """One colour -> the four accent shades site.yml uses. None if no colour was given."""
    color = color.strip()
    if not color:
        return None
    if not color.startswith("#"):
        color = "#" + color
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError(f"accent colour must look like #ff6a3d, got {color!r}")
    color = color.lower()
    white, black = (255, 255, 255), (0, 0, 0)
    warm = _mix(color, white, 0.35)
    return {"hot": color, "warm": warm, "hot_light": _mix(color, black, 0.2), "warm_light": _mix(warm, black, 0.35)}


# --------------------------------------------------------------------------- site.yml


def _q(value: str) -> str:
    """A YAML double-quoted scalar (JSON strings are valid YAML)."""
    return json.dumps(value, ensure_ascii=False)


def _lang_note(language: str) -> str:
    pack = config.locale_pack(language)
    if language.split("-")[0].lower() == "en":
        return "Page text: English."
    if pack:
        return f"Page text: built-in {pack.get('name', language)} translation; change any word below."
    return f"Page text: no built-in translation for {language!r} yet, so it is English until you add labels below."


def render_site_yml(a: Answers) -> str:
    lines = [
        "# Your site's settings. Edit them in GitHub's web editor (the pencil icon).",
        "# Every option is explained in docs/CONFIG.md. Changes show up after the next update.",
        "",
        "# The name at the top of every page.",
        f"name: {_q(a.name)}",
        "",
        "# One or two short lines under the name.",
    ]
    if a.tagline.strip():
        lines.append("tagline: |")
        lines += [f"  {line.strip()}" for line in a.tagline.strip().splitlines() if line.strip()]
    else:
        lines.append('tagline: ""')
    lines += [
        "",
        "# What the site covers, in one sentence. Used when headlines are rewritten and topics made.",
        f"subject: {_q(a.subject)}",
        "",
        "# Language of the site and its sources, e.g. en, de, fr, pt-BR, ja. Built-in page text for:",
        "# " + ", ".join(f"{c} ({n})" for c, n in config.builtin_languages().items()) + ".",
        f"language: {_q(a.language)}",
        "",
        "# How fast news moves in your subject: fast, normal or slow.",
        "#   fast   = " + PACE_HELP["fast"],
        "#   normal = " + PACE_HELP["normal"],
        "#   slow   = " + PACE_HELP["slow"],
        f"pace: {a.pace}",
        "",
        "# How often the site updates, in hours. Leave it out to follow the pace (fast 2, normal 3, slow 6).",
    ]
    if a.update_hours:
        lines.append(f"update_every_hours: {a.update_hours:g}")
    else:
        lines.append("# update_every_hours: 3")
    lines += [
        "",
        "# Rewrite vague or clickbait headlines with Claude. Needs the ANTHROPIC_API_KEY secret;",
        "# without it the original headlines are shown.",
        f"rewrite: {'true' if a.rewrite else 'false'}",
        "",
        "# Email or web page shown in the footer, so publishers can reach you (for example to ask",
        "# you to remove their headlines).",
        f"contact: {_q(a.contact)}" if a.contact else "# contact: you@example.com",
        "",
        "# Show the small \"Runs on tomopress\" link in the footer. Set to false to hide it.",
        "credit: true",
        "",
        "# Your own web address, if you use a custom domain. Leave it out for the GitHub Pages address.",
        "# base_url: https://news.example.com/",
        "",
        "# A small \"Support\" box and footer link for your Patreon page (off until you turn it on).",
        "# patreon:",
        "#   enabled: true",
        "#   url: https://www.patreon.com/yourname",
        "",
        "# Links for the Links box and /links/ page go in config/links.yml (docs/CONFIG.md).",
    ]
    theme_help = [f"#   {t.name:9} {t.description}" for t in themes.THEMES.values()]
    lines += ["", "# The look of the site (colours, fonts, shapes). Every look has a dark and a light mode;",
              "# visitors can switch. Preview any of them on the live site by adding ?theme=<name> to the",
              "# address. docs/THEMES.md shows them all and how to change colours (palette:) and fonts (fonts:).",
              *theme_help, f"theme: {a.theme}"]
    acc = accent_block(a.accent) if a.accent else None
    lines += ["", "# Accent colours, to replace the theme's: hot for the biggest stories, warm for rising ones",
              "# (the _light pair is used in light mode)."]
    if acc:
        lines.append("accent:")
        lines += [f"  {k}: {_q(v)}" for k, v in acc.items()]
    else:
        ta = themes.THEMES[a.theme].accent
        lines += ["# accent:"] + [f'#   {k}: "{v}"' for k, v in ta.items()]
    lines += [
        "",
        f"# {_lang_note(a.language)}",
        "# Words on the page can be changed or translated here; see docs/CONFIG.md for the list.",
        "# labels:",
        "#   top: Top",
        "#   latest: Latest",
        "",
    ]
    return "\n".join(lines)


SOURCES_HEADER = """\
# Where the news comes from. One entry per feed; see docs/CONFIG.md for every field.
#   name    shown on the page
#   feed    the RSS or Atom address
#   weight  0.5 (small blog) .. 3 (major outlet); bigger outlets count more in the ranking
#   kind    news (default) or blog
#   enabled set to false to pause a source without deleting it
# To add one: open an issue with the "Add a source" form, or add an entry here by hand.
"""


# --------------------------------------------------------------------------- results


@dataclass
class SourceResult:
    input: str
    ok: bool
    name: str = ""
    feed: str = ""
    method: str = ""
    error: str = ""
    warning: str = ""
    suggested: bool = False


@dataclass
class Result:
    answers: Answers
    config_dir: Path
    sources: list[SourceResult] = field(default_factory=list)
    kept_sources: int = 0                      # sources already in sources.yml before this run
    topics: list = field(default_factory=list)  # TopicRule
    topic_note: str = ""
    dropped_topics: list[str] = field(default_factory=list)
    headlines: list[tuple[str, str]] = field(default_factory=list)  # (title, source name)
    notes: list[str] = field(default_factory=list)


def _get(obj, key: str, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _from_resolved(r, suggested: bool = False) -> SourceResult:
    gn = _get(r, "google_news")
    method = _get(r, "method", "") or ("google news" if gn else "")
    return SourceResult(
        input=_get(r, "input", "") or _get(r, "site", "") or _get(r, "feed", "") or _get(r, "url", ""),
        ok=bool(_get(r, "ok", True)),
        name=_get(r, "name", "") or "",
        feed=_get(r, "feed", "") or "",
        method=method or "",
        error=_get(r, "error", "") or "",
        warning=_get(r, "warning", "") or "",
        suggested=suggested,
    )


# --------------------------------------------------------------------------- steps


def resolve_sources(urls: list[str], language: str, res: Result) -> list:
    """Resolve each URL to a feed. Returns the resolved objects that worked."""
    if not urls:
        return []
    resolve = _mod("resolve")
    good = []
    for url in urls:
        print(f"  checking {url} …", file=sys.stderr)
        try:
            r = resolve.resolve(url, lang=language)
        except Exception as e:  # a broken site must not stop the setup
            res.sources.append(SourceResult(input=url, ok=False, error=f"could not be checked ({e})"))
            continue
        sr = _from_resolved(r)
        sr.input = url
        res.sources.append(sr)
        if sr.ok:
            good.append(r)
    return good


def suggest(a: Answers, res: Result) -> list:
    if a.suggest <= 0:
        return []
    if not _has_key():
        res.notes.append("Source suggestions were skipped: they need the ANTHROPIC_API_KEY secret.")
        return []
    try:
        found = _mod("suggest").suggest_sources(a.subject, a.language, n=a.suggest)
    except Exception as e:
        res.notes.append(f"Claude could not suggest sources this time ({e}).")
        return []
    have = {s.feed.rstrip("/").lower() for s in res.sources if s.feed}
    picked = []
    for d in found:
        r = _get(d, "resolved") or d
        feed = (_get(r, "feed") or str(_get(r, "google_news") or "")).rstrip("/").lower()
        if not _get(r, "ok", True) or not feed or feed in have:
            continue
        have.add(feed)
        sr = _from_resolved(r, suggested=True)
        sr.name = _get(d, "name") or sr.name
        res.sources.append(sr)
        picked.append(d)
    return picked


def add(entries: list, path: Path, res: Result) -> None:
    if not entries:
        return
    added = _mod("sources_cli").add_sources(entries, path) or []
    if not added:
        res.notes.append("Every source found was already in sources.yml.")


def _use_config(cdir: Path) -> None:
    os.environ["TOMOPRESS_CONFIG"] = str(cdir)
    config.reset()


def collect_headlines(res: Result) -> list:
    """Read the new feeds once (fills data/articles.json). Returns the articles."""
    _use_config(res.config_dir)
    try:
        _mod("collect").main()
        articles = _mod("store").load_articles()
    except Exception as e:
        res.notes.append(f"The first read of the feeds failed ({e}); the next update will try again.")
        return []
    names = {s.id: s.name for s in config.load().sources}
    newest = sorted(articles, key=lambda x: x.published, reverse=True)
    res.headlines = [(x.title, names.get(x.source_id, x.source_id)) for x in newest[:MAX_HEADLINES]]
    return articles


def make_topics(a: Answers, articles: list, fallback_titles: list[str], res: Result) -> None:
    if not a.topics:
        res.topic_note = "skipped"
        return
    if not _has_key():
        res.topic_note = "nokey"
        return
    titles = [x.title for x in articles] or fallback_titles
    if not titles:
        res.topic_note = "noheadlines"
        return
    tg = _mod("topicgen")
    try:
        rules = tg.generate_topics(a.subject, a.language, titles[:200])
        if articles:
            lang = a.language.split("-")[0].lower()
            # A topic built around the subject's own name loses that catch-all word
            # instead of being dropped as a whole.
            rules, generic = tg.drop_generic_words(rules, articles, lang)
            rules, reasons = tg.prune(rules, tg.evaluate(rules, articles, lang))
            res.dropped_topics = [str(r) for r in [*(generic or []), *(reasons or [])]]
    except Exception as e:  # topicgen.GenTopicError carries an owner-readable message
        res.topic_note = f"failed: {e}"
        return
    if not rules:
        res.topic_note = "none-kept"
        return
    tg.write_topics(res.config_dir / "topics.yml", rules,
                    header=f"# Topics for {a.name}, made with Claude from the first headlines.\n"
                           "# Edit freely: see docs/CONFIG.md. Delete this file to have no topic pages.\n")
    res.topics = list(rules)


# --------------------------------------------------------------------------- report


def _pages_url() -> str:
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" not in repo:
        return ""
    return config.base_url(config.SiteConfig(name="x", subject="x"))


def render_report(res: Result) -> str:
    a = res.answers
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    gh = f"https://github.com/{repo}" if repo else ""
    ok = [s for s in res.sources if s.ok]
    bad = [s for s in res.sources if not s.ok]
    out = [f"## Your site is set up: {a.name}", ""]
    url = _pages_url()
    if url:
        out += [f"It will appear at **{url}** after the first update (a few minutes).", ""]

    out += ["### Settings", "",
            f"- **Name:** {a.name}",
            f"- **Subject:** {a.subject}",
            f"- **Language:** {a.language} ({_lang_note(a.language).removeprefix('Page text: ')})",
            f"- **Theme:** {a.theme}",
            f"- **Pace:** {a.pace}, for {PACE_HELP[a.pace]}",
            f"- **Updates:** every {a.update_hours or config.PACES[a.pace].update_every_h:g} hours"]
    if a.tagline:
        out.append(f"- **Tagline:** {' / '.join(l.strip() for l in a.tagline.splitlines() if l.strip())}")
    if a.accent:
        out.append(f"- **Accent colour:** `{accent_block(a.accent)['hot']}`")
    rw = "on" if a.rewrite else "off"
    if a.rewrite and not _has_key():
        rw = "off until you add the ANTHROPIC_API_KEY secret (then it switches on by itself)"
    out += [f"- **Headline rewriting:** {rw}", ""]

    out += ["### Sources", ""]
    if not res.sources and not res.kept_sources:
        out += ["No sources were given. Add some with the **Add a source** issue form, "
                "or edit `config/sources.yml`.", ""]
    if ok:
        out.append(f"{len(ok)} working:")
        out.append("")
        for s in ok:
            how = f" (found via {s.method})" if s.method else ""
            tag = " _suggested by Claude_" if s.suggested else ""
            where = s.feed or "a Google News search for this site"
            out.append(f"- ✅ **{s.name or s.input}**{tag}: {where}{how}")
            if s.warning:
                out.append(f"  - ⚠️ {s.warning}")
        if any(s.warning for s in ok):
            out += ["", "If a source brings stories that aren't about your subject, open "
                        "`config/sources.yml` and add a `require:` line under it with words every "
                        "story must contain, for example `require: 'united|old trafford'`."]
        out.append("")
    if bad:
        out.append(f"{len(bad)} not added:")
        out.append("")
        for s in bad:
            # The resolver lists every address it tried; the first part is the readable reason.
            reason = (s.error or "no feed found").split(" (last tries")[0]
            out.append(f"- ❌ **{s.input}**: {reason}")
        from urllib.parse import urlsplit

        host = (urlsplit(bad[0].input if "://" in bad[0].input else "https://" + bad[0].input).hostname or "example.com").removeprefix("www.")
        out += ["", "These sites have no feed the setup could use. You can still read them through a "
                    "Google News search: open `config/sources.yml`, click the pencil icon and add, for example:",
                "", "```yaml", f"- name: {host}", "  google_news:", f"    site: {host}",
                "    keywords: 'intitle:\"your subject\"'", "```", "",
                "Or try the address of the site's news or blog page with the Add a source form.", ""]
    if res.kept_sources:
        out += [f"{res.kept_sources} source(s) already in `config/sources.yml` were kept.", ""]

    out += ["### Topics", ""]
    if res.topics:
        out.append("Each topic gets its own page:")
        out.append("")
        out += [f"- **{t.label}** (`{t.slug}`)" for t in res.topics]
        out.append("")
        if res.dropped_topics:
            out += ["Left out because they matched too few or too many headlines:", ""]
            out += [f"- {d}" for d in res.dropped_topics]
            out.append("")
    else:
        reason = {
            "nokey": "none (add a Claude key to generate them, or write config/topics.yml)",
            "skipped": "none (you chose no topics; you can write config/topics.yml any time)",
            "noheadlines": "none yet: there were no headlines to learn from. Add sources, then run "
                           "**Set up my site** again with `force`, or write config/topics.yml.",
            "none-kept": "none: the suggested topics didn't fit the real headlines. "
                         "You can write config/topics.yml by hand.",
        }.get(res.topic_note, "")
        if res.topic_note.startswith("failed"):
            reason = f"none: making topics failed ({res.topic_note[8:]}). You can write config/topics.yml by hand."
        out += [reason or "none (add a Claude key to generate them, or write config/topics.yml)", "",
                "Without topics the site shows Top and Latest, which works well."]
        out.append("")

    if res.headlines:
        out += ["### First headlines", ""]
        out += [f"- {t} — _{src}_" for t, src in res.headlines]
        out.append("")

    if res.notes:
        out += ["### Notes", ""]
        out += [f"- {n}" for n in res.notes]
        out.append("")

    def link(path: str, text: str) -> str:
        return f"[{text}]({gh}/{path})" if gh else text

    out += ["### Next steps", "",
            f"1. **Do this first:** turn on GitHub Pages: {link('settings/pages', 'Settings → Pages')} → "
            "Build and deployment → Source: **GitHub Actions**. Nothing shows until you do. "
            "(If that option is missing, the repository must be Public.)",
            f"2. Optional: add a Claude key for better headlines and topics: "
            f"{link('settings/secrets/actions', 'Settings → Secrets and variables → Actions')} → "
            "New repository secret, name `ANTHROPIC_API_KEY`. With Claude Haiku it costs about $1 a month.",
            f"3. To change anything, open the {link('tree/main/config', 'config folder')}, click a file, "
            "then the pencil icon. Save with **Commit changes**.",
            f"4. To add a source later, use the {link('issues/new?template=add-source.yml', 'Add a source')} "
            "issue form.",
            "", "The site updates by itself from now on. Nothing else is needed."]
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------- modes


def _ask(prompt: str, default: str = "") -> str:
    hint = f" [{default}]" if default else ""
    val = input(f"{prompt}{hint}: ").strip()
    return val or default


def _ask_yes(prompt: str, default: bool) -> bool:
    val = _ask(prompt + (" (Y/n)" if default else " (y/N)")).lower()
    return default if not val else val.startswith("y")


def interactive() -> Answers:
    print("Let's set up your news site. Press Enter to keep the suggestion in [brackets].\n")
    a = Answers()
    while not a.name:
        a.name = _ask("Site name (shown at the top of the page)")
    while not a.subject:
        a.subject = _ask("What does it cover? One sentence")
    a.language = _ask("Language code (en, de, fr, pt-BR, ...)", "en")
    print("Sources: website or feed addresses, separated by commas. An empty line ends the list.")
    lines = []
    while True:
        line = input("  > ").strip()
        if not line:
            break
        lines.append(line)
    a.sources = split_sources(lines)
    for p in PACES:
        print(f"  {p:6} {PACE_HELP[p]}")
    pace = ""
    while pace not in PACES:
        pace = _ask("Pace", "normal").lower()
    a.pace = pace
    a.tagline = _ask("Tagline (optional)")
    for t in themes.THEMES.values():
        print(f"  {t.name:9} {t.description}")
    theme = ""
    while theme not in themes.THEMES:
        theme = _ask("Theme", themes.DEFAULT_THEME).lower()
    a.theme = theme
    while True:
        a.accent = _ask("Accent colour like #ff6a3d (optional)")
        try:
            accent_block(a.accent)
            break
        except ValueError as e:
            print(f"  {e}")
    a.contact = _ask("Contact email or page for the footer (optional)")
    a.rewrite = _ask_yes("Rewrite vague headlines with Claude when a key is set?", True)
    if _has_key():
        n = _ask("How many extra sources should Claude suggest? (0 = none)", "0")
        a.suggest = int(n) if n.isdigit() else 0
        a.topics = _ask_yes("Make topic pages with Claude?", True)
    a.collect = bool(a.sources) and _ask_yes("Read the feeds once now to show the first headlines?", True)
    return a


def copy_example(name: str, cdir: Path, force: bool) -> int:
    src = config.root_dir() / "examples" / name
    if not (src / "site.yml").exists():
        have = sorted(p.name for p in (config.root_dir() / "examples").iterdir() if p.is_dir())
        print(f"No example called {name!r}. Available: {', '.join(have)}", file=sys.stderr)
        return 2
    if (cdir / "site.yml").exists() and not force:
        print(f"{cdir / 'site.yml'} already exists. Use --force to replace it.", file=sys.stderr)
        return 1
    cdir.mkdir(parents=True, exist_ok=True)
    for f in sorted(src.glob("*.yml")):
        shutil.copyfile(f, cdir / f.name)
    print(f"Copied examples/{name} into {cdir}. Edit config/site.yml to make it yours.")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tomopress init", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name")
    p.add_argument("--subject")
    p.add_argument("--language", default=None)
    p.add_argument("--sources", default=None, help='website or feed URLs: "url1, url2" (commas or new lines)')
    p.add_argument("--pace", choices=PACES, default=None)
    p.add_argument("--tagline", default=None)
    p.add_argument("--theme", choices=list(themes.THEMES), default=None, help="the site's look (default: pulse)")
    p.add_argument("--accent", default=None, help="one colour like '#ff6a3d'")
    p.add_argument("--update-hours", type=float, default=None, help="hours between updates (default: from pace)")
    p.add_argument("--contact", default=None, help="email or URL for the footer")
    p.add_argument("--rewrite", action=argparse.BooleanOptionalAction, default=None)
    p.add_argument("--suggest", type=int, default=None, metavar="N", help="ask Claude for N more sources (needs a key)")
    p.add_argument("--topics", action=argparse.BooleanOptionalAction, default=None,
                   help="make topics with Claude (needs a key; reads the feeds first). Default: on")
    p.add_argument("--collect", action=argparse.BooleanOptionalAction, default=None,
                   help="read the feeds once to show the first headlines (always on when making topics)")
    p.add_argument("--report", type=Path, help="write a Markdown report here")
    p.add_argument("--force", action="store_true", help="replace an existing config/site.yml")
    p.add_argument("--example", help="copy examples/NAME into config/ instead")
    p.add_argument("--config", type=Path, help="config folder (default: config/)")
    p.add_argument("--interactive", action="store_true", help="ask questions even without a terminal")
    return p


ANSWER_FLAGS = ("name", "subject", "language", "sources", "pace", "tagline", "theme", "accent", "update_hours",
                "contact", "rewrite", "suggest", "topics", "collect")


def from_flags(ns) -> Answers:
    a = Answers()
    a.name = (ns.name or "").strip()
    a.subject = (ns.subject or "").strip()
    a.language = (ns.language or "en").strip() or "en"
    a.sources = split_sources(ns.sources)
    a.pace = ns.pace or "normal"
    a.tagline = (ns.tagline or "").replace("\\n", "\n").strip()
    a.theme = ns.theme or themes.DEFAULT_THEME
    a.accent = (ns.accent or "").strip()
    a.update_hours = ns.update_hours if ns.update_hours and ns.update_hours > 0 else None
    a.contact = (ns.contact or "").strip()
    a.rewrite = True if ns.rewrite is None else ns.rewrite
    a.suggest = max(0, ns.suggest or 0)
    a.topics = True if ns.topics is None else ns.topics
    a.collect = bool(ns.collect)
    return a


def setup(a: Answers, cdir: Path, force: bool = False) -> Result:
    """Write config/ from answers. Raises ValueError for answers that can't be used."""
    if not a.name or not a.subject:
        raise ValueError("a site name and a subject are both needed")
    if a.pace not in PACES:
        raise ValueError(f"pace must be one of {', '.join(PACES)}")
    if a.theme not in themes.THEMES:
        raise ValueError(f"theme must be one of {', '.join(themes.THEMES)}")
    if (cdir / "site.yml").exists() and not force:
        raise FileExistsError(f"{cdir / 'site.yml'} already exists. Use --force to replace it.")
    text = render_site_yml(a)  # raises ValueError for a bad accent colour
    import yaml

    config.SiteConfig(**yaml.safe_load(text))  # same checks the engine runs

    res = Result(answers=a, config_dir=cdir)
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "site.yml").write_text(text, encoding="utf-8")

    sources_path = cdir / "sources.yml"
    if sources_path.exists():
        try:
            res.kept_sources = len(config.load_sources(sources_path))
        except config.ConfigError:
            res.kept_sources = 0
    else:
        sources_path.write_text(SOURCES_HEADER, encoding="utf-8")

    good = resolve_sources(a.sources, a.language, res)
    good += suggest(a, res)
    add(good, sources_path, res)

    want_topics = a.topics and _has_key()
    articles = []
    if (a.collect or want_topics) and (good or res.kept_sources):
        articles = collect_headlines(res)
    fallback = [t for r in good for t in (_get(r, "titles") or [])]
    if not res.headlines and fallback:
        res.headlines = [(t, _get(r, "name", "")) for r in good for t in (_get(r, "titles") or [])][:MAX_HEADLINES]
    make_topics(a, articles, fallback, res)
    return res


def main(args: list[str]) -> int:
    ns = parser().parse_args(args[1:])
    cdir = ns.config or config.config_dir()
    if not cdir.is_absolute():
        cdir = config.root_dir() / cdir
    if ns.example:
        return copy_example(ns.example, cdir, ns.force)

    given = any(getattr(ns, k) is not None for k in ANSWER_FLAGS)
    if given:
        a = from_flags(ns)
    elif ns.interactive or sys.stdin.isatty():
        if (cdir / "site.yml").exists() and not ns.force:
            print(f"{cdir / 'site.yml'} already exists. Use --force to replace it.", file=sys.stderr)
            return EXIT_EXISTS
        a = interactive()
    else:
        print("Give at least --name and --subject (see --help), or run this in a terminal.", file=sys.stderr)
        return 2

    try:
        res = setup(a, cdir, ns.force)
    except FileExistsError as e:
        print(str(e), file=sys.stderr)
        return EXIT_EXISTS
    except (ValueError, config.ConfigError) as e:
        msg = f"Setup stopped: {e}"
        print(msg, file=sys.stderr)
        if ns.report:
            ns.report.write_text(f"## Setup didn't finish\n\n{msg}\n\nFix the input and run **Set up my site** again.\n")
        return 2
    except Exception as e:  # an engine bug: say so plainly instead of pretending all is fine
        import traceback

        traceback.print_exc()
        if ns.report:
            ns.report.write_text(f"## Setup failed\n\nAn unexpected error stopped the setup: `{type(e).__name__}: {e}`.\n\n"
                                 "Open the workflow run log for details, and please report it.\n")
        return 5

    report = render_report(res)
    if ns.report:
        ns.report.parent.mkdir(parents=True, exist_ok=True)
        ns.report.write_text(report, encoding="utf-8")
    print(report)
    return 0
