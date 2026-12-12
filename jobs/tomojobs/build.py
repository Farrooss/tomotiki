"""build (placeholder while the site templates are written)."""
from __future__ import annotations
import json
from .config import Config


def run(cfg: Config) -> None:
    jobs = json.loads((cfg.cache / "jobs.json").read_text())["jobs"]
    out = cfg.out
    (out / "stats").mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(f"<p>{len(jobs)} jobs</p>")
    (out / "404.html").write_text("<p>Not found</p>")
    (out / "stats" / "index.html").write_text("<pre>" + json.dumps([{k: j.get(k) for k in ("company", "title", "location_label", "countries", "workplace", "category", "seniority", "type", "salary_label", "tags", "posted")} for j in jobs], indent=1, ensure_ascii=False) + "</pre>")
    print(f"build: {len(jobs)} jobs")
