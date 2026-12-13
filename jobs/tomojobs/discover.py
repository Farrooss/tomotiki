"""discover: find each candidate company's public job board automatically.

For every name in config/candidates.yml it tries the usual board names on every supported
system, keeps a board only when it clearly belongs to that company (the board's own name
matches, or its postings name the company), and writes the result to companies.yml.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from . import ats, net
from .config import Config
from .normalize import slugify, strip_tags

ORDER = ["greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee", "personio", "teamtailor",
         "breezy", "bamboohr", "lever_eu"]
STOP = {"games", "game", "studios", "studio", "entertainment", "interactive", "digital", "software",
        "the", "labs", "group", "inc", "ltd", "llc", "company", "developments", "publishing", "ai"}


def _key_words(name: str) -> list[str]:
    words = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", name)]
    core = [w for w in words if w not in STOP]
    return core or words


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


# Words a board's own name may add to the company's name and still be the same company.
EXTRA_OK = STOP | {"bv", "gmbh", "ab", "oy", "sa", "sas", "srl", "spa", "ag", "plc", "corp", "corporation",
                   "limited", "co", "kk", "pty", "aps", "as", "careers", "jobs", "hiring", "team", "official",
                   "usa", "us", "uk", "europe", "eu", "japan", "korea", "canada", "global", "and", "of",
                   "technologies", "technology", "tech", "media", "mobile", "online", "network", "worldwide",
                   "productions", "works", "world", "inc", "holdings", "international"}
GAMES_RE = re.compile(r"\b(games?|gaming|gamers?|players?|esports?|unreal|unity|console|playstation|xbox|"
                      r"nintendo|steam|mobile game|live ?ops|studio)\b", re.I)


def _words(s: str) -> list[str]:
    return [w.lower() for w in re.findall(r"[A-Za-z0-9]+", s or "")]


def _name_matches(name: str, board: str) -> bool:
    """The board's own name is this company: same core words, plus only legal or filler words."""
    n, b = _norm(name), _norm(board)
    if not b:
        return False
    if n == b:
        return True
    core = [w for w in _words(name) if w not in STOP] or _words(name)
    bw = _words(board)
    if not all(w in bw for w in core):
        return _norm(" ".join(core)) == b  # "RiotGames" style, written as one word
    extra = [w for w in bw if w not in core and w not in _words(name)]
    return all(w in EXTRA_OK for w in extra)


def _games_share(rows: list[dict]) -> float:
    sample = rows[:20]
    if not sample:
        return 0.0
    hits = 0
    for r in sample:
        text = (r.get("title") or "") + " " + (r.get("department") or "") + " " + \
            strip_tags(r.get("description_html") or "")[:8000]
        hits += bool(GAMES_RE.search(text))
    return hits / len(sample)


def _belongs(name: str, info: dict, rows: list[dict], slug: str, games_check: bool = True) -> tuple[bool, str]:
    board = info.get("name") or ""
    if board and _name_matches(name, board):
        why = f"board name '{board}'"
    elif board:
        return False, f"board name '{board}' is another company"
    else:
        core = [w for w in _words(name) if w not in STOP] or _words(name)
        pat = re.compile(r"\b" + r"\W*".join(map(re.escape, core)) + r"\b", re.I)
        hits = sum(1 for r in rows[:15] if pat.search(strip_tags(r.get("description_html") or "")[:6000]))
        if not (rows and hits >= max(1, min(3, len(rows) // 3))):
            return False, "postings don't name the company"
        why = f"{hits} postings name the company"
    if games_check:
        share = _games_share(rows)
        has_text = any(r.get("description_html") for r in rows[:20])
        if share < (0.3 if has_text else 0.1):
            return False, f"{why}, but only {share:.0%} of its jobs mention games"
    return True, why


def probe(cand: dict) -> list[dict]:
    name = cand["name"]
    slugs = list(dict.fromkeys(list(cand.get("try") or []) + ats.slug_variants(name)))
    found = []
    for system in ORDER:
        for slug in slugs:
            if system == "smartrecruiters" and not re.search(r"[A-Z]", slug) and slug not in (cand.get("try") or []):
                continue  # SmartRecruiters ids are usually CamelCase; skip lower-case guesses
            try:
                fn = ats.FETCHERS[system]
                if system == "smartrecruiters":
                    info, rows = ats.smartrecruiters(slug, details=False, max_jobs=100)
                elif system == "bamboohr":
                    info, rows = ats.bamboohr(slug, max_jobs=12)
                else:
                    info, rows = fn(slug)
            except (net.NotFound, net.Blocked):
                continue
            except Exception:
                continue
            if not rows:
                continue
            if system == "smartrecruiters":
                try:
                    info2, rows2 = ats.smartrecruiters(slug, details=True, max_jobs=5)
                    rows = rows2 or rows
                except Exception:
                    pass
            ok, why = _belongs(name, info, rows, slug, cand.get("games_check", True))
            found.append({"ats": system, "slug": slug, "jobs": len(rows), "ok": ok, "why": why})
            if ok:
                return found  # first confident board wins
    return found


def run(cfg: Config, write: bool = True, log=print, names: list[str] | None = None) -> dict:
    cands_path = cfg.root / "config" / "candidates.yml"
    cands = yaml.safe_load(cands_path.read_text()) or []
    uniq = {}
    for c in cands:
        uniq.setdefault(slugify(c["name"]), c)
    have = {c["id"] for c in cfg.companies}
    todo = [c for cid, c in uniq.items() if (names and c["name"] in names) or (not names and cid not in have)]
    log(f"discover: looking for {len(todo)} companies")
    net.RETRIES, net.TIMEOUT = 0, 15.0
    results = {}
    with ThreadPoolExecutor(max_workers=16) as pool:
        for cand, hits in zip(todo, pool.map(probe, todo)):
            results[cand["name"]] = hits
            good = [h for h in hits if h["ok"]]
            if good:
                h = good[0]
                log(f"  + {cand['name']}: {h['ats']}/{h['slug']} ({h['jobs']} jobs; {h['why']})")
            elif hits:
                log(f"  ? {cand['name']}: " + "; ".join(f"{h['ats']}/{h['slug']} {h['jobs']} jobs, {h['why']}" for h in hits))
            else:
                log(f"  - {cand['name']}: no public board found")
    if write:
        path = cfg.root / "config" / "companies.yml"
        existing = yaml.safe_load(path.read_text()) if path.exists() else []
        existing = existing or []
        ids = {slugify(c["name"]) for c in existing}
        for cand in todo:
            good = [h for h in results.get(cand["name"], []) if h["ok"]]
            if not good or slugify(cand["name"]) in ids:
                continue
            entry = {"name": cand["name"], "ats": good[0]["ats"], "slug": good[0]["slug"]}
            for k in ("tags", "hq", "site"):
                if cand.get(k):
                    entry[k] = cand[k]
            existing.append(entry)
        existing.sort(key=lambda c: c["name"].lower())
        header = ("# Companies whose public job boards are read on every update. Written by\n"
                  "# `tomojobs discover` from candidates.yml; edit freely (disabled: true pauses one).\n")
        body = "\n".join("- " + yaml.safe_dump(e, default_flow_style=True, sort_keys=False, allow_unicode=True).strip()
                         for e in existing)
        path.write_text(header + body + "\n")
        log(f"discover: companies.yml now lists {len(existing)} companies")
    return results
