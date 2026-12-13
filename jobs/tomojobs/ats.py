"""Collectors for public company job boards (applicant tracking systems).

Each one reads a board's official public endpoint, the one the company's own careers page uses,
and returns raw postings in one shape:

    {ext_id, title, url, apply_url, locations: [str], workplace: remote|hybrid|onsite|None,
     department, employment, posted (ISO or None), description_html, salary: dict|None}

All of these endpoints are published for anyone to read and embed. We only read listings,
always link to the original posting, and never apply or post on anyone's behalf.
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import quote

from . import net


def _iso_ms(ms) -> str | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return None


def _clean(s) -> str:
    return " ".join(str(s or "").split())


# --- Greenhouse ---------------------------------------------------------------------------
# https://developers.greenhouse.io/job-board.html (public, no key)

def greenhouse(token: str) -> tuple[dict, list[dict]]:
    base = f"https://boards-api.greenhouse.io/v1/boards/{quote(token)}"
    info = {}
    try:
        b = net.get_json(base)
        info = {"name": _clean(b.get("name")), "about": b.get("content") or ""}
    except net.NotFound:
        raise
    except Exception:
        pass
    data = net.get_json(base + "/jobs?content=true")
    out = []
    for j in data.get("jobs", []):
        locs = [_clean((j.get("location") or {}).get("name"))]
        for o in j.get("offices") or []:
            loc = _clean(o.get("location") or o.get("name"))
            if loc and loc not in locs:
                locs.append(loc)
        meta = {(_clean(m.get("name"))).lower(): m.get("value") for m in j.get("metadata") or [] if m}
        employment = None
        for k, v in meta.items():
            if isinstance(v, str) and ("employment" in k or "job type" in k or "time type" in k):
                employment = v
        out.append({
            "ext_id": str(j.get("id")),
            "title": _clean(j.get("title")),
            "url": j.get("absolute_url"),
            "apply_url": j.get("absolute_url"),
            "locations": [l for l in locs if l],
            "workplace": None,
            "department": _clean(((j.get("departments") or [{}])[0] or {}).get("name")),
            "employment": employment,
            "posted": j.get("first_published") or j.get("updated_at"),
            "description_html": html.unescape(j.get("content") or ""),
            "salary": None,
        })
    return info, out


# --- Lever --------------------------------------------------------------------------------
# https://github.com/lever/postings-api (public, no key)

def lever(site: str, eu: bool = False) -> tuple[dict, list[dict]]:
    host = "api.eu.lever.co" if eu else "api.lever.co"
    data = net.get_json(f"https://{host}/v0/postings/{quote(site)}?mode=json")
    if isinstance(data, dict):  # {"ok": false, "error": "Document not found"}
        raise net.NotFound(site)
    out = []
    for j in data:
        cat = j.get("categories") or {}
        locs = [_clean(l) for l in (cat.get("allLocations") or [cat.get("location")]) if l]
        parts = [j.get("openingPlain") and f"<p>{html.escape(j['openingPlain'])}</p>", j.get("description")]
        for lst in j.get("lists") or []:
            parts.append(f"<h3>{html.escape(lst.get('text') or '')}</h3><ul>{lst.get('content') or ''}</ul>")
        parts.append(j.get("additional"))
        sal = j.get("salaryRange") or None
        salary = None
        if sal and (sal.get("min") or sal.get("max")):
            salary = {"min": sal.get("min"), "max": sal.get("max"), "currency": sal.get("currency"),
                      "interval": sal.get("interval")}
        wt = (j.get("workplaceType") or "").lower()
        out.append({
            "ext_id": j.get("id"),
            "title": _clean(j.get("text")),
            "url": j.get("hostedUrl"),
            "apply_url": j.get("applyUrl") or j.get("hostedUrl"),
            "locations": locs,
            "workplace": {"remote": "remote", "hybrid": "hybrid", "on-site": "onsite", "onsite": "onsite"}.get(wt),
            "department": _clean(cat.get("department") or cat.get("team")),
            "employment": cat.get("commitment"),
            "posted": _iso_ms(j.get("createdAt")),
            "description_html": "".join(p for p in parts if p),
            "salary": salary,
        })
    return {}, out


# --- Ashby --------------------------------------------------------------------------------
# https://developers.ashbyhq.com/docs/public-job-posting-api (public, no key)

def ashby(name: str) -> tuple[dict, list[dict]]:
    data = net.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{quote(name)}?includeCompensation=true")
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        locs = [_clean(j.get("location"))] + [_clean((s or {}).get("location")) for s in j.get("secondaryLocations") or []]
        salary = None
        for comp in ((j.get("compensation") or {}).get("summaryComponents") or []):
            if (comp.get("compensationType") or "").lower() == "salary" and (comp.get("minValue") or comp.get("maxValue")):
                salary = {"min": comp.get("minValue"), "max": comp.get("maxValue"),
                          "currency": comp.get("currencyCode"), "interval": comp.get("interval")}
                break
        wt = (j.get("workplaceType") or "").lower()
        workplace = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite", "on-site": "onsite"}.get(wt)
        if workplace is None and j.get("isRemote"):
            workplace = "remote"
        out.append({
            "ext_id": j.get("id"),
            "title": _clean(j.get("title")),
            "url": j.get("jobUrl"),
            "apply_url": j.get("applyUrl") or j.get("jobUrl"),
            "locations": [l for l in locs if l],
            "workplace": workplace,
            "department": _clean(j.get("department") or j.get("team")),
            "employment": j.get("employmentType"),
            "posted": j.get("publishedAt"),
            "description_html": j.get("descriptionHtml") or "",
            "salary": salary,
        })
    return {}, out


# --- Workable -----------------------------------------------------------------------------
# The public widget API behind every apply.workable.com careers page (no key).

def workable(account: str) -> tuple[dict, list[dict]]:
    data = net.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{quote(account)}?details=true")
    out = []
    for j in data.get("jobs", []):
        locs = []
        for l in j.get("locations") or []:
            s = ", ".join(x for x in (_clean(l.get("city")), _clean(l.get("region")), _clean(l.get("country"))) if x)
            if s and s not in locs:
                locs.append(s)
        if not locs:
            s = ", ".join(x for x in (_clean(j.get("city")), _clean(j.get("state")), _clean(j.get("country"))) if x)
            if s:
                locs.append(s)
        workplace = "remote" if j.get("telecommuting") else None
        wt = (j.get("workplace") or "").lower()
        if wt in ("remote", "hybrid", "on_site", "onsite"):
            workplace = {"on_site": "onsite"}.get(wt, wt)
        out.append({
            "ext_id": j.get("shortcode") or j.get("code"),
            "title": _clean(j.get("title")),
            "url": j.get("url") or j.get("shortlink"),
            "apply_url": j.get("application_url") or j.get("url"),
            "locations": locs,
            "workplace": workplace,
            "department": _clean(j.get("department")),
            "employment": j.get("employment_type"),
            "posted": j.get("published_on") or j.get("created_at"),
            "description_html": j.get("description") or "",
            "salary": None,
        })
    return {"name": _clean(data.get("name"))}, out


# --- SmartRecruiters ----------------------------------------------------------------------
# https://developers.smartrecruiters.com/docs/posting-api (public, no key)

def smartrecruiters(company: str, details: bool = True, max_jobs: int = 400) -> tuple[dict, list[dict]]:
    base = f"https://api.smartrecruiters.com/v1/companies/{quote(company)}/postings"
    rows, offset = [], 0
    while True:
        page = net.get_json(f"{base}?limit=100&offset={offset}")
        content = page.get("content") or []
        rows += content
        offset += len(content)
        if not content or offset >= int(page.get("totalFound") or 0) or offset >= max_jobs:
            break
    if not rows:
        return {}, []
    name = _clean(((rows[0].get("company") or {}).get("name")))
    out = []
    for j in rows:
        loc = j.get("location") or {}
        s = _clean(loc.get("fullLocation")) or ", ".join(
            x for x in (_clean(loc.get("city")), _clean(loc.get("region")), _clean(loc.get("country"))) if x)
        workplace = "remote" if loc.get("remote") else ("hybrid" if loc.get("hybrid") else None)
        desc = ""
        if details:
            try:
                d = net.get_json(f"{base}/{quote(str(j.get('id')))}")
                secs = ((d.get("jobAd") or {}).get("sections") or {})
                for key in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"):
                    sec = secs.get(key) or {}
                    if sec.get("text"):
                        desc += f"<h3>{html.escape(sec.get('title') or '')}</h3>{sec['text']}"
            except Exception:
                pass
        url = f"https://jobs.smartrecruiters.com/{quote(company)}/{quote(str(j.get('id')))}"
        out.append({
            "ext_id": str(j.get("id")),
            "title": _clean(j.get("name")),
            "url": url,
            "apply_url": url,
            "locations": [s] if s else [],
            "workplace": workplace,
            "department": _clean((j.get("department") or {}).get("label") or (j.get("function") or {}).get("label")),
            "employment": (j.get("typeOfEmployment") or {}).get("label"),
            "posted": j.get("releasedDate"),
            "description_html": desc,
            "salary": None,
            "experience": (j.get("experienceLevel") or {}).get("label"),
        })
    return {"name": name}, out


# --- Recruitee ----------------------------------------------------------------------------
# https://docs.recruitee.com/reference/offers (public careers-site API, no key)

def recruitee(company: str) -> tuple[dict, list[dict]]:
    data = net.get_json(f"https://{quote(company)}.recruitee.com/api/offers/")
    out = []
    for j in data.get("offers", []):
        locs = [_clean(l.get("name") or ", ".join(x for x in (l.get("city"), l.get("country")) if x))
                for l in j.get("locations") or []] or [_clean(j.get("location"))]
        workplace = "remote" if j.get("remote") else ("hybrid" if j.get("hybrid") else ("onsite" if j.get("on_site") else None))
        sal = j.get("salary") or {}
        salary = None
        if sal.get("min") or sal.get("max"):
            salary = {"min": sal.get("min"), "max": sal.get("max"), "currency": sal.get("currency"),
                      "interval": sal.get("period")}
        out.append({
            "ext_id": str(j.get("id")),
            "title": _clean(j.get("title")),
            "url": j.get("careers_url"),
            "apply_url": j.get("careers_apply_url") or j.get("careers_url"),
            "locations": [l for l in locs if l],
            "workplace": workplace,
            "department": _clean(j.get("department")),
            "employment": j.get("employment_type_code"),
            "posted": j.get("published_at") or j.get("created_at"),
            "description_html": (j.get("description") or "") + (j.get("requirements") or ""),
            "salary": salary,
        })
    return {"name": _clean(data.get("offers", [{}])[0].get("company_name")) if data.get("offers") else ""}, out


# --- Personio -----------------------------------------------------------------------------
# The public XML feed every Personio careers page publishes (https://<company>.jobs.personio.de/xml).

def personio(company: str, tld: str = "de") -> tuple[dict, list[dict]]:
    body = net.get(f"https://{quote(company)}.jobs.personio.{tld}/xml?language=en")
    root = ET.fromstring(body)
    out = []
    for p in root.findall("position"):
        def t(tag):
            el = p.find(tag)
            return _clean(el.text if el is not None else "")
        desc = ""
        for d in p.findall("jobDescriptions/jobDescription"):
            name = d.find("name")
            val = d.find("value")
            desc += f"<h3>{html.escape(name.text or '') if name is not None else ''}</h3>{(val.text or '') if val is not None else ''}"
        pid = t("id")
        url = f"https://{company}.jobs.personio.{tld}/job/{pid}"
        offices = [t("office")] + [_clean(o.text) for o in p.findall("additionalOffices/office") if o.text]
        out.append({
            "ext_id": pid,
            "title": t("name"),
            "url": url,
            "apply_url": url,
            "locations": [o for o in offices if o],
            "workplace": None,
            "department": t("department"),
            "employment": t("schedule") or t("employmentType"),
            "posted": t("createdAt") or None,
            "description_html": desc,
            "salary": None,
            "experience": t("seniority"),
        })
    return {}, out


# --- Teamtailor ---------------------------------------------------------------------------
# The public RSS feed of a Teamtailor careers site (https://<company>.teamtailor.com/jobs.rss).

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def teamtailor(company: str) -> tuple[dict, list[dict]]:
    body = net.get(f"https://{quote(company)}.teamtailor.com/jobs.rss")
    root = ET.fromstring(body)
    channel = root.find("channel")
    name = _clean(channel.findtext("title")) if channel is not None else ""
    out = []
    for item in root.iter("item"):
        f = {}
        locs = []
        for el in item.iter():
            tag = _local(el.tag)
            if tag == "location":
                parts = {(_local(x.tag)): _clean(x.text) for x in el}
                city, country = parts.get("city"), parts.get("country")
                label = ", ".join(x for x in (city, country) if x) or parts.get("name") or _clean(el.text)
                if label and label not in locs:
                    locs.append(label)
            elif tag not in f and el.text:
                f[tag] = el.text
        link = _clean(f.get("link"))
        if not link:
            continue
        remote = (f.get("remotestatus") or "").lower()
        out.append({
            "ext_id": _clean(f.get("guid")) or link,
            "title": _clean(f.get("title")),
            "url": link,
            "apply_url": link,
            "locations": locs,
            "workplace": {"fully": "remote", "remote": "remote", "hybrid": "hybrid", "none": "onsite"}.get(remote),
            "department": _clean(f.get("department")),
            "employment": _clean(f.get("employmenttype") or f.get("type")),
            "posted": _clean(f.get("pubdate")) or None,
            "description_html": f.get("description") or "",
            "salary": None,
        })
    return {"name": re.sub(r"\s*[-|–]\s*(jobs|careers).*$", "", name, flags=re.I)}, out


# --- Breezy HR ----------------------------------------------------------------------------
# The JSON list every Breezy careers page publishes (https://<company>.breezy.hr/json).

def breezy(company: str) -> tuple[dict, list[dict]]:
    data = net.get_json(f"https://{quote(company)}.breezy.hr/json")
    out, name = [], ""
    for j in data if isinstance(data, list) else []:
        loc = j.get("location") or {}
        country = (loc.get("country") or {}).get("name") if isinstance(loc.get("country"), dict) else loc.get("country")
        label = _clean(loc.get("name")) or ", ".join(x for x in (loc.get("city"), country) if x)
        name = name or _clean((j.get("company") or {}).get("name"))
        typ = j.get("type") or {}
        out.append({
            "ext_id": str(j.get("id") or j.get("friendly_id")),
            "title": _clean(j.get("name")),
            "url": j.get("url"),
            "apply_url": j.get("url"),
            "locations": [label] if label else [],
            "workplace": "remote" if loc.get("is_remote") else None,
            "department": _clean(j.get("department")),
            "employment": _clean(typ.get("name") if isinstance(typ, dict) else typ),
            "posted": j.get("published_date"),
            "description_html": "",
            "salary": None,
            "salary_text": _clean(j.get("salary")),
        })
    return {"name": name}, out


# --- BambooHR -----------------------------------------------------------------------------
# The JSON a BambooHR careers page loads (https://<company>.bamboohr.com/careers/list), plus each
# job's own detail for the description.

def bamboohr(company: str, max_jobs: int = 150) -> tuple[dict, list[dict]]:
    base = f"https://{quote(company)}.bamboohr.com/careers"
    data = net.get_json(f"{base}/list")
    out = []
    for j in (data.get("result") or [])[:max_jobs]:
        jid = str(j.get("id"))
        loc = j.get("atsLocation") or j.get("location") or {}
        label = ", ".join(x for x in (loc.get("city"), loc.get("state") or loc.get("province"), loc.get("country")) if x)
        desc, posted, comp = "", None, None
        try:
            d = (net.get_json(f"{base}/{quote(jid)}/detail").get("result") or {}).get("jobOpening") or {}
            desc, posted, comp = d.get("description") or "", d.get("datePosted"), d.get("compensation")
        except Exception:
            pass
        url = f"{base}/{jid}"
        lt = str(j.get("locationType") or "")
        out.append({
            "ext_id": jid,
            "title": _clean(j.get("jobOpeningName")),
            "url": url,
            "apply_url": url,
            "locations": [label] if label else [],
            "workplace": "remote" if (j.get("isRemote") or lt == "1") else ("hybrid" if lt == "2" else None),
            "department": _clean(j.get("departmentLabel")),
            "employment": _clean(j.get("employmentStatusLabel")),
            "posted": posted,
            "description_html": desc,
            "salary": None,
            "salary_text": _clean(comp) if isinstance(comp, str) else "",
        })
    return {}, out


FETCHERS = {
    "greenhouse": greenhouse,
    "lever": lever,
    "lever_eu": lambda s: lever(s, eu=True),
    "ashby": ashby,
    "workable": workable,
    "smartrecruiters": smartrecruiters,
    "recruitee": recruitee,
    "personio": personio,
    "teamtailor": teamtailor,
    "breezy": breezy,
    "bamboohr": bamboohr,
}

# Where the board itself lives, for "see all jobs at X" links.
BOARD_URL = {
    "greenhouse": "https://job-boards.greenhouse.io/{slug}",
    "lever": "https://jobs.lever.co/{slug}",
    "lever_eu": "https://jobs.eu.lever.co/{slug}",
    "ashby": "https://jobs.ashbyhq.com/{slug}",
    "workable": "https://apply.workable.com/{slug}/",
    "smartrecruiters": "https://careers.smartrecruiters.com/{slug}",
    "recruitee": "https://{slug}.recruitee.com/",
    "personio": "https://{slug}.jobs.personio.de/",
    "teamtailor": "https://{slug}.teamtailor.com/jobs",
    "breezy": "https://{slug}.breezy.hr/",
    "bamboohr": "https://{slug}.bamboohr.com/careers",
}


def slug_variants(name: str) -> list[str]:
    """Board names companies usually pick: riotgames, riot-games, riot, RiotGames."""
    words = re.findall(r"[A-Za-z0-9]+", name.replace("&", " and "))
    if not words:
        return []
    low = [w.lower() for w in words]
    out = ["".join(low), "-".join(low)]
    trimmed = [w for w in low if w not in ("games", "game", "studios", "studio", "entertainment",
                                           "interactive", "digital", "inc", "ltd", "the")]
    if trimmed and trimmed != low:
        out += ["".join(trimmed), "-".join(trimmed)]
    out.append("".join(w[:1].upper() + w[1:] for w in words))
    seen, res = set(), []
    for s in out:
        if s and s not in seen:
            seen.add(s)
            res.append(s)
    return res
