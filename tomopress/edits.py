"""Editor overrides: config/edits.yml lets the site owner step in where the algorithm is wrong.

The file is optional. Every section is a list; a story is named by the address of any article
in it (usually the headline's link, copied from the site), or by its story id.

    pin:        # put a story at the top of the front page (first entry = first place)
      - https://www.example.com/news/big-story
      - url: https://www.example.com/news/other-story
        until: 2026-12-06          # optional: the entry stops counting after this date/time
    hide:       # take a story off every page, the feed and the archive
      - https://www.example.com/news/wrong-story
    headlines:  # replace a story's headline (and, optionally, its description)
      - url: https://www.example.com/news/story
        headline: Plain, specific headline
        description: Optional new description.
    merge:      # these articles are about the same event: show them as one story
      - [https://a.example/x, https://b.example/y]
    split:      # this article is not about its story: show it on its own
      - https://c.example/z
    block:      # drop articles for good: an exact address, or a pattern (title or address)
      - https://spam.example/post
      - pattern: "(?i)sponsored|betting tips"

Every entry may be a plain address or a mapping with `url:` (merge: `urls:`), plus the optional
`until:` and `note:` (a reminder for yourself; the site never shows it).

Where each section is applied:
- block: the collect stage (articles never enter data/) and again in the cluster stage.
- merge, split: the cluster stage, after grouping.
- hide, headlines: the archive and build stages (so the archive and the feed respect them too).
- pin: the build stage (front page, topic pages, feed); never the archive, which keeps the
  algorithm's order.

`tomopress edit ...` (main() below) changes the file from the command line, and the "Edit a
story" issue form runs it from a phone. It rewrites the file in a fixed layout, so keep notes
in `note:` fields rather than in comments.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from . import config
from .models import Article, Story, utcnow

FILE = "edits.yml"
STORY_ID = re.compile(r"[0-9a-f]{40}")


def _ref_id(ref: str) -> str:
    """An article/story id for an address or a bare id."""
    ref = ref.strip()
    if STORY_ID.fullmatch(ref):
        return ref
    from .collect import article_id, canonical_url

    return article_id(canonical_url(ref))


def _to_dt(v: Any) -> datetime | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if isinstance(v, date):  # a bare date counts until the end of that day (UTC)
        return datetime.combine(v, time.max, tzinfo=timezone.utc)
    text = str(v).strip()
    try:
        if len(text) == 10:
            return datetime.combine(date.fromisoformat(text), time.max, tzinfo=timezone.utc)
        d = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as e:
        raise ValueError(f"until: {text!r} is not a date like 2026-12-06 or 2026-12-06T18:00") from e
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


class _Entry(BaseModel):
    until: datetime | None = None
    note: str = ""

    @model_validator(mode="before")
    @classmethod
    def _plain(cls, v: Any) -> Any:
        return {"url": v} if isinstance(v, str) else v

    @field_validator("until", mode="before")
    @classmethod
    def _until(cls, v: Any) -> datetime | None:
        return _to_dt(v)

    def active(self, now: datetime) -> bool:
        return self.until is None or now <= self.until


class StoryRef(_Entry):
    url: str

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        if not (STORY_ID.fullmatch(v) or re.match(r"https?://\S+$", v)):
            raise ValueError(f"{v!r} is not an address (https://...) or a story id")
        return v

    @property
    def id(self) -> str:
        return _ref_id(self.url)


class Headline(StoryRef):
    headline: str
    description: str | None = None

    @field_validator("headline")
    @classmethod
    def _text(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("headline must not be empty")
        return v


class Merge(_Entry):
    urls: list[str]

    @model_validator(mode="before")
    @classmethod
    def _plain(cls, v: Any) -> Any:
        return {"urls": v} if isinstance(v, list) else v

    @field_validator("urls")
    @classmethod
    def _two(cls, v: list[str]) -> list[str]:
        v = [u.strip() for u in v if u and u.strip()]
        if len(v) < 2:
            raise ValueError("a merge needs at least two addresses")
        return v

    @property
    def ids(self) -> list[str]:
        return [_ref_id(u) for u in self.urls]


class Block(_Entry):
    url: str = ""
    pattern: str = ""

    @model_validator(mode="after")
    def _one(self) -> "Block":
        if bool(self.url) == bool(self.pattern):
            raise ValueError("a block entry needs either an address or `pattern:`")
        if self.pattern:
            try:
                re.compile(self.pattern)
            except re.error as e:
                raise ValueError(f"pattern is not valid: {e}") from e
        return self


class Edits(BaseModel):
    pin: list[StoryRef] = Field(default_factory=list)
    hide: list[StoryRef] = Field(default_factory=list)
    headlines: list[Headline] = Field(default_factory=list)
    merge: list[Merge] = Field(default_factory=list)
    split: list[StoryRef] = Field(default_factory=list)
    block: list[Block] = Field(default_factory=list)

    model_config = {"extra": "forbid"}

    # ---- queries (expired entries never count)
    def active(self, now: datetime | None = None) -> "Edits":
        now = now or utcnow()
        return Edits(**{k: [e for e in getattr(self, k) if e.active(now)] for k in SECTIONS})

    def is_empty(self) -> bool:
        return not any(getattr(self, k) for k in SECTIONS)

    def blocked(self, a: Article) -> bool:
        if not self.block:
            return False
        urls = {b.url for b in self.block if b.url}
        ids = {_ref_id(u) for u in urls}
        if a.id in ids or a.url in urls:
            return True
        text = f"{a.title}\n{a.url}"
        return any(b.pattern and re.search(b.pattern, text) for b in self.block)


SECTIONS = ("pin", "hide", "headlines", "merge", "split", "block")


def path() -> Path:
    return config.config_dir() / FILE


def load(p: Path | None = None) -> Edits:
    """The owner's edits (all of them, expired ones included). Missing file = no edits."""
    p = p or path()
    raw = config._read_yaml(p, {})
    if not isinstance(raw, dict):
        raise config.ConfigError(f"{p.name} must be a mapping with sections like pin:, hide:, headlines:")
    raw = {k: (v or []) for k, v in raw.items()}
    try:
        return Edits(**raw)
    except ValidationError as e:
        raise config._explain(p, e) from None


def load_active(now: datetime | None = None) -> Edits:
    return load().active(now)


def matches(story: Story, ref_id: str, ref: str = "") -> bool:
    return ref_id == story.id or ref_id in story.article_ids or (bool(ref) and ref == story.url)


def find(stories: list[Story], ref: StoryRef) -> Story | None:
    rid = ref.id
    return next((s for s in stories if matches(s, rid, ref.url)), None)


# ---------------------------------------------------------------- applying


def regroup(groups: list[list[int]], articles: list[Article], edits: Edits) -> list[list[int]]:
    """Cluster-stage edits: split articles out of their groups, then merge groups."""
    if not edits.split and not edits.merge:
        return groups
    index = {a.id: i for i, a in enumerate(articles)}
    split = {index[r.id] for r in edits.split if r.id in index}
    out: list[list[int]] = []
    for g in groups:
        keep = [i for i in g if i not in split or len(g) == 1]
        if keep:
            out.append(keep)
        out.extend([i] for i in g if i in split and len(g) > 1)
    # merge: union every group that holds an article named in one merge entry
    for m in edits.merge:
        wanted = {index[i] for i in m.ids if i in index}
        hit = [g for g in out if wanted & set(g)]
        if len(hit) > 1:
            merged = sorted({i for g in hit for i in g})
            out = [g for g in out if not (wanted & set(g))] + [merged]
    return out


def apply_text(stories: list[Story], edits: Edits) -> list[Story]:
    """Drop hidden stories and replace headlines. Returns new Story objects; input unchanged."""
    hidden = [(r.id, r.url) for r in edits.hide]
    fixes = [(h.id, h.url, h) for h in edits.headlines]
    out = []
    for s in stories:
        if any(matches(s, rid, url) for rid, url in hidden):
            continue
        fix = next((h for rid, url, h in fixes if matches(s, rid, url)), None)
        if fix:
            s = s.model_copy(update={"headline": fix.headline, "rewritten": False,
                                     **({"description": fix.description} if fix.description is not None else {})})
        out.append(s)
    return out


def pinned_first(stories: list[Story], edits: Edits) -> list[Story]:
    """Pinned stories first, in the order of edits.yml; then the rest in their given order."""
    pins: list[Story] = []
    for ref in edits.pin:
        s = find(stories, ref)
        if s and s not in pins:
            pins.append(s)
    ids = {s.id for s in pins}
    return pins + [s for s in stories if s.id not in ids]


# ---------------------------------------------------------------- writing (tomopress edit)

HEADER = """\
# Editor overrides: step in where the algorithm is wrong. See docs/CONFIG.md, "Editing stories".
# Name a story by the address of any of its articles (copy the headline's link from the site).
# `tomopress edit` and the "Edit a story" issue form rewrite this file: keep notes in `note:`.
"""


def _dump_entry(section: str, e: BaseModel) -> Any:
    d = e.model_dump(exclude_defaults=True)
    if "until" in d:
        u = d["until"]
        d["until"] = u.date().isoformat() if u.time() == time.max else u.isoformat().replace("+00:00", "Z")
    order = ("url", "urls", "pattern", "headline", "description", "until", "note")
    d = {k: d[k] for k in order if k in d}
    if section == "merge":
        return d["urls"] if set(d) == {"urls"} else d
    if section in ("pin", "hide", "split") and set(d) == {"url"}:
        return d["url"]
    if section == "block" and set(d) == {"url"}:
        return d["url"]
    return d


def dump(edits: Edits) -> str:
    body = {k: [_dump_entry(k, e) for e in getattr(edits, k)] for k in SECTIONS if getattr(edits, k)}
    text = yaml.safe_dump(body, sort_keys=False, allow_unicode=True, default_flow_style=False, width=1000) if body else ""
    return HEADER + ("\n" + text if text else "")


def save(edits: Edits, p: Path | None = None) -> None:
    p = p or path()
    text = dump(edits)
    load_check = yaml.safe_load(text) or {}
    Edits(**load_check)  # never write a file the engine can't read
    tmp = p.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)


def _same(a: str, b: str) -> bool:
    return a == b or _ref_id(a) == _ref_id(b)


def _drop(entries: list, url: str) -> tuple[list, int]:
    kept = [e for e in entries if not _same(e.url, url)]
    return kept, len(entries) - len(kept)


def _until(hours: float | None) -> datetime | None:
    return (utcnow() + timedelta(hours=hours)).replace(microsecond=0) if hours else None


USAGE = """\
usage: tomopress edit <action> ...

  pin URL [--hours N]        put the story at the top (for N hours; default: until removed)
  unpin URL
  hide URL                   take the story off the site
  unhide URL
  headline URL TEXT [--description TEXT]
                             replace the story's headline (and description)
  unheadline URL             go back to the automatic headline
  merge URL URL [URL...]     show these articles as one story
  split URL                  take this article out of its story
  block URL | --pattern RE   drop an article (or every article matching RE) for good
  list                       show the edits and whether each still matches a story
  prune                      remove entries whose `until` has passed

URL is the address of any article in the story (the headline's link) or a story id.
"""


def _list(edits: Edits) -> int:
    from . import store

    stories = store.load_stories()
    now = utcnow()
    if edits.is_empty():
        print(f"{FILE}: no edits")
        return 0
    for section in SECTIONS:
        for e in getattr(edits, section):
            state = "" if e.active(now) else " (expired)"
            if section in ("pin", "hide", "headlines", "split"):
                s = find(stories, e)
                where = f"→ {s.headline}" if s else "→ no current story"
                print(f"{section:9} {e.url}{state}\n          {where}")
            elif section == "merge":
                print(f"{section:9} {', '.join(e.urls)}{state}")
            else:
                print(f"{section:9} {e.url or 'pattern: ' + e.pattern}{state}")
    return 0


def main(args: list[str]) -> int:
    argv = args[1:]
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0 if argv else 2
    action, rest = argv[0], argv[1:]
    p = argparse.ArgumentParser(prog=f"tomopress edit {action}", add_help=False)
    p.add_argument("refs", nargs="*")
    p.add_argument("--hours", type=float)
    p.add_argument("--description")
    p.add_argument("--pattern")
    p.add_argument("--note", default="")
    try:
        ns = p.parse_args(rest)
    except SystemExit:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        edits = load()
        if action == "list":
            return _list(edits)
        msg = _change(edits, action, ns)
    except (ValueError, ValidationError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if msg is None:
        print(USAGE, file=sys.stderr)
        return 2
    save(edits)
    print(msg)
    return 0


def _need(ns, n: int, action: str) -> list[str]:
    refs = ns.refs
    if len(refs) < n:
        raise ValueError(f"`{action}` needs {n} address{'es' if n > 1 else ''}")
    for r in refs[:n] if action != "headline" else refs[:1]:
        StoryRef(url=r)  # validates the address
    return refs


def _change(edits: Edits, action: str, ns) -> str | None:
    extra = {"note": ns.note} if ns.note else {}
    if action in ("pin", "hide", "split"):
        url = _need(ns, 1, action)[0]
        section = getattr(edits, action)
        section[:], _ = _drop(section, url)
        section.append(StoryRef(url=url, until=_until(ns.hours) if action == "pin" else None, **extra))
        if action == "hide":  # a hidden story can't also be pinned
            edits.pin, _ = _drop(edits.pin, url)
        return {"pin": "Pinned", "hide": "Hidden", "split": "Split off"}[action] + f": {url}"
    if action in ("unpin", "unhide", "unheadline"):
        url = _need(ns, 1, action)[0]
        name = {"unpin": "pin", "unhide": "hide", "unheadline": "headlines"}[action]
        kept, n = _drop(getattr(edits, name), url)
        setattr(edits, name, kept)
        return f"Removed {n} {name} entr{'y' if n == 1 else 'ies'} for {url}"
    if action == "headline":
        refs = _need(ns, 1, action)
        if len(refs) < 2:
            raise ValueError("`headline` needs the address and the new headline")
        url, text = refs[0], " ".join(refs[1:])
        edits.headlines, _ = _drop(edits.headlines, url)
        edits.headlines.append(Headline(url=url, headline=text, description=ns.description, **extra))
        return f"New headline for {url}: {text}"
    if action == "merge":
        urls = _need(ns, 2, action)
        for u in urls:
            StoryRef(url=u)
        edits.merge.append(Merge(urls=urls, **extra))
        return f"Merged {len(urls)} articles into one story"
    if action == "block":
        if ns.pattern:
            edits.block.append(Block(pattern=ns.pattern, **extra))
            return f"Blocked every article matching {ns.pattern!r}"
        url = _need(ns, 1, action)[0]
        if not any(b.url and _same(b.url, url) for b in edits.block):
            edits.block.append(Block(url=url, **extra))
        return f"Blocked {url}"
    if action == "prune":
        now = utcnow()
        before = sum(len(getattr(edits, k)) for k in SECTIONS)
        for k in SECTIONS:
            setattr(edits, k, [e for e in getattr(edits, k) if e.active(now)])
        after = sum(len(getattr(edits, k)) for k in SECTIONS)
        return f"Removed {before - after} expired entr{'y' if before - after == 1 else 'ies'}"
    return None
