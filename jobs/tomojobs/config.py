"""Site settings live in config/: site.yml, companies.yml, categories.yml, tags.yml."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .normalize import slugify


@dataclass
class Config:
    root: Path
    site: dict = field(default_factory=dict)
    companies: list[dict] = field(default_factory=list)
    categories: list[dict] = field(default_factory=list)
    tags: dict[str, str] = field(default_factory=dict)
    links: list[dict] = field(default_factory=list)
    featured: list[dict] = field(default_factory=list)

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def cache(self) -> Path:
        return self.root / ".cache"

    @property
    def out(self) -> Path:
        return self.root / "site"

    @property
    def base_url(self) -> str:
        u = os.environ.get("TOMOJOBS_BASE_URL") or self.site.get("base_url") or "https://jobs.tomotiki.app/"
        return u if u.endswith("/") else u + "/"


def _yaml(path: Path, default):
    if not path.exists():
        return default
    return yaml.safe_load(path.read_text()) or default


def load(root: str | Path | None = None) -> Config:
    root = Path(root or os.environ.get("TOMOJOBS_ROOT") or Path(__file__).resolve().parent.parent)
    c = root / "config"
    cfg = Config(root=root)
    cfg.site = _yaml(c / "site.yml", {})
    raw = _yaml(c / "companies.yml", [])
    seen = set()
    for item in raw:
        item = dict(item)
        item.setdefault("id", slugify(item["name"]))
        if item["id"] in seen:
            raise ValueError(f"companies.yml: duplicate company id {item['id']}")
        seen.add(item["id"])
        cfg.companies.append(item)
    cfg.categories = _yaml(c / "categories.yml", [])
    cfg.tags = _yaml(c / "tags.yml", {})
    cfg.links = _yaml(c / "links.yml", [])
    cfg.featured = _yaml(c / "featured.yml", [])
    return cfg


def check(cfg: Config) -> list[str]:
    problems = []
    from .ats import FETCHERS
    for co in cfg.companies:
        if co.get("ats") not in FETCHERS:
            problems.append(f"{co['name']}: unknown ats '{co.get('ats')}'")
        if not co.get("slug"):
            problems.append(f"{co['name']}: no slug")
    for r in cfg.categories:
        for p in r.get("title", []) + r.get("department", []):
            try:
                re.compile(p)
            except re.error as e:
                problems.append(f"categories.yml {r.get('name')}: bad pattern {p!r}: {e}")
    for name, p in cfg.tags.items():
        try:
            re.compile(p)
        except re.error as e:
            problems.append(f"tags.yml {name}: bad pattern {p!r}: {e}")
    if not cfg.site.get("name"):
        problems.append("site.yml: name is missing")
    return problems
