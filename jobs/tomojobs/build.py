"""build: turn the last collection into a static site in site/.

Pages: home (search and filters), one page per job (with JobPosting data for Google's job search),
companies, categories, countries, remote, salaries, alerts (RSS), saved jobs, about, stats,
sister sites, RSS feeds, sitemap. Everything is plain HTML; the filters are a small script that
reads index.json, and every page works without it.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import ats, geo, logos, normalize as nz
from .config import Config

# Rough exchange rates, used only to sort "highest pay first" across currencies. Labels always
# show the employer's own currency.
TO_USD = {"USD": 1, "CAD": 0.73, "GBP": 1.27, "EUR": 1.08, "AUD": 0.66, "NZD": 0.6, "SEK": 0.095, "NOK": 0.093,
          "DKK": 0.145, "CHF": 1.13, "PLN": 0.25, "JPY": 0.0067, "INR": 0.012, "SGD": 0.74, "BRL": 0.18,
          "MXN": 0.055, "CZK": 0.043, "KRW": 0.00073, "HKD": 0.128}

WORKPLACE_LABEL = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site"}


def _ago(iso: str | None, now: datetime) -> str:
    d = nz.parse_date(iso)
    if not d:
        return ""
    s = (now - d).total_seconds()
    if s < 3600:
        return "just now"
    if s < 86400:
        h = int(s // 3600)
        return f"{h} hour{'s' if h != 1 else ''} ago"
    days = int(s // 86400)
    if days < 30:
        return f"{days} day{'s' if days != 1 else ''} ago"
    months = days // 30
    if months < 12:
        return f"{months} month{'s' if months != 1 else ''} ago"
    return "over a year ago"


def _initials(name: str) -> str:
    w = re.findall(r"[A-Za-z0-9]+", name)
    if not w:
        return "?"
    return (w[0][0] + (w[1][0] if len(w) > 1 else (w[0][1] if len(w[0]) > 1 else ""))).upper()


def _hue(name: str) -> int:
    h = 0  # same formula as app.js, so a company keeps its colour when the list is redrawn
    for ch in name:
        h = (h * 31 + ord(ch)) % 360
    return h


def _rfc822(iso: str | None) -> str:
    return format_datetime(nz.parse_date(iso) or datetime.now(timezone.utc))


def jsonld(j: dict, base: str, company: dict | None, now: datetime) -> dict | None:
    """schema.org JobPosting, the format Google's job search reads."""
    posted = nz.parse_date(j["posted"]) or now
    data = {
        "@context": "https://schema.org/",
        "@type": "JobPosting",
        "title": j["title"],
        "description": j["description_html"] or f"<p>{j['excerpt']}</p>",
        "datePosted": posted.date().isoformat(),
        "validThrough": (now + timedelta(days=30)).isoformat(),
        "employmentType": {"Full-time": "FULL_TIME", "Part-time": "PART_TIME", "Contract": "CONTRACTOR",
                           "Temporary": "TEMPORARY", "Internship": "INTERN"}[j["type"]],
        "hiringOrganization": {"@type": "Organization", "name": j["company"],
                               **({"sameAs": company["site"]} if company and company.get("site") else {}),
                               **({"logo": f"{base}logos/{j['logo']}"} if j.get("logo") else {})},
        "identifier": {"@type": "PropertyValue", "name": j["company"], "value": j["key"].split(":", 2)[-1]},
        "directApply": False,
        "url": f"{base}jobs/{j['slug']}/",
    }
    locs = []
    for l in j["locations"][:10]:
        p = geo.parse_location(l)
        if p["remote"] and not p["city"]:
            continue
        addr = {"@type": "PostalAddress", "addressLocality": p["city"] or l}
        if p["countries"]:
            addr["addressCountry"] = p["countries"][0]
        locs.append({"@type": "Place", "address": addr})
    if locs:
        data["jobLocation"] = locs
    if j["workplace"] == "remote":
        data["jobLocationType"] = "TELECOMMUTE"
        if j["countries"]:
            data["applicantLocationRequirements"] = [{"@type": "Country", "name": c} for c in j["countries"]]
    if "jobLocation" not in data and "applicantLocationRequirements" not in data:
        return None  # Google's job search needs a place or the countries a remote job is open to
    s = j.get("salary")
    if s:
        unit = {"year": "YEAR", "hour": "HOUR", "month": "MONTH", "week": "WEEK", "day": "DAY"}[s["interval"]]
        data["baseSalary"] = {"@type": "MonetaryAmount", "currency": s["currency"],
                              "value": {"@type": "QuantitativeValue", "minValue": s["min"], "maxValue": s["max"],
                                        "unitText": unit}}
    return data


class Site:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.base = cfg.base_url
        self.out = cfg.out
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.env = Environment(loader=FileSystemLoader(str(cfg.root / "templates")),
                               autoescape=select_autoescape(["html", "xml"]), trim_blocks=True, lstrip_blocks=True)
        self.env.filters["ago"] = lambda iso: _ago(iso, self.now)
        self.env.filters["initials"] = _initials
        self.env.filters["hue"] = _hue
        self.env.filters["slug"] = nz.slugify
        self.env.filters["date"] = lambda iso: (nz.parse_date(iso).strftime("%-d %b %Y") if nz.parse_date(iso) else "")
        self.env.filters["thousands"] = lambda n: f"{n:,}"
        self.pages: list[tuple[str, str]] = []
        self.asset_v: dict[str, str] = {}
        self.common: dict = {}

    def write(self, rel: str, text: str, sitemap: bool = False, lastmod: str | None = None):
        p = self.out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        if sitemap:
            self.pages.append((rel.removesuffix("index.html"), lastmod or self.now.date().isoformat()))

    def render(self, tpl: str, rel: str, sitemap: bool = True, lastmod: str | None = None, **ctx):
        depth = rel.count("/")
        ctx.setdefault("root", "../" * depth if depth else "./")
        ctx.setdefault("page", rel.removesuffix("index.html"))
        self.write(rel, self.env.get_template(tpl).render(**self.common, **ctx), sitemap=sitemap, lastmod=lastmod)


def feed(site: Site, rel: str, title: str, link: str, jobs: list[dict]) -> None:
    items = []
    for j in jobs[:50]:
        url = f"{site.base}jobs/{j['slug']}/"
        bits = [j["company"], j["location_label"], WORKPLACE_LABEL[j["workplace"]], j["salary_label"]]
        desc = " · ".join(b for b in bits if b) + (f"\n\n{j['excerpt']}" if j["excerpt"] else "")
        items.append(
            f"<item><title>{xml_escape(j['title'] + ' at ' + j['company'])}</title><link>{url}</link>"
            f"<guid isPermaLink=\"true\">{url}</guid><pubDate>{_rfc822(j['posted'])}</pubDate>"
            f"<category>{xml_escape(j['category'])}</category><description>{xml_escape(desc)}</description></item>")
    xml = ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<rss version=\"2.0\" xmlns:atom=\"http://www.w3.org/2005/Atom\"><channel>"
           f"<title>{xml_escape(title)}</title><link>{link}</link>"
           f"<atom:link href=\"{site.base}{rel}\" rel=\"self\" type=\"application/rss+xml\"/>"
           f"<description>{xml_escape(title)}: new jobs, newest first.</description>"
           f"<lastBuildDate>{format_datetime(site.now)}</lastBuildDate>{''.join(items)}</channel></rss>\n")
    site.write(rel, xml)


def run(cfg: Config) -> None:
    data = json.loads((cfg.cache / "jobs.json").read_text())
    jobs: list[dict] = data["jobs"]
    state = json.loads((cfg.data / "state.json").read_text()) if (cfg.data / "state.json").exists() else {"jobs": {}}
    report = json.loads((cfg.data / "report.json").read_text()) if (cfg.data / "report.json").exists() else {}

    site = Site(cfg)
    if site.out.exists():
        shutil.rmtree(site.out)
    site.out.mkdir(parents=True)
    for f in sorted((cfg.root / "static").iterdir()):
        shutil.copy(f, site.out / f.name)
        site.asset_v[f.name] = hashlib.md5(f.read_bytes()).hexdigest()[:8]

    # Company logos fetched by `tomojobs logos`; companies without one keep their initials.
    logo_files = logos.available(cfg)
    if logo_files:
        (site.out / "logos").mkdir()
        for cid, name in logo_files.items():
            shutil.copy(cfg.cache / "logos" / name, site.out / "logos" / name)
    for j in jobs:
        j["logo"] = logo_files.get(j["company_slug"], "")

    new_cut = (site.now - timedelta(hours=cfg.site.get("new_hours", 48))).isoformat()
    for j in jobs:
        # New: we first saw it lately and the posting itself is recent (an old job on a board we
        # just added isn't new).
        posted = nz.parse_date(j.get("posted"))
        j["is_new"] = (j.get("first_seen") or "") >= new_cut and bool(posted) and posted.astimezone(timezone.utc).isoformat() >= new_cut
        j["wp_label"] = WORKPLACE_LABEL[j["workplace"]]
        s = j.get("salary")
        j["pay_usd"] = round(sum(nz.yearly(s)) / 2 * TO_USD.get(s["currency"], 0)) if s else 0
    jobs.sort(key=lambda j: (j["posted"] or "", j["first_seen"] or ""), reverse=True)

    mon = cfg.site.get("monetize") or {}
    featured = []
    if mon.get("paid_listings"):
        by_slug = {j["slug"]: j for j in jobs}
        today = site.now.date().isoformat()
        for f in cfg.featured or []:
            j = by_slug.get(f.get("slug"))
            if j and str(f.get("until", "9999")) >= today:
                j["featured"] = True
                featured.append(j)

    companies_cfg = {c["id"]: c for c in cfg.companies}
    by_company: dict[str, list[dict]] = defaultdict(list)
    by_cat: dict[str, list[dict]] = defaultdict(list)
    by_country: dict[str, list[dict]] = defaultdict(list)
    for j in jobs:
        by_company[j["company_slug"]].append(j)
        by_cat[j["category"]].append(j)
        for c in j["countries"]:
            by_country[c].append(j)
    remote = [j for j in jobs if j["workplace"] == "remote"]

    cat_slugs = {r["name"]: r.get("slug") or nz.slugify(r["name"]) for r in cfg.categories}
    cat_slugs["Other"] = "other"
    categories = [{"name": n, "slug": cat_slugs[n], "count": len(by_cat[n])} for n in cat_slugs if by_cat.get(n)]
    countries = sorted(({"name": c, "slug": nz.slugify(c), "count": len(v), "region": geo.region_of(c)}
                        for c, v in by_country.items()), key=lambda x: (-x["count"], x["name"]))
    companies = []
    for cid, js in by_company.items():
        c = companies_cfg.get(cid, {"name": js[0]["company"], "id": cid})
        companies.append({"id": cid, "name": c["name"], "count": len(js), "tags": c.get("tags") or [],
                          "logo": logo_files.get(cid, ""),
                          "board": ats.BOARD_URL.get(c.get("ats", ""), "").format(slug=c.get("slug", "")),
                          "remote": sum(1 for j in js if j["workplace"] == "remote"),
                          "cats": [k for k, _ in Counter(j["category"] for j in js).most_common(3)]})
    companies.sort(key=lambda c: (-c["count"], c["name"].lower()))
    with_pay = [j for j in jobs if j.get("salary")]

    site.common = {
        "site": cfg.site, "base_url": site.base, "asset_v": site.asset_v, "now": site.now,
        "updated": data.get("updated"), "total": len(jobs), "n_companies": len(companies),
        "links": cfg.links, "cat_slugs": cat_slugs, "mon": mon, "n_remote": len(remote),
        "alerts": cfg.site.get("alerts") or {}, "analytics": cfg.site.get("analytics_token") or "",
    }

    rows = [[j["slug"], j["title"], j["company"], j["company_slug"], j["location_label"], j["countries"], j["regions"],
             j["workplace"], j["category"], j["seniority"], j["type"], j["salary_label"], j["pay_usd"],
             (j["posted"] or "")[:10], j["tags"], 1 if j["is_new"] else 0, 1 if j.get("featured") else 0,
             j["logo"]] for j in jobs]
    site.write("index.json", json.dumps({"updated": data.get("updated"), "fields": [
        "slug", "title", "company", "company_id", "location", "countries", "regions", "workplace", "category",
        "seniority", "type", "salary", "pay_usd", "posted", "tags", "new", "featured", "logo"], "jobs": rows},
        ensure_ascii=False, separators=(",", ":")))

    page_size = int(cfg.site.get("page_size", 50))
    facets = {
        "categories": categories,
        "countries": countries[:80],
        "regions": [r for r in geo.REGIONS if any(r in j["regions"] for j in jobs)],
        "seniority": [s for s in nz.SENIORITY_ORDER if any(j["seniority"] == s for j in jobs)],
        "types": [t for t in nz.JOB_TYPES if any(j["type"] == t for j in jobs)],
        "companies": sorted(companies, key=lambda c: c["name"].lower()),
    }
    top = featured + [j for j in jobs if not j.get("featured")]
    pages = max(1, -(-len(top) // page_size))
    site.render("index.html", "index.html", jobs=top[:page_size], facets=facets, pages=pages, n_pay=len(with_pay),
                n_new=sum(1 for j in jobs if j["is_new"]), companies_top=companies[:10], is_home=True,
                jsonld=[{"@context": "https://schema.org", "@type": "WebSite", "name": cfg.site["name"], "url": site.base,
                         "potentialAction": {"@type": "SearchAction", "target": site.base + "?q={q}",
                                             "query-input": "required name=q"}}])

    # Plain numbered pages, so every job can be reached by following links (no script needed).
    for n in range(2, pages + 1):
        chunk = top[(n - 1) * page_size:n * page_size]
        site.render("page.html", f"page/{n}/index.html", sitemap=False, jobs=chunk, n=n, pages=pages,
                    first=(n - 1) * page_size + 1, last=(n - 1) * page_size + len(chunk),
                    title=f"All jobs, page {n}", description=f"Game industry jobs, page {n} of {pages}, newest first.")

    for j in jobs:
        same_co = [x for x in by_company[j["company_slug"]] if x is not j][:6]
        jt, jc = set(j["tags"]), set(j["countries"])

        def score(x):
            return len(set(x["tags"]) & jt) * 2 + (x["seniority"] == j["seniority"]) + bool(set(x["countries"]) & jc) \
                + (x["workplace"] == j["workplace"])
        similar = sorted((x for x in by_cat[j["category"]][:400] if x["company_slug"] != j["company_slug"]),
                         key=score, reverse=True)[:6]
        co = companies_cfg.get(j["company_slug"], {})
        site.render("job.html", f"jobs/{j['slug']}/index.html", lastmod=(j["posted"] or "")[:10] or None,
                    j=j, same_co=same_co, similar=similar, company=co,
                    n_company=len(by_company[j["company_slug"]]),
                    title=f"{j['title']} at {j['company']}",
                    description=(f"{j['title']} at {j['company']}" + (f", {j['location_label']}" if j["location_label"] else "")
                                 + f" ({j['wp_label']}). " + (f"{j['salary_label']}. " if j["salary_label"] else "")
                                 + j["excerpt"][:130]),
                    jsonld=[x for x in [jsonld(j, site.base, co, site.now)] if x])

    live = {j["slug"] for j in jobs}
    for s in state.get("jobs", {}).values():
        if not s.get("slug") or s["slug"] in live:
            continue
        if s.get("merged_into") in live and not s.get("closed"):
            # The same job in another city: send the old address to the one listing.
            target = f"{site.base}jobs/{s['merged_into']}/"
            site.write(f"jobs/{s['slug']}/index.html",
                       f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{xml_escape(s.get("title") or "")}</title>'
                       f'<meta name="robots" content="noindex"><link rel="canonical" href="{target}">'
                       f'<meta http-equiv="refresh" content="0; url={target}"></head>'
                       f'<body><p><a href="{target}">This job has moved here.</a></p></body></html>\n')
        elif s.get("closed") or s.get("too_old"):
            site.render("closed.html", f"jobs/{s['slug']}/index.html", sitemap=False, s=s,
                        similar=by_cat.get(s.get("category"), [])[:8],
                        title=(f"Closed: {s.get('title')} at {s.get('company')}" if s.get("closed")
                               else f"{s.get('title')} at {s.get('company')}"), noindex=True)

    site.render("companies.html", "companies/index.html", companies=companies, title="Companies hiring in games",
                description=f"{len(companies)} game studios and game-tech companies with open jobs.")
    for c in companies:
        js = by_company[c["id"]]
        site.render("list.html", f"companies/{c['id']}/index.html", jobs=js, heading=f"Jobs at {c['name']}",
                    kind="company", company=c, feed=f"companies/{c['id']}/feed.xml", filter_param=("co", c["id"]),
                    title=f"Jobs at {c['name']}",
                    description=f"{len(js)} open jobs at {c['name']}, read from its own careers page.")
        feed(site, f"companies/{c['id']}/feed.xml", f"{c['name']} jobs · {cfg.site['name']}",
             f"{site.base}companies/{c['id']}/", js)
    site.render("categories.html", "categories/index.html", categories=categories, title="Game jobs by discipline",
                description="Game industry jobs by discipline: engineering, art, design, production, QA, audio and more.")
    for cat in categories:
        js = by_cat[cat["name"]]
        site.render("list.html", f"categories/{cat['slug']}/index.html", jobs=js, heading=f"{cat['name']} jobs in games",
                    kind="category", feed=f"categories/{cat['slug']}/feed.xml", filter_param=("cat", cat["name"]),
                    title=f"{cat['name']} jobs in games",
                    description=f"{len(js)} open {cat['name'].lower()} jobs at game studios and game-tech companies.")
        feed(site, f"categories/{cat['slug']}/feed.xml", f"{cat['name']} · {cfg.site['name']}",
             f"{site.base}categories/{cat['slug']}/", js)
    site.render("locations.html", "locations/index.html",
                regions=[(r, [c for c in countries if c["region"] == r]) for r in geo.REGIONS],
                title="Game jobs by location", description="Game industry jobs by country, plus remote jobs.")
    for c in countries:
        js = by_country[c["name"]]
        site.render("list.html", f"locations/{c['slug']}/index.html", jobs=js, heading=f"Game jobs in {c['name']}",
                    kind="country", feed=f"locations/{c['slug']}/feed.xml", filter_param=("loc", c["name"]),
                    title=f"Game jobs in {c['name']}",
                    description=f"{len(js)} open jobs at game studios in {c['name']}, including remote roles.")
        feed(site, f"locations/{c['slug']}/feed.xml", f"Jobs in {c['name']} · {cfg.site['name']}",
             f"{site.base}locations/{c['slug']}/", js)
    site.render("list.html", "remote/index.html", jobs=remote, heading="Remote jobs in games", kind="remote",
                feed="remote/feed.xml", filter_param=("wp", "remote"), title="Remote game industry jobs",
                description=f"{len(remote)} remote jobs at game studios and game-tech companies.")
    feed(site, "remote/feed.xml", f"Remote jobs · {cfg.site['name']}", f"{site.base}remote/", remote)
    feed(site, "feed.xml", cfg.site["name"], site.base, jobs)

    # Salaries: medians of the ranges employers publish, per currency and category.
    groups = defaultdict(list)
    for j in with_pay:
        s = j["salary"]
        if s["interval"] in ("year", "hour", "month"):
            groups[(s["currency"], j["category"])].append(sum(nz.yearly(s)) / 2)
    tables = []
    for cur, n in Counter(j["salary"]["currency"] for j in with_pay).most_common():
        rs = []
        for cat in categories:
            vals = groups.get((cur, cat["name"]), [])
            if len(vals) >= 3:
                rs.append({"category": cat["name"], "slug": cat["slug"], "n": len(vals),
                           "median": nz.fmt_money(statistics.median(vals), cur),
                           "low": nz.fmt_money(min(vals), cur), "high": nz.fmt_money(max(vals), cur)})
        if rs:
            tables.append({"currency": cur, "n": n, "rows": sorted(rs, key=lambda r: -r["n"])})
    pay_share = round(100 * len(with_pay) / len(jobs)) if jobs else 0
    by_sen = defaultdict(list)
    for j in with_pay:
        if j["salary"]["currency"] == "USD" and j["salary"]["interval"] in ("year", "hour"):
            by_sen[j["seniority"]].append(sum(nz.yearly(j["salary"])) / 2)
    sen_rows = [{"level": s, "n": len(by_sen[s]), "median": nz.fmt_money(statistics.median(by_sen[s]), "USD")}
                for s in nz.SENIORITY_ORDER if len(by_sen[s]) >= 3]
    site.render("salaries.html", "salaries/index.html", tables=tables, pay_share=pay_share, n_pay=len(with_pay),
                sen_rows=sen_rows, title="Game industry salaries",
                description="What game studios pay, from the salary ranges in their own job posts.")

    site.render("alerts.html", "alerts/index.html", categories=categories, countries=countries[:24],
                companies=companies[:24], title="Job alerts",
                description="Get new game industry jobs by RSS or email, for any discipline, company or country.")
    site.render("saved.html", "saved/index.html", sitemap=False, title="Saved jobs", noindex=True)
    systems = Counter(c.get("ats") for c in cfg.companies if not c.get("disabled"))
    site.render("about.html", "about/index.html", systems=systems, title="How tomotiki jobs works",
                description="Where the jobs come from and how the board runs itself, with no AI and no editors.")
    site.render("stats.html", "stats/index.html", report=sorted(report.values(), key=lambda r: (-r["jobs"], r["name"])),
                ok=sum(1 for r in report.values() if not r.get("error")), runs=state.get("runs", [])[-12:][::-1],
                cats=categories, wp=Counter(j["workplace"] for j in jobs), sen=Counter(j["seniority"] for j in jobs),
                pay_share=pay_share, title="Board stats", sitemap=False)
    site.render("links.html", "links/index.html", title="Sister sites", description="The other tomotiki sites.")
    if mon.get("paid_listings"):
        site.render("post.html", "post/index.html", title="Post a job",
                    description="Feature your game industry job at the top of tomotiki jobs.")
    site.render("404.html", "404.html", sitemap=False, title="Page not found", noindex=True, page="404", root="/")

    urls = "".join(f"<url><loc>{site.base}{p}</loc><lastmod>{m}</lastmod></url>" for p, m in site.pages)
    site.write("sitemap.xml", "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
               f"<urlset xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\">{urls}</urlset>\n")
    site.write("robots.txt", f"User-agent: *\nAllow: /\nDisallow: /saved/\nSitemap: {site.base}sitemap.xml\n")
    print(f"build: {len(jobs)} jobs, {len(companies)} companies, {len(site.pages)} pages in the sitemap")
