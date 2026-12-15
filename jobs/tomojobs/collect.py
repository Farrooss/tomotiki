"""collect: read every company's public job board, label each posting and remember when it was
first seen. Writes .cache/jobs.json (everything the build needs) and data/state.json (the small,
committed memory: first-seen dates, stable addresses and recently closed jobs)."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import ats, geo, net, normalize as nz
from .config import Config

CLOSED_KEEP_DAYS = 14
STALE_CACHE_DAYS = 3


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _load(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def fetch_company(c: dict) -> tuple[dict, dict, list[dict], str | None]:
    fn = ats.FETCHERS.get(c["ats"])
    if fn is None:
        return c, {}, [], f"unknown ats {c['ats']}"
    try:
        info, rows = fn(c["slug"])
        return c, info, rows, None
    except net.Blocked:
        return c, {}, [], "robots.txt forbids this board for our crawler (skipped)"
    except net.NotFound:
        return c, {}, [], "board not found (404)"
    except Exception as e:  # network or format problem
        return c, {}, [], f"{type(e).__name__}: {e}"[:200]


def label(raw: dict, c: dict, cfg: Config) -> dict:
    title = raw["title"]
    text = nz.strip_tags(raw.get("description_html") or "")
    locs = []
    for l in raw.get("locations") or []:
        l = nz.clean_location(l)
        if l and c["name"].lower() in l.lower():
            continue  # some boards put the company's own name where the city goes
        if l and l.lower() not in (x.lower() for x in locs):
            locs.append(l)
    locs = locs or ([c["hq"]] if c.get("hq") else [])
    countries, regions, city = [], [], None
    for l in locs:
        p = geo.parse_location(l)
        for x in p["countries"]:
            if x not in countries:
                countries.append(x)
        for x in p["regions"]:
            if x not in regions:
                regions.append(x)
        city = city or p["city"]
    wp = nz.workplace(raw.get("workplace"), locs, text)
    cat = nz.category(title, raw.get("department") or "", cfg.categories)
    salary = (nz.norm_salary(raw.get("salary")) or nz.parse_salary_text(raw.get("salary_text") or "")
              or nz.parse_salary_text(text))
    if salary and not raw.get("salary"):
        salary["from"] = "text"
    posted = nz.parse_date(raw.get("posted"))
    loc_label = locs[0] if locs else ("Remote" if wp == "remote" else "")
    if len(locs) > 1:
        loc_label += f" +{len(locs) - 1}"
    return {
        "key": f"{c['ats']}:{c['slug']}:{raw['ext_id']}",
        "company": c["name"],
        "company_slug": c["id"],
        "company_tags": c.get("tags") or [],
        "title": title,
        "url": raw.get("url"),
        "apply_url": raw.get("apply_url") or raw.get("url"),
        "locations": locs,
        "location_label": loc_label,
        "countries": countries,
        "regions": regions,
        "city": city,
        "workplace": wp,
        "category": cat,
        "seniority": nz.seniority(title, raw.get("experience")),
        "type": nz.job_type(raw.get("employment"), title),
        "department": raw.get("department") or "",
        "posted": posted.isoformat() if posted else None,
        "salary": salary,
        "salary_label": nz.salary_label(salary),
        "tags": nz.tags(title, text, cfg.tags, cat, raw.get("department") or ""),
        "excerpt": nz.excerpt(text),
        "description_html": nz.sanitize_html(raw.get("description_html") or ""),
        "source": c["ats"],
    }


_PAY_LINE = re.compile(r"\b(pay|salary|salaries|compensation|wage|base|bonus|equity|range|benefits?)\b|[$£€¥]", re.I)


def _words(j: dict) -> set[str]:
    """The posting's words without its pay lines, numbers and own city names, so the copies a
    company posts for each city (each with its own pay and "based in ...") look alike."""
    t = nz.strip_tags(j.get("description_html") or "") or j.get("excerpt") or ""
    t = "\n".join(line for line in t.lower().splitlines() if not _PAY_LINE.search(line))
    for loc in j.get("locations") or []:
        for part in re.split(r"[,\-–/()]", loc.lower()):
            part = part.strip()
            if len(part) > 2:
                t = t.replace(part, " ")
    return set(re.findall(r"[^\W\d_]{2,}", t))


SAME_TEXT = 0.85  # share of words two postings have in common to count as one job


def _alike(a: set[str], b: set[str]) -> bool:
    if not a and not b:
        return True
    return len(a & b) / max(1, len(a | b)) >= SAME_TEXT


def merge_locations(jobs: list[dict]) -> list[dict]:
    """One listing for a job that a company posts once per city: same company, same title and
    the same text. The kept listing gets every location; the others' keys go in also_keys."""
    groups: dict[tuple, list[list]] = {}  # (company, title) -> [[words, job, job...], ...]
    order: list[list] = []
    for j in jobs:
        key = (j["company_slug"], " ".join(j["title"].lower().split()))
        w = _words(j)
        for g in groups.setdefault(key, []):
            if _alike(g[0], w):
                g.append(j)
                break
        else:
            g = [w, j]
            groups[key].append(g)
            order.append(g)
    out = []
    for g in order:
        g = g[1:]
        if len(g) == 1:
            out.append(g[0])
            continue
        # Keep the one that names the most places, then one that shows pay (pay stays with the
        # posting that gave it), then the lowest key, so the choice is stable.
        g.sort(key=lambda x: (-len(x["locations"]), not x.get("salary"), x["key"]))
        keep = dict(g[0])
        for field in ("locations", "countries", "regions"):
            merged = list(keep[field])
            for x in g[1:]:
                merged += [v for v in x[field] if v not in merged]
            keep[field] = merged
        dates = [x["posted"] for x in g if x.get("posted")]
        keep["posted"] = max(dates) if dates else keep.get("posted")
        locs = keep["locations"]
        keep["location_label"] = (locs[0] + (f" +{len(locs) - 1}" if len(locs) > 1 else "")) if locs else keep["location_label"]
        keep["also_keys"] = [x["key"] for x in g[1:]]
        out.append(keep)
    return out


def run(cfg: Config, only: list[str] | None = None, log=print) -> dict:
    t0 = now_utc()
    state = _load(cfg.data / "state.json", {"jobs": {}, "runs": []})
    cache = _load(cfg.cache / "jobs.json", {"jobs": [], "companies": {}})
    cached_by_company: dict[str, list[dict]] = {}
    for j in cache.get("jobs", []):
        cached_by_company.setdefault(j["company_slug"], []).append(j)

    companies = [c for c in cfg.companies if not c.get("disabled") and (not only or c["id"] in only)]
    jobs: list[dict] = []
    report: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=12) as pool:
        futs = [pool.submit(fetch_company, c) for c in companies]
        for f in as_completed(futs):
            c, info, rows, err = f.result()
            if err:
                stale = cached_by_company.get(c["id"], [])
                fresh_enough = [j for j in stale if j.get("_fetched") and
                                datetime.fromisoformat(j["_fetched"]) > t0 - timedelta(days=STALE_CACHE_DAYS)]
                jobs += fresh_enough
                report[c["id"]] = {"name": c["name"], "ats": c["ats"], "jobs": len(fresh_enough), "error": err,
                                   "kept_from_cache": bool(fresh_enough)}
                continue
            n = 0
            for raw in rows:
                if not raw.get("title") or not raw.get("url") or not raw.get("ext_id"):
                    continue
                j = label(raw, c, cfg)
                j["_fetched"] = t0.isoformat()
                jobs.append(j)
                n += 1
            report[c["id"]] = {"name": c["name"], "ats": c["ats"], "jobs": n, "error": None,
                               "board_name": info.get("name") or ""}

    # Drop exact duplicates (same company, title and location), keep the first seen.
    seen, unique = set(), []
    for j in sorted(jobs, key=lambda j: (j["posted"] or "9999", j["key"])):
        sig = (j["company_slug"], j["title"].lower(), j["location_label"].lower())
        if sig in seen:
            continue
        seen.add(sig)
        unique.append(j)
    jobs = merge_locations(unique)

    # Stable addresses and first-seen dates from the committed state.
    st = state.setdefault("jobs", {})
    live_keys = set()
    for j in jobs:
        s = st.get(j["key"])
        if s is None:
            slug = f"{nz.slugify(j['title'], 50)}-{nz.slugify(j['company'], 24)}-{nz.short_hash(j['key'])}"
            s = st[j["key"]] = {"slug": slug, "first_seen": t0.isoformat()}
        s.update({"last_seen": t0.date().isoformat(), "title": j["title"], "company": j["company"],
                  "company_slug": j["company_slug"], "category": j["category"], "closed": None})
        s.pop("merged_into", None)
        s.pop("too_old", None)
        j["slug"] = s["slug"]
        j["first_seen"] = s["first_seen"]
        # A posting dated in the future or long before we first saw it keeps its own date; a
        # missing date becomes the day we first saw it.
        j["posted"] = j["posted"] or s["first_seen"]
        live_keys.add(j["key"])
        # The same job posted once per city is shown once; its other postings point to it.
        for k in j.get("also_keys", []):
            a = st.setdefault(k, {"slug": f"{nz.slugify(j['title'], 50)}-{nz.slugify(j['company'], 24)}-{nz.short_hash(k)}",
                                  "first_seen": t0.isoformat()})
            a.update({"last_seen": t0.date().isoformat(), "title": j["title"], "company": j["company"],
                      "company_slug": j["company_slug"], "category": j["category"], "closed": None,
                      "merged_into": j["slug"]})
            live_keys.add(k)

    # Close jobs that vanished from a board we read successfully; forget them after two weeks.
    ok_companies = {cid for cid, r in report.items() if not r["error"]}
    for key, s in list(st.items()):
        if key in live_keys:
            continue
        if s.get("company_slug") in ok_companies and not s.get("closed"):
            s["closed"] = t0.isoformat()
        closed = s.get("closed")
        if closed and datetime.fromisoformat(closed) < t0 - timedelta(days=CLOSED_KEEP_DAYS):
            del st[key]
        elif not closed and s.get("last_seen", "") < (t0 - timedelta(days=CLOSED_KEEP_DAYS)).date().isoformat():
            del st[key]  # its company stopped answering long ago

    max_age = cfg.site.get("max_age_days", 365)
    cutoff = (t0 - timedelta(days=max_age)).isoformat()
    kept = []
    for j in jobs:
        s = st.get(j["key"], {})
        if (j["posted"] or "") >= cutoff:
            s.pop("too_old", None)
            kept.append(j)
        else:
            # Still on the company's board, but posted too long ago for this one. Its page says so
            # and links to the original, so an old link doesn't land on "not found".
            s.update({"too_old": (j["posted"] or "")[:10], "url": j["url"]})
    jobs = kept

    runs = state.setdefault("runs", [])
    runs.append({"at": t0.isoformat(), "jobs": len(jobs), "companies_ok": len(ok_companies),
                 "companies_failed": len(report) - len(ok_companies)})
    state["runs"] = runs[-60:]
    state["updated"] = t0.isoformat()

    cfg.cache.mkdir(parents=True, exist_ok=True)
    cfg.data.mkdir(parents=True, exist_ok=True)
    (cfg.cache / "jobs.json").write_text(json.dumps({"updated": t0.isoformat(), "jobs": jobs}, ensure_ascii=False))
    (cfg.data / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=0, sort_keys=True))
    (cfg.data / "report.json").write_text(json.dumps(dict(sorted(report.items())), ensure_ascii=False, indent=1))
    failed = {k: v for k, v in report.items() if v["error"]}
    log(f"collect: {len(jobs)} jobs from {len(ok_companies)} companies; {len(failed)} boards failed")
    for k, v in sorted(failed.items()):
        log(f"  ! {v['name']} ({v['ats']}): {v['error']}")
    return report
