"""tomojobs command line: check | discover | collect | logos | build | run | due"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

from . import config


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tomojobs", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="validate config/")
    d = sub.add_parser("discover", help="find job boards for the names in candidates.yml")
    d.add_argument("--dry-run", action="store_true", help="report only, don't change companies.yml")
    d.add_argument("names", nargs="*", help="only these candidate names (re-checks them)")
    c = sub.add_parser("collect", help="read every company's job board")
    c.add_argument("companies", nargs="*", help="only these company ids")
    sub.add_parser("logos", help="fetch company logos from their own websites (cached 30 days)")
    sub.add_parser("build", help="build the static site into site/ from the last collect")
    r = sub.add_parser("run", help="collect, then build")
    r.add_argument("companies", nargs="*")
    sub.add_parser("due", help="exit 0 if update_every_hours has passed since the last run")
    a = ap.parse_args(argv)
    cfg = config.load()

    if a.cmd == "check":
        problems = config.check(cfg)
        for p in problems:
            print("!", p)
        print(f"{len(cfg.companies)} companies, {len(cfg.categories)} categories, {len(cfg.tags)} tags")
        return 1 if problems else 0
    if a.cmd == "discover":
        from . import discover
        discover.run(cfg, write=not a.dry_run, names=a.names or None)
        return 0
    if a.cmd in ("collect", "run"):
        from . import collect
        collect.run(cfg, only=a.companies or None)
        if a.cmd == "collect":
            return 0
    if a.cmd in ("logos", "run"):
        from . import logos
        try:
            jobs = json.loads((cfg.cache / "jobs.json").read_text())["jobs"]
            logos.run(cfg, jobs)
        except Exception as e:  # logos are a nice-to-have: never stop the build for them
            print(f"logos: skipped ({type(e).__name__}: {e})")
        if a.cmd == "logos":
            return 0
    if a.cmd in ("build", "run"):
        from . import build
        build.run(cfg)
        return 0
    if a.cmd == "due":
        try:
            st = json.loads((cfg.data / "state.json").read_text())
            last = datetime.fromisoformat(st["updated"])
        except Exception:
            return 0
        hours = float(cfg.site.get("update_every_hours", 3))
        due = datetime.now(timezone.utc) - last >= timedelta(hours=hours) - timedelta(minutes=10)
        print("due" if due else f"not due (last run {last.isoformat()})")
        return 0 if due else 1
    return 2


def cli():
    sys.exit(main())


if __name__ == "__main__":
    cli()
