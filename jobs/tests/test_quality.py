"""Listing quality: clean locations, fitting tags, one listing per job, old jobs, pages, logos."""
import json
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tomojobs import ats, build, collect, config, logos, normalize as nz

ROOT = Path(__file__).resolve().parent.parent
TEXT = "<p>Build our online services in Go and Kubernetes. We ship on PC, console and mobile.</p>"


def test_clean_location():
    assert nz.clean_location("BLANK,BLANK,Multiple Locations") == "Multiple Locations"
    assert nz.clean_location("N/A") == ""
    assert nz.clean_location("Montreal, Montreal, Quebec") == "Montreal, Quebec"
    assert nz.clean_location("Los Angeles, CA") == "Los Angeles, CA"


def test_tags_fit_the_job():
    vocab = __import__("yaml").safe_load(open(ROOT / "config" / "tags.yml"))
    # Platform words in company boilerplate don't tag an engineer's job...
    t = nz.tags("Senior Backend Engineer", nz.strip_tags(TEXT), vocab, "Engineering")
    assert "Kubernetes" in t and "Mobile" not in t
    # ...but the title does.
    assert "Mobile" in nz.tags("Mobile Game Engineer", "", vocab, "Engineering")
    # A recruiter's job isn't tagged with the team's tools.
    assert nz.tags("Senior Recruiter", "Our engineers use Python and Unity.", vocab, "People & Operations") == []
    assert nz.tags("Unity Recruiter", "", vocab, "People & Operations") == ["Unity"]


def _row(ext, title, loc, posted, text=TEXT, salary=None):
    return {"ext_id": ext, "title": title, "url": f"https://careers.example.com/jobs/{ext}", "apply_url": None,
            "locations": [loc], "workplace": None, "department": "Engineering", "employment": "Full-time",
            "posted": posted, "description_html": text, "salary": salary}


@pytest.fixture()
def site(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)
    recent = (now - timedelta(days=2)).isoformat()
    old = (now - timedelta(days=200)).isoformat()

    def board(slug):
        rows = [
            _row("1", "Senior Backend Engineer", "Montreal, Quebec, Canada", recent),
            _row("2", "Senior Backend Engineer", "London, England, United Kingdom", recent,
                 text=TEXT + "<p>The pay range for this London role is £90,000 - £110,000 per year.</p>"),
            _row("3", "Lead Artist", "BLANK,BLANK,Multiple Locations", recent, text="<p>Paint worlds.</p>"),
            _row("5", "Sound Designer", '"Example Studio S.A." (Hybrid)', recent, text="<p>Make sounds.</p>"),
            _row("4", "Old Evergreen Role", "Stockholm, Sweden", old, text="<p>Always hiring.</p>"),
        ] + [_row(str(10 + i), f"Gameplay Engineer {i}", "Austin, TX", recent, text=f"<p>Role {i} in C++.</p>")
             for i in range(6)]
        return {"name": slug}, rows

    root = tmp_path / "jobs"
    for d in ("config", "templates", "static"):
        shutil.copytree(ROOT / d, root / d)
    (root / "config" / "companies.yml").write_text("- {name: Example Studio, ats: fake, slug: example}\n")
    site_yml = (root / "config" / "site.yml").read_text().replace("page_size: 50", "page_size: 4")
    (root / "config" / "site.yml").write_text(site_yml)
    monkeypatch.setitem(ats.FETCHERS, "fake", board)
    monkeypatch.setenv("TOMOJOBS_ROOT", str(root))
    cfg = config.load(root)
    collect.run(cfg, log=lambda *a: None)
    # A logo as `tomojobs logos` would leave it (no network in tests).
    (cfg.cache / "logos").mkdir(parents=True)
    png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (128).to_bytes(4, "big") * 2 + b"\x08\x06\x00\x00\x00"
    (cfg.cache / "logos" / "example-studio.png").write_bytes(png)
    (cfg.cache / "logos" / "meta.json").write_text(json.dumps({"example-studio": {"file": "example-studio.png"}}))
    build.run(cfg)
    return root


def test_one_listing_per_job(site):
    idx = json.loads((site / "site" / "index.json").read_text())
    F = {f: i for i, f in enumerate(idx["fields"])}
    backend = [r for r in idx["jobs"] if r[F["title"]] == "Senior Backend Engineer"]
    assert len(backend) == 1
    assert set(backend[0][F["countries"]]) == {"Canada", "United Kingdom"}
    assert backend[0][F["location"]].endswith("+1")
    # The other city's address still works and points to the one listing.
    state = json.loads((site / "data" / "state.json").read_text())
    merged = [s for s in state["jobs"].values() if s.get("merged_into")]
    assert len(merged) == 1
    page = (site / "site" / "jobs" / merged[0]["slug"] / "index.html").read_text()
    assert merged[0]["merged_into"] in page and 'http-equiv="refresh"' in page


def test_placeholders_and_old_jobs(site):
    idx = json.loads((site / "site" / "index.json").read_text())
    F = {f: i for i, f in enumerate(idx["fields"])}
    assert not any("BLANK" in r[F["location"]] or "Example Studio" in r[F["location"]] for r in idx["jobs"])
    assert not any(r[F["title"]] == "Old Evergreen Role" for r in idx["jobs"])
    state = json.loads((site / "data" / "state.json").read_text())
    old = next(s for s in state["jobs"].values() if s["title"] == "Old Evergreen Role")
    html = (site / "site" / "jobs" / old["slug"] / "index.html").read_text()
    assert "no longer listed here" in html and "noindex" in html


def test_pages_reach_every_job(site):
    out = site / "site"
    idx = json.loads((out / "index.json").read_text())
    slugs = {r[0] for r in idx["jobs"]}
    seen = set(re.findall(r'href="\./jobs/([^/"]+)/"', (out / "index.html").read_text()))
    n = 2
    while (out / "page" / str(n) / "index.html").exists():
        seen |= set(re.findall(r'href="\.\./\.\./jobs/([^/"]+)/"', (out / "page" / str(n) / "index.html").read_text()))
        n += 1
    assert n > 2 and slugs <= seen
    assert 'href="page/2/"' in (out / "index.html").read_text()


def test_logos_and_previews(site):
    out = site / "site"
    assert (out / "logos" / "example-studio.png").exists() and (out / "og.png").exists()
    home = (out / "index.html").read_text()
    assert 'property="og:image"' in home and "summary_large_image" in home
    assert 'src="./logos/example-studio.png"' in home
    job = next(p for p in (out / "jobs").glob("senior-backend-engineer-*/index.html")
               if "refresh" not in p.read_text()).read_text()
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', job, re.S).group(1))
    assert ld["@type"] == "JobPosting" and ld["hiringOrganization"]["logo"].endswith("logos/example-studio.png")
    assert ld["jobLocation"] and ld["description"] and ld["datePosted"]


def test_jsonld_left_out_without_a_place():
    j = {"title": "Engineer", "description_html": "<p>x</p>", "excerpt": "x", "posted": "2026-12-01",
         "type": "Full-time", "company": "X", "key": "fake:x:1", "slug": "s", "locations": [],
         "workplace": "remote", "countries": [], "salary": None}
    assert build.jsonld(j, "https://x/", None, datetime.now(timezone.utc)) is None
    j["countries"] = ["Canada"]
    assert build.jsonld(j, "https://x/", None, datetime.now(timezone.utc))["applicantLocationRequirements"]


def test_logo_helpers():
    assert logos.company_site(["https://epicgames.com/careers/jobs/1", "https://job-boards.greenhouse.io/x/1"]) == "epicgames.com"
    assert logos.company_site(["https://careers.example.com/a"]) == "example.com"
    assert logos.company_site(["https://jobs.lever.co/x/1"]) is None
    posts = ['<p>See <a href="https://www.riotgames.com/en/who-we-are">us</a> and <a href="https://twitter.com/x">x</a></p>']
    assert logos.company_site(["https://jobs.lever.co/x/1"], "Riot Games", posts) == "riotgames.com"
    assert logos.company_site(["https://jobs.lever.co/x/1"], "Riot Games", ['<a href="https://example.org/">a</a>']) is None
    png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (180).to_bytes(4, "big") * 2
    assert logos.image_kind(png) == ("png", 180)
    assert logos.image_kind(b"<svg") is None
    c = logos.icon_candidates("https://example.com/", '<link rel="apple-touch-icon" href="/t.png"><link rel="icon" href="/f.ico">')
    assert c[0] == "https://example.com/t.png" and "https://example.com/f.ico" not in c
