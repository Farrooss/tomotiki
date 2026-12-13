"""tomopress: build a self-ranking news front page for any subject.

Usage: tomopress <command>   (or: uv run python -m tomopress <command>)

Pipeline
  run        collect -> cluster -> rewrite -> archive -> track -> build (the default)
  collect    read every feed in config/sources.yml
  cluster    group articles about the same event and rank them
  rewrite    rewrite clickbait headlines with Claude (needs ANTHROPIC_API_KEY)
  archive    add the current top stories to today's archive (data/archive-YYYY-MM-DD.json)
  track      prices, firmware, games and release dates (only with config/tracker.yml; docs/TRACKER.md)
  build      render the site into site/

Site owner tools
  init             create config/ for a new site (interactive, or with flags; --help)
  check            validate config/ and print a summary (warns about hard-to-read colours)
  themes           list the built-in looks with their contrast (docs/THEMES.md)
  resolve URL      find the RSS/Atom feed for a website and check it
  add-source URL   resolve a website or feed and add it to config/sources.yml
  remove-source ID remove a source from config/sources.yml
  check-sources    fetch every configured feed and report broken or silent ones
  suggest-sources  ask Claude for outlets on the subject, verify them (needs a key)
  topics           generate or check config/topics.yml (`topics --help`)
  edit             pin, hide, fix headlines, merge, split, block (config/edits.yml; `edit --help`)
  due              exit 0 if an update is due (update_every_hours in site.yml), else 1

Each stage is a module with a `main() -> None` that reads/writes state via
tomopress.store. `run` executes all stages in order; a failing optional stage
(rewrite) must not stop the site from building.
"""

from __future__ import annotations

import importlib
import json
import logging
import sys
from datetime import datetime, timedelta

from . import config

STAGES = ["collect", "cluster", "rewrite", "archive", "track", "build"]
OPTIONAL = {"rewrite", "archive", "track"}
# Commands implemented in their own modules: name -> module. Each module has
# main(args: list[str]) -> int, where args[0] is the command name.
TOOLS: dict[str, str] = {
    "init": "init",
    "resolve": "sources_cli",
    "add-source": "sources_cli",
    "check-sources": "sources_cli",
    "remove-source": "sources_cli",
    "suggest-sources": "sources_cli",
    "topics": "topicgen",
    "edit": "edits",
}

log = logging.getLogger("tomopress")


MODULES = {"track": "tracker"}   # stage name -> module, where they differ


def run_stage(name: str) -> None:
    mod = importlib.import_module(f"tomopress.{MODULES.get(name, name)}")
    log.info("stage %s: start", name)
    mod.main()
    log.info("stage %s: done", name)


def _last_run_path():
    from . import store

    return store.DATA / "last_run.json"


def mark_run() -> None:
    from . import store
    from .models import utcnow

    store.write_json(_last_run_path(), {"finished": utcnow().isoformat()})


def is_due(now: datetime | None = None) -> bool:
    """True if the last full run finished at least update_every_hours ago (with 10 min slack)."""
    from .models import utcnow

    now = now or utcnow()
    path = _last_run_path()
    if not path.exists():
        return True
    try:
        last = datetime.fromisoformat(json.loads(path.read_text())["finished"])
    except (OSError, ValueError, KeyError):
        return True
    interval = timedelta(hours=config.load().site.update_interval_h) - timedelta(minutes=10)
    return now - last >= interval


def check() -> int:
    cfg = config.load()
    site = cfg.site
    news = [s for s in cfg.sources if s.enabled and s.kind == "news"]
    blogs = [s for s in cfg.sources if s.enabled and s.kind == "blog"]
    print(f"site      {site.name} — {site.subject}")
    print(f"language  {site.language}   pace {site.pace}   update every {site.update_interval_h:g}h")
    pack = config.locale_pack(site.language)
    page_text = "English" if site.lang == "en" else (f"built-in {pack['name']}" if pack else "English (no built-in translation)")
    if site.labels:
        page_text += f", {len(site.labels)} label(s) changed in site.yml"
    print(f"theme     {site.theme}   page text {page_text}")
    print(f"sources   {len(news)} news, {len(blogs)} blogs ({len(cfg.sources) - len(news) - len(blogs)} disabled)")
    print(f"topics    {', '.join(t.label for t in cfg.topics) or '(none: Top + Latest only)'}")
    thr = site.similarity_threshold
    print(f"embedding {site.embedding} (threshold {'auto' if thr is None else f'{thr:.2f}'})")
    print(f"base url  {config.base_url(site)}")
    from . import edits as edits_mod

    e = edits_mod.load()
    if not e.is_empty():
        live = e.active()
        print("edits     " + ", ".join(f"{len(getattr(live, k))} {k}" for k in edits_mod.SECTIONS if getattr(live, k))
              + (f" ({sum(len(getattr(e, k)) for k in edits_mod.SECTIONS) - sum(len(getattr(live, k)) for k in edits_mod.SECTIONS)} expired)"
                 if live != e else ""))
    from . import tracker

    if tracker.enabled():
        t = tracker.load_config()
        print(f"tracker   {len(t.devices)} devices, {sum(len(d.offers) for d in t.devices)} store offers, "
              f"{len(t.firmware)} firmware, games {'on' if t.games.steam_deck else 'off'} (config/tracker.yml)")
    if not news:
        print("warning: no enabled news sources; the site will stay empty", file=sys.stderr)
    from . import themes

    if site.palette or site.owner_accent:   # the built-in themes are tested; owner colours are checked here
        for p in themes.problems(*site.tokens):
            print(f"warning: hard to read: {p} (WCAG AA; see docs/THEMES.md)", file=sys.stderr)
    return 0


def list_themes() -> int:
    from . import themes

    try:
        current = config.load().site.theme
    except config.ConfigError:
        current = ""   # no site yet: just the list
    for kind, blurb in themes.KINDS.items():
        group = [t for t in themes.THEMES.values() if t.kind == kind]
        if group:
            print(f"\n{blurb}")
        for t in group:
            mark = "*" if t.name == current else " "
            print(f" {mark} {t.name:10} {t.label:10} text {themes.weakest_text(t):4.1f}:1  {t.description}")
    print("\n* = this site. Preview any look on the live site with ?theme=<name>.")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cmd = argv[1] if len(argv) > 1 else "run"
    try:
        if cmd == "run":
            config.load()  # fail early with a readable message
            from . import edits as edits_mod

            edits_mod.load()
            for stage in STAGES:
                try:
                    run_stage(stage)
                except Exception:
                    if stage in OPTIONAL:
                        log.exception("optional stage %s failed; continuing", stage)
                    else:
                        raise
            mark_run()
            return 0
        if cmd in STAGES:
            run_stage(cmd)
            return 0
        if cmd == "check":
            return check()
        if cmd == "themes":
            return list_themes()
        if cmd == "due":
            due = is_due()
            print("due" if due else "not due")
            return 0 if due else 1
        if cmd in TOOLS:
            return importlib.import_module(f"tomopress.{TOOLS[cmd]}").main(argv[1:])
    except config.ConfigError as e:
        print(f"Config error: {e}", file=sys.stderr)
        return 3
    print(__doc__)
    return 0 if cmd in {"help", "-h", "--help"} else 2


def cli() -> None:
    sys.exit(main(sys.argv))


if __name__ == "__main__":
    cli()
