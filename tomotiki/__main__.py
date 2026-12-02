"""CLI: python -m tomotiki [collect|cluster|rewrite|build|run]

Each stage is a module with a `main() -> None` that reads/writes state via
tomotiki.store. `run` executes all stages in order; a failing optional stage
(rewrite) must not stop the site from building.
"""

from __future__ import annotations

import importlib
import logging
import sys

STAGES = ["collect", "cluster", "rewrite", "build"]
OPTIONAL = {"rewrite"}

log = logging.getLogger("tomotiki")


def run_stage(name: str) -> None:
    mod = importlib.import_module(f"tomotiki.{name}")
    log.info("stage %s: start", name)
    mod.main()
    log.info("stage %s: done", name)


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cmd = argv[1] if len(argv) > 1 else "run"
    if cmd == "run":
        for stage in STAGES:
            try:
                run_stage(stage)
            except Exception:
                if stage in OPTIONAL:
                    log.exception("optional stage %s failed; continuing", stage)
                else:
                    raise
        return 0
    if cmd in STAGES:
        run_stage(cmd)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
