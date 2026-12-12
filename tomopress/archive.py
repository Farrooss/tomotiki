"""Archive stage: remember each day's top stories, so the site has a history.

Runs after `rewrite` and before `build`. Each run takes the current top ARCHIVE_TOP stories (by
score, with the owner's `hide` and `headlines` edits applied, pins ignored) and merges them into
the file for today:

    data/archive-YYYY-MM-DD.json     list[ArchivedStory], best first

"Today" is the site's own day (site.yml `timezone`, default UTC). A story that stays on the
front page across midnight is in both days. For each story a day keeps its newest headline,
description and outlet list, its peak score and its best rank that day. Days are ordered by
peak score and keep at most DAY_KEEP stories; the day page shows the first DAY_SHOW.

The files sit directly in data/ (not in a sub-folder) so the update workflow's existing
`git add -f data/*.json` commits them; old sites need no workflow change. A past day's file
never changes again, so git stores it once.

The build stage renders /archive/ (every day, newest first) and /archive/YYYY-MM-DD/ (one day,
with links to the day before and after), and lists them in the sitemap.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from pathlib import Path

from pydantic import TypeAdapter

from . import config, store
from . import edits as edits_mod
from .models import Story, utcnow

log = logging.getLogger("tomopress.archive")

ARCHIVE_TOP = 30      # stories taken from each run
DAY_KEEP = 60         # stories kept per day
DAY_SHOW = 30         # stories shown on a day page
MAX_IDS = 40          # article ids kept per story (enough to match edits.yml addresses)
MAX_OUTLETS = 12
FILE_RE = re.compile(r"archive-(\d{4}-\d{2}-\d{2})\.json$")


class ArchivedStory(Story):
    peak_score: float = 0.0
    best_rank: int = 0
    last_seen: datetime | None = None


_day = TypeAdapter(list[ArchivedStory])


def day_path(day: date, data: Path | None = None) -> Path:
    return (data or store.DATA) / f"archive-{day.isoformat()}.json"


def local_day(now: datetime, site: config.SiteConfig | None = None) -> date:
    site = site or config.load().site
    return now.astimezone(site.tz).date()


def load_day(day: date, data: Path | None = None) -> list[ArchivedStory]:
    p = day_path(day, data)
    return _day.validate_json(p.read_bytes()) if p.exists() else []


def save_day(day: date, items: list[ArchivedStory], data: Path | None = None) -> None:
    p = day_path(day, data)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(_day.dump_json(items, indent=1, exclude={"__all__": {"pulse"}}))
    tmp.replace(p)


def days(data: Path | None = None) -> list[date]:
    """Every archived day, oldest first."""
    folder = data or store.DATA
    if not folder.is_dir():
        return []
    out = []
    for p in folder.iterdir():
        m = FILE_RE.fullmatch(p.name)
        if m:
            try:
                out.append(date.fromisoformat(m.group(1)))
            except ValueError:
                continue
    return sorted(out)


def load_all(data: Path | None = None) -> dict[date, list[ArchivedStory]]:
    return {d: load_day(d, data) for d in days(data)}


def _slim(s: Story, rank: int, now: datetime) -> ArchivedStory:
    d = s.model_dump()
    d.update(article_ids=s.article_ids[:MAX_IDS], outlets=s.outlets[:MAX_OUTLETS], pulse=[],
             peak_score=s.score, best_rank=rank, last_seen=now)
    return ArchivedStory(**d)


def update_day(existing: list[ArchivedStory], top: list[Story], now: datetime) -> list[ArchivedStory]:
    """Merge this run's top stories into a day's list."""
    by_id = {s.id: s for s in existing}
    # a story whose id changed (clusters merged) is found by a shared article
    by_article = {aid: s.id for s in existing for aid in s.article_ids}
    for rank, s in enumerate(top, 1):
        # by_id lookups only: two of today's stories can share an article with one saved story
        # (a cluster split), and the first of them has already taken its place.
        old_id = s.id if s.id in by_id else next(
            (by_article[a] for a in s.article_ids if by_article.get(a) in by_id), None)
        new = _slim(s, rank, now)
        old = by_id.pop(old_id, None) if old_id is not None else None
        if old is not None:
            new.peak_score = max(old.peak_score, new.peak_score)
            new.best_rank = min(old.best_rank or rank, rank)
            new.first_seen = min(old.first_seen, new.first_seen)
        by_id[new.id] = new
    out = sorted(by_id.values(), key=lambda s: (-s.peak_score, s.best_rank, s.id))
    return out[:DAY_KEEP]


def ranked_for_day(stories: list[Story], owner_edits: edits_mod.Edits) -> list[Story]:
    shown = edits_mod.apply_text(stories, owner_edits)
    return sorted(shown, key=lambda s: (-s.score, s.id))[:ARCHIVE_TOP]


def run(stories: list[Story], now: datetime, owner_edits: edits_mod.Edits | None = None,
        data: Path | None = None) -> tuple[date, int]:
    owner_edits = owner_edits if owner_edits is not None else edits_mod.load_active(now)
    day = local_day(now)
    top = ranked_for_day(stories, owner_edits)
    if not top:
        return day, 0
    items = update_day(load_day(day, data), top, now)
    save_day(day, items, data)
    return day, len(items)


def main() -> None:
    now = utcnow()
    day, n = run(store.load_stories(), now)
    log.info("archive: %s holds %d stories", day.isoformat(), n)
