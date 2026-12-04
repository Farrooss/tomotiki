"""Load/save pipeline state as JSON under data/. Stages use only these helpers."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, TypeAdapter

from .config import root_dir
from .models import Article, Rewrite, Story

ROOT = root_dir()
DATA = Path(os.environ.get("TOMOPRESS_DATA") or ROOT / "data")
SITE = Path(os.environ.get("TOMOPRESS_SITE") or ROOT / "site")

T = TypeVar("T", bound=BaseModel)


def _load(path: Path, adapter: TypeAdapter, default):
    if not path.exists():
        return default
    return adapter.validate_json(path.read_bytes())


def _save(path: Path, adapter: TypeAdapter, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(adapter.dump_json(value, indent=1))
    tmp.replace(path)


_articles = TypeAdapter(list[Article])
_stories = TypeAdapter(list[Story])
_rewrites = TypeAdapter(dict[str, Rewrite])


def load_articles() -> list[Article]:
    return _load(DATA / "articles.json", _articles, [])


def save_articles(items: list[Article]) -> None:
    _save(DATA / "articles.json", _articles, items)


def load_stories() -> list[Story]:
    return _load(DATA / "stories.json", _stories, [])


def save_stories(items: list[Story]) -> None:
    _save(DATA / "stories.json", _stories, items)


def load_rewrites() -> dict[str, Rewrite]:
    return _load(DATA / "rewrites.json", _rewrites, {})


def save_rewrites(items: dict[str, Rewrite]) -> None:
    _save(DATA / "rewrites.json", _rewrites, items)


def write_json(path: Path, obj) -> None:
    """Write JSON atomically (temp file + rename) so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str))
    tmp.replace(path)
