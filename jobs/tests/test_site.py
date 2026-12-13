"""End to end with fake job boards: collect, then build, then look at the pages."""
import json
import shutil
from pathlib import Path

import pytest

from tomojobs import ats, build, collect, config

ROOT = Path(__file__).resolve().parent.parent


def fake_board(slug):
    rows = [
        {"ext_id": "1", "title": "Senior Gameplay Engineer", "url": "https://example.com/jobs/1",
         "apply_url": "https://example.com/jobs/1/apply", "locations": ["Los Angeles, CA"],
         "workplace": None, "department": "Engineering", "employment": "Full-time",
         "posted": "2026-12-01T10:00:00Z",
         "description_html": "<p>Build combat in <b>Unreal Engine 5</b> with C++.</p><script>x()</script>"
                             "<p>Pay range $150,000 - $190,000 per year.</p>",
         "salary": None},
        {"ext_id": "2", "title": "Environment Artist (Remote)", "url": "https://example.com/jobs/2",
         "apply_url": None, "locations": ["Remote - Europe"], "workplace": "remote", "department": "Art",
         "employment": "Contract", "posted": "2026-12-10", "description_html": "<p>Maya, Substance.</p>",
         "salary": {"min": 4000, "max": 5000, "currency": "EUR", "period": "month"}},
        {"ext_id": "3", "title": "QA Tester", "url": "https://example.com/jobs/3", "apply_url": None,
         "locations": ["Montreal, Quebec, Canada"], "workplace": "hybrid", "department": "",
         "employment": "", "posted": None, "description_html": "<p>Test our games.</p>", "salary": None},
    ]
    return {"name": slug}, rows


@pytest.fixture()
def site(tmp_path, monkeypatch):
    root = tmp_path / "jobs"
    shutil.copytree(ROOT / "config", root / "config")
    shutil.copytree(ROOT / "templates", root / "templates")
    shutil.copytree(ROOT / "static", root / "static")
    (root / "config" / "companies.yml").write_text(
        "- {name: Example Studio, ats: fake, slug: example, tags: [AAA]}\n"
        "- {name: Other Games, ats: fake, slug: other}\n")
    monkeypatch.setitem(ats.FETCHERS, "fake", fake_board)
    monkeypatch.setenv("TOMOJOBS_ROOT", str(root))
    cfg = config.load(root)
    collect.run(cfg, log=lambda *a: None)
    build.run(cfg)
    return root


def test_pages(site):
    out = site / "site"
    for rel in ["index.html", "index.json", "feed.xml", "remote/index.html", "companies/index.html",
                "companies/example-studio/index.html", "salaries/index.html", "alerts/index.html",
                "saved/index.html", "about/index.html", "stats/index.html", "404.html", "sitemap.xml",
                "robots.txt", "style.css", "app.js"]:
        assert (out / rel).exists(), rel
    idx = json.loads((out / "index.json").read_text())
    assert len(idx["jobs"]) == 6


def test_job_page(site):
    out = site / "site"
    pages = [p for p in (out / "jobs").glob("*/index.html") if "senior-gameplay-engineer-example" in str(p)]
    assert pages
    html = pages[0].read_text()
    assert '"@type": "JobPosting"' in html or '"@type":"JobPosting"' in html
    assert "<script>x()" not in html
    assert "https://example.com/jobs/1/apply" in html
    assert "$150k" in html
