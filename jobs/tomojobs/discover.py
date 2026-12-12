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

ORDER = ["greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee", "personio", "lever_eu"]
STOP = {"games", "game", "studios", "studio", "entertainment", "interactive", "digital", "software",
        "the", "labs", "group", "inc", "ltd", "llc", "company", "developments", "publishing", "ai"}


def _key_words(name: str) -> list[str]:
    words = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", name)]
    core = [w for w in words if w not in STOP]
    return core or words


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _belongs(name: str, info: dict, rows: list[dict], slug: str) -> tuple[bool, str]:
    board = info.get("name") or ""
    n, b = _norm(name), _norm(board)
    if b and (n in b or b in n or _norm(" ".join(_key_words(name))) in b):
        return True, f"board name '{board}'"
    if b:
        return False, f"board name '{board}' is another company"
    core = " ".join(_key_words(name))
    pat = re.compile(r"\b" + r"\W*".join(map(re.escape, core.split())) + r"\b", re.I)
    hits = sum(1 for r in rows[:15] if pat.search(strip_tags(r.get("description_html") or "")[:6000]))
    if rows and hits >= max(1, min(3, len(rows) // 3)):
        return True, f"{hits} postings name the company"
    return False, "postings don't name the company"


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
                info, rows = (ats.smartrecruiters(slug, details=False, max_jobs=100)
                              if system == "smartrecruiters" else fn(slug))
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
            ok, why = _belongs(name, info, rows, slug)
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
    results = {}
    with ThreadPoolExecutor(max_workers=10) as pool:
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
