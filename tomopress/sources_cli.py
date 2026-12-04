"""Site owner commands for config/sources.yml: resolve, add-source, check-sources, suggest-sources.

    tomopress resolve URL [URL...]
    tomopress add-source [URL] [--name N] [--weight W] [--blog] [--no-google-news]
                         [--keywords Q] [--days N] [--require RE] [--exclude RE] [--whole-site]
    tomopress remove-source ID_OR_NAME
    tomopress check-sources [--json] [-q]
    tomopress suggest-sources [--n 25] [--add]

sources.yml is the owner's file and often carries their comments, so new entries are
APPENDED as text; existing content is never rewritten. Each entry is produced by
yaml.safe_dump (safe quoting) and the whole file is re-validated before it is written.
Only verified feeds are ever written (an unresolved URL is refused).
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import yaml

from . import config
from .resolve import Resolved, _host, check_feed, make_client, resolve

SILENT_DAYS = 14           # news, fast/normal pace
SILENT_DAYS_SLOW = 30      # news, slow pace
SILENT_DAYS_BLOG = 60
HEADER = """\
# Sources for this site: one entry per feed (see docs/CONFIG.md for every field).
#   name    display name     feed    RSS/Atom URL (or a google_news: block)
#   weight  0.5 (minor blog) .. 3.0 (major outlet)    kind  news | blog
#   require / exclude  optional regexes to keep / drop articles of a general feed
# Remove one with `uv run tomopress remove-source <id>`.
# Add more with `uv run tomopress add-source <website or feed URL>`.
"""


# --------------------------------------------------------------------------- formatting


def _age(dt: datetime | None, now: datetime | None = None) -> str:
    if dt is None:
        return "undated"
    secs = ((now or datetime.now(timezone.utc)) - dt).total_seconds()
    if secs < 3600:
        return f"{max(int(secs // 60), 0)}m ago"
    if secs < 86400 * 2:
        return f"{int(secs // 3600)}h ago"
    return f"{int(secs // 86400)}d ago"


def describe(r: Resolved) -> str:
    """Multi-line, human-readable result for one input."""
    if not r.ok:
        return f"FAIL  {r.input}\n      {r.error}"
    lines = [f"OK    {r.input}  ({r.method})",
             f"      feed   {r.feed}",
             f"      name   {r.name or '?'}",
             f"      items  {r.items}, newest {_age(r.latest)}"]
    if r.warning:
        lines.append(f"      note   {r.warning}")
    lines += [f"      - {t}" for t in r.titles[:3]]
    return "\n".join(lines)


def entry_dict(src: Resolved | dict, name: str | None = None, weight: float | None = None,
               kind: str | None = None, id: str | None = None, extra: dict | None = None) -> dict:
    """The sources.yml mapping for a Resolved result or a plain dict.

    A dict may carry a "resolved" key (as suggest_sources() returns) plus overrides
    (name, weight, kind, id); otherwise it is taken as sources.yml fields.
    """
    if isinstance(src, dict) and isinstance(src.get("resolved"), Resolved):
        base = src["resolved"]
        name = name or src.get("name")
        weight = weight if weight is not None else src.get("weight")
        kind = kind or src.get("kind")
        id = id or src.get("id")
        src = base
    if isinstance(src, Resolved):
        d: dict = {"name": name or src.name or config.slugify(src.site) or src.input}
        if src.google_news:
            d["google_news"] = dict(src.google_news)
        else:
            d["feed"] = src.feed
        if src.site:
            d["site"] = src.site
    else:
        d = {k: v for k, v in src.items() if k in config.SourceEntry.model_fields and v not in (None, "", [])}
        if name:
            d["name"] = name
    d["id"] = id or d.get("id") or config.slugify(d["name"])
    d["weight"] = float(weight if weight is not None else d.get("weight", 1.0))
    if (kind or d.get("kind")) == "blog":
        d["kind"] = "blog"
    else:
        d.pop("kind", None)
    d.update({k: v for k, v in (extra or {}).items() if v})
    order = ["id", "name", "feed", "google_news", "weight", "kind", "topics", "require", "exclude", "site", "enabled"]
    return {k: d[k] for k in order if k in d} | {k: v for k, v in d.items() if k not in order}


def format_entry(src: Resolved | dict, name: str | None = None, weight: float | None = None,
                 kind: str | None = None, id: str | None = None) -> str:
    """One sources.yml list item as YAML text ('- id: ...\\n  name: ...\\n')."""
    d = entry_dict(src, name=name, weight=weight, kind=kind, id=id)
    return yaml.safe_dump([d], sort_keys=False, allow_unicode=True, default_flow_style=False, width=1000)


# --------------------------------------------------------------------------- appending


def _existing(path: Path) -> list[dict]:
    if not path.exists():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise config.ConfigError(f"{path.name} is not a plain list of sources; add entries by hand")
    return [e for e in raw if isinstance(e, dict)]


def _feed_key(d: dict, lang: str = "en") -> str:
    if d.get("feed"):
        return str(d["feed"]).strip().rstrip("/").lower()
    gn = d.get("google_news") or {}
    return "gn:" + str(gn.get("site", "")).strip().rstrip("/").lower() + "|" + str(gn.get("keywords", ""))


def duplicate_info(d: dict, existing: list[dict]) -> tuple[str, str]:
    """(name of the existing entry, "feed" or "id") when `d` clashes with one, else ("", "").

    The same feed wins over the same id, so the message points at the real clash.
    """
    key, eid = _feed_key(d), d["id"]
    by_id = ""
    for e in existing:
        e_id = e.get("id") or config.slugify(str(e.get("name", "")))
        name = str(e.get("name") or e_id)
        if _feed_key(e) == key:
            return name, "feed"
        if e_id == eid and not by_id:
            by_id = name
    return (by_id, "id") if by_id else ("", "")


def duplicate_of(d: dict, existing: list[dict]) -> str:
    """Name of the existing entry that has the same feed or id, else ''."""
    return duplicate_info(d, existing)[0]


def add_sources(entries: list[Resolved | dict], path: Path | str) -> list[str]:
    """Append verified entries to sources.yml, skipping duplicates. Returns the added ids.

    The file is created with a short header if missing. Existing text (comments
    included) is kept byte for byte; the result is validated before writing.
    """
    path = Path(path)
    existing = _existing(path)
    text = path.read_text(encoding="utf-8") if path.exists() else HEADER
    if text and not text.endswith("\n"):
        text += "\n"
    added: list[str] = []
    for src in entries:
        r = src.get("resolved") if isinstance(src, dict) else src
        if isinstance(r, Resolved) and not r.ok:
            continue  # never write an unverified feed
        d = entry_dict(src)
        config.SourceEntry(**d)  # raises on a bad entry before anything is written
        if duplicate_of(d, existing):
            continue
        text += format_entry(d)
        existing.append(d)
        added.append(d["id"])
    if added:
        _validate(text, path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return added


def _validate(text: str, path: Path) -> None:
    """Run the real config loader on the new text, so a broken file is never written."""
    tmp = path.with_name(path.name + ".check")
    try:
        tmp.write_text(text, encoding="utf-8")
        config.load_sources(tmp)
    finally:
        tmp.unlink(missing_ok=True)


def sources_path() -> Path:
    return config.config_dir() / "sources.yml"


def _site_lang() -> str:
    try:
        return config.load().site.language
    except config.ConfigError:
        return "en"


# --------------------------------------------------------------------------- commands


def cmd_resolve(argv: list[str], client: httpx.Client | None = None) -> int:
    p = argparse.ArgumentParser(prog="tomopress resolve", description="Find and check the feed for websites.")
    p.add_argument("urls", nargs="+", metavar="URL")
    p.add_argument("--no-google-news", action="store_true", help="do not fall back to a Google News search")
    a = p.parse_args(argv)
    lang = _site_lang()
    ok = True
    for url in a.urls:
        r = resolve(url, lang, client, allow_google_news=not a.no_google_news)
        print(describe(r))
        ok &= r.ok
    return 0 if ok else 1


def _site_of(url: str) -> str:
    """'https://www.90min.com/teams/x?y=1' -> '90min.com/teams/x' (the Google News site: value)."""
    from urllib.parse import urlsplit

    from .resolve import normalize_url

    u = normalize_url(url)
    path = urlsplit(u).path.strip("/")
    return f"{_host(u)}/{path}" if path else _host(u)


def _keyword_source(a, client, lang: str) -> tuple[Resolved | None, str]:
    """A Google News search source from --keywords (+ optional URL for site:). (result, error)"""
    block: dict = {}
    if a.url:
        block["site"] = _site_of(a.url)
    block["keywords"] = a.keywords
    if a.days:
        block["days"] = a.days
    feed = config.GoogleNews(**block).url(lang)
    chk = check_feed(feed, client)
    if not chk.ok:
        return None, f"the Google News search returned nothing: {chk.error}"
    host = block.get("site", "").split("/")[0]
    chk.method, chk.google_news = "google-news", block
    chk.input = a.url or a.keywords
    chk.name = a.name or host or a.keywords[:40]
    chk.site = f"https://{host}/" if host else ""
    chk.warning = "Google News search (links go through news.google.com)"
    return chk, ""


def cmd_add_source(argv: list[str], client: httpx.Client | None = None) -> int:
    p = argparse.ArgumentParser(prog="tomopress add-source", description="Resolve a website or feed and add it to config/sources.yml.")
    p.add_argument("url", nargs="?", help="website or feed URL (optional with --keywords and --name)")
    p.add_argument("--name")
    p.add_argument("--weight", type=float, default=1.0, help="0.5 minor blog .. 3.0 major outlet (default 1)")
    p.add_argument("--blog", action="store_true", help="list it under 'From the bloggers'")
    p.add_argument("--no-google-news", action="store_true", help="do not fall back to a Google News search")
    p.add_argument("--keywords", help='make it a Google News search, e.g. \'intitle:"Man Utd" OR intitle:"Manchester United"\' '
                   "(limited to the URL's site and path when a URL is given)")
    p.add_argument("--days", type=int, help="Google News look-back in days (default: from the site's pace)")
    p.add_argument("--require", help="regex: keep only articles matching it")
    p.add_argument("--exclude", help="regex: drop articles matching it")
    p.add_argument("--whole-site", action="store_true", help="add the whole site's feed even for a section/tag URL")
    a = p.parse_args(argv)
    if not a.url and not a.keywords:
        print("add-source: give a URL, or --keywords with --name", file=sys.stderr)
        return 2
    if not a.url and not a.name:
        print("add-source: a keyword-only search needs --name", file=sys.stderr)
        return 2
    lang = _site_lang()
    if a.keywords:
        r, err = _keyword_source(a, client, lang)
        if r is None:
            print(f"Not added: {err}", file=sys.stderr)
            return 1
    else:
        r = resolve(a.url, lang, client, allow_google_news=not a.no_google_news)
    print(describe(r))
    if not r.ok:
        print("Not added: no working feed.", file=sys.stderr)
        return 1
    if r.suggestion and not a.keywords and not a.whole_site:
        kw = r.suggestion.get("keywords", "")
        print(f"\nNot added: {r.warning}", file=sys.stderr)
        print("Add a Google News search of just this section:\n"
              f"  uv run tomopress add-source {shlex.quote(a.url)} --keywords {shlex.quote(kw)}\n"
              "or add the whole site's feed anyway with --whole-site.", file=sys.stderr)
        return 1
    if a.days:
        if r.google_news is not None and not a.keywords:
            r.google_news = {**r.google_news, "days": a.days}
        elif not a.keywords:
            print("Note: --days only applies to Google News sources; ignored.", file=sys.stderr)
    extra = {"require": a.require, "exclude": a.exclude}
    path = sources_path()
    d = entry_dict(r, name=a.name, weight=a.weight, kind="blog" if a.blog else "news", extra=extra)
    try:
        config.SourceEntry(**d)
    except ValueError as e:  # bad regex, weight out of range ...
        print(f"Not added: {e}", file=sys.stderr)
        return 1
    dup, why = duplicate_info(d, _existing(path))
    if dup:
        if why == "feed":
            print(f"Not added: {path.name} already has this source (same feed as entry {dup!r}).", file=sys.stderr)
        else:
            print(f"Not added: {path.name} already has this source (the id {d['id']!r} is taken by {dup!r}, "
                  "which has a different feed). Use --name for a different id.", file=sys.stderr)
        return 1
    add_sources([d], path)
    print(f"\nAdded to {path}:\n{format_entry(d)}", end="")
    return 0


def remove_source(ident: str, path: Path | str) -> dict:
    """Delete one entry (matched by id, else by name) from sources.yml, keeping every other line.

    Returns the removed mapping. The file is re-validated before it is written.
    """
    path = Path(path)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    root = yaml.compose(text) if text.strip() else None
    if not isinstance(root, yaml.SequenceNode):
        raise config.ConfigError(f"{path.name} has no list of sources to remove from")
    wanted = ident.strip().lower()
    hits = []
    for node in root.value:
        if not isinstance(node, yaml.MappingNode):
            continue
        d = _node_dict(node)
        e_id = str(d.get("id") or config.slugify(str(d.get("name", ""))))
        hits.append((node, d, e_id))
    chosen = [h for h in hits if h[2].lower() == wanted] or [h for h in hits if str(h[1].get("name", "")).lower() == wanted]
    if not chosen:
        raise config.ConfigError(f"no source with id or name {ident!r}; ids: {', '.join(h[2] for h in hits)}")
    if len(chosen) > 1:
        raise config.ConfigError(f"{ident!r} matches {len(chosen)} sources; use the id")
    node, d, _ = chosen[0]
    if getattr(node, "flow_style", False):
        raise config.ConfigError("that entry is written in {flow style}; remove it by hand")
    lines = text.splitlines(keepends=True)
    start = node.start_mark.line
    while start > 0 and not lines[start].lstrip().startswith("-") and lines[start - 1].strip():
        start -= 1  # the "- " may sit on the line before a nested key
    idx = root.value.index(node)
    end = root.value[idx + 1].start_mark.line if idx + 1 < len(root.value) else len(lines)
    while end > start + 1 and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
        end -= 1  # blank lines and comments after the entry belong to what follows
    new = "".join(lines[:start] + lines[end:])
    _validate(new, path)
    path.write_text(new, encoding="utf-8")
    return d


def _node_dict(node: yaml.MappingNode) -> dict:
    out = {}
    for k, v in node.value:
        if isinstance(k, yaml.ScalarNode) and isinstance(v, yaml.ScalarNode):
            out[k.value] = v.value
    return out


def cmd_remove_source(argv: list[str], client: httpx.Client | None = None) -> int:
    p = argparse.ArgumentParser(prog="tomopress remove-source", description="Delete a source from config/sources.yml.")
    p.add_argument("source", metavar="ID_OR_NAME")
    a = p.parse_args(argv)
    path = sources_path()
    try:
        d = remove_source(a.source, path)
    except config.ConfigError as e:
        print(f"Not removed: {e}", file=sys.stderr)
        return 1
    print(f"Removed {d.get('name') or a.source} from {path}")
    return 0


def silent_days(entry: config.SourceEntry, pace: str = "normal") -> int:
    """How many quiet days make a source 'silent': blogs 60, news 14 (30 on the slow pace)."""
    if entry.kind == "blog":
        return SILENT_DAYS_BLOG
    return SILENT_DAYS_SLOW if pace == "slow" else SILENT_DAYS


def check_all(entries: list[config.SourceEntry], site, client: httpx.Client | None = None,
              now: datetime | None = None) -> list[dict]:
    """Fetch every enabled source; status ok / silent (nothing recent) / failed.

    `site` is the SiteConfig (language + pace) or a language code. A Google News search
    that returns nothing is silent, not failed: the search itself works.
    """
    now = now or datetime.now(timezone.utc)
    pace = getattr(site, "pace", "normal")
    todo = [e for e in entries if e.enabled]
    own = client is None
    c = client or make_client()
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda e: check_feed(e.to_source(site).feed, c), todo))
    finally:
        if own:
            c.close()
    out = []
    for e, r in zip(todo, results):
        days = silent_days(e, pace)
        if not r.ok and e.google_news and not e.feed and "no entries" in r.error:
            status, reason = "silent", "the Google News search returned no items"
        elif not r.ok:
            status, reason = "failed", r.error
        elif r.latest is None or now - r.latest > timedelta(days=days):
            status = "silent"
            reason = f"no entry in {days} days" + (f" (newest {_age(r.latest, now)})" if r.latest else " (undated)")
        else:
            status, reason = "ok", ""
        out.append({"id": e.id, "name": e.name, "feed": r.feed, "status": status, "reason": reason,
                    "items": r.items, "latest": r.latest.isoformat() if r.latest else None})
    return out


def cmd_check_sources(argv: list[str], client: httpx.Client | None = None) -> int:
    p = argparse.ArgumentParser(prog="tomopress check-sources", description="Fetch every configured feed and report problems.")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("-q", "--quiet", action="store_true", help="only problems and the summary line")
    a = p.parse_args(argv)
    cfg = config.load()
    rows = check_all(cfg.sources, cfg.site, client)
    counts = {s: sum(r["status"] == s for r in rows) for s in ("ok", "silent", "failed")}
    now = datetime.now(timezone.utc)
    if a.json:
        print(json.dumps({"checked": len(rows), **counts, "sources": rows}, indent=1, ensure_ascii=False))
    else:
        width = max((len(r["name"]) for r in rows), default=0)
        for r in rows:
            if a.quiet and r["status"] == "ok":
                continue
            newest = _age(datetime.fromisoformat(r["latest"]), now) if r["latest"] else "undated"
            line = f"{r['status']:6}  {r['name']:{width}}  {r['items']:>3} items  newest {newest}"
            if r["status"] == "failed":
                line = f"{r['status']:6}  {r['name']:{width}}"
            print(line)
            if r["status"] != "ok":
                print(f"        {r['reason']}\n        {r['feed']}")
        print(f"{len(rows)} checked: {counts['ok']} ok, {counts['silent']} silent, {counts['failed']} failed")
    return 1 if counts["failed"] else 0


def cmd_suggest_sources(argv: list[str], client: httpx.Client | None = None, anthropic_client=None) -> int:
    p = argparse.ArgumentParser(prog="tomopress suggest-sources", description="Ask Claude for outlets on the subject and verify their feeds.")
    p.add_argument("--n", type=int, default=25, help="how many candidates to ask for (default 25)")
    p.add_argument("--add", action="store_true", help="append the verified ones to config/sources.yml")
    a = p.parse_args(argv)
    from .suggest import SuggestError, suggest_sources

    site = config.load().site
    try:
        found = suggest_sources(site.subject, site.language, n=a.n, client=anthropic_client, http=client)
    except SuggestError as e:
        print(f"suggest-sources: {e}", file=sys.stderr)
        return 2
    for s in found:
        r = s["resolved"]
        print(f"{s['weight']:>3.1f} {s['kind']:4} {s['name']}: {s['why']}\n         {r.feed} ({r.method}, newest {_age(r.latest)})")
    print(f"{len(found)} verified")
    if a.add:
        added = add_sources(found, sources_path())
        print(f"Added {len(added)} to {sources_path()}: {', '.join(added) or '(all were already there)'}")
    return 0


COMMANDS = {"resolve": cmd_resolve, "add-source": cmd_add_source, "remove-source": cmd_remove_source,
            "check-sources": cmd_check_sources, "suggest-sources": cmd_suggest_sources}


def main(args: list[str]) -> int:
    """Entry point from tomopress.__main__: args[0] is the command name."""
    if not args or args[0] not in COMMANDS:
        print(__doc__)
        return 2
    import logging

    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per request drowns the results
    try:
        return COMMANDS[args[0]](args[1:])
    except SystemExit as e:  # argparse --help / usage errors
        return int(e.code or 0)
