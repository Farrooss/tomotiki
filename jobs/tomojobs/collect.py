"""collect: read every company's public job board, label each posting and remember when it was
first seen. Writes .cache/jobs.json (everything the build needs) and data/state.json (the small,
committed memory: first-seen dates, stable addresses and recently closed jobs)."""
from __future__ import annotations

import json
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
    locs = [l for l in raw.get("locations") or [] if l] or ([c["hq"]] if c.get("hq") else [])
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
        "category": nz.category(title, raw.get("department") or "", cfg.categories),
        "seniority": nz.seniority(title, raw.get("experience")),
        "type": nz.job_type(raw.get("employment"), title),
        "department": raw.get("department") or "",
        "posted": posted.isoformat() if posted else None,
        "salary": salary,
        "salary_label": nz.salary_label(salary),
        "tags": nz.tags(title, text, cfg.tags),
        "excerpt": nz.excerpt(text),
        "description_html": nz.sanitize_html(raw.get("description_html") or ""),
        "source": c["ats"],
    }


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
    jobs = unique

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
        j["slug"] = s["slug"]
        j["first_seen"] = s["first_seen"]
        # A posting dated in the future or long before we first saw it keeps its own date; a
        # missing date becomes the day we first saw it.
        j["posted"] = j["posted"] or s["first_seen"]
        live_keys.add(j["key"])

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
    jobs = [j for j in jobs if (j["posted"] or "") >= cutoff]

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
