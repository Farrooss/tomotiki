"""logos: one small logo per company, taken from the company's own website.

The website is the host that most of the company's job links point to, when that isn't a job-board
service. From its home page we take the apple-touch-icon (or a large icon link, or
/apple-touch-icon.png) and keep it in .cache/logos/ for 30 days. Every request goes through net,
so robots.txt is honoured. A company with no usable logo keeps its coloured initials.
"""
from __future__ import annotations

import json
import re
import struct
from collections import Counter
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from . import net

KEEP_DAYS = 30
MIN_PX = 64
MAX_BYTES = 300_000
# Hosts that belong to job-board services, not to the company.
ATS_HOSTS = re.compile(r"(greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|smartrecruiters\.com|recruitee\.com|"
                       r"personio\.(de|com)|teamtailor\.com|breezy\.hr|bamboohr\.com|myworkdayjobs\.com|icims\.com|"
                       r"jobvite\.com|linkedin\.com|google\.com)$", re.I)


def company_site(urls: list[str]) -> str | None:
    """The company's own host, from where its job links point."""
    hosts = Counter()
    for u in urls:
        h = (urlsplit(u or "").hostname or "").lower()
        if h and not ATS_HOSTS.search(h):
            hosts[h] += 1
    if not hosts:
        return None
    host = hosts.most_common(1)[0][0]
    parts = host.split(".")
    # careers.example.com / jobs.example.com -> example.com (the home page has the icon)
    if len(parts) > 2 and parts[0] in ("careers", "jobs", "job", "career", "www", "boards", "apply", "work"):
        host = ".".join(parts[1:])
    return host


def image_kind(b: bytes) -> tuple[str, int] | None:
    """(extension, width) for a PNG or JPEG we can show, else None."""
    if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) >= 24:
        return "png", struct.unpack(">I", b[16:20])[0]
    if b[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(b):
            if b[i] != 0xFF:
                return None
            marker, size = b[i + 1], struct.unpack(">H", b[i + 2:i + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2):
                return "jpg", struct.unpack(">H", b[i + 7:i + 9])[0]
            i += 2 + size
    return None


_LINK = re.compile(r"<link\b[^>]*>", re.I)


def icon_candidates(home_url: str, html: str) -> list[str]:
    found = []
    for tag in _LINK.findall(html or ""):
        rel = re.search(r'rel\s*=\s*["\']([^"\']+)', tag, re.I)
        href = re.search(r'href\s*=\s*["\']([^"\']+)', tag, re.I)
        if not rel or not href:
            continue
        rel = rel.group(1).lower()
        if "apple-touch-icon" in rel:
            found.insert(0, urljoin(home_url, unescape(href.group(1))))
        elif "icon" in rel:
            sizes = re.search(r'sizes\s*=\s*["\'](\d+)x', tag, re.I)
            if sizes and int(sizes.group(1)) >= MIN_PX:
                found.append(urljoin(home_url, unescape(href.group(1))))
    found.append(urljoin(home_url, "/apple-touch-icon.png"))
    return [u for u in dict.fromkeys(found) if u.startswith("https://")]


def fetch_logo(host: str) -> tuple[str, bytes] | None:
    home = f"https://{host}/"
    try:
        html = net.get(home, timeout=15, retries=0).decode("utf-8", "replace")
    except Exception:
        html = ""
    for url in icon_candidates(home, html)[:4]:
        try:
            body = net.get(url, timeout=15, retries=0)
        except Exception:
            continue
        kind = image_kind(body)
        if kind and kind[1] >= MIN_PX and len(body) <= MAX_BYTES:
            return kind[0], body
    return None


def run(cfg, jobs: list[dict], log=print) -> dict[str, str]:
    """Fetch missing or old logos; return {company id: file name in .cache/logos}."""
    d = cfg.cache / "logos"
    d.mkdir(parents=True, exist_ok=True)
    meta_path = d / "meta.json"
    try:
        meta = json.loads(meta_path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        meta = {}
    now = datetime.now(timezone.utc)
    urls: dict[str, list[str]] = {}
    for j in jobs:
        urls.setdefault(j["company_slug"], []).extend([j.get("url") or "", j.get("apply_url") or ""])
    got = 0
    for cid, us in sorted(urls.items()):
        host = company_site(us)
        m = meta.get(cid) or {}
        fresh = m.get("at") and datetime.fromisoformat(m["at"]) > now - timedelta(days=KEEP_DAYS)
        if fresh and m.get("host") == host:
            continue
        m = {"host": host, "at": now.isoformat(), "file": None}
        if host:
            res = fetch_logo(host)
            if res:
                name = f"{cid}.{res[0]}"
                (d / name).write_bytes(res[1])
                m["file"] = name
                got += 1
        meta[cid] = m
    meta_path.write_text(json.dumps(meta, indent=1, sort_keys=True))
    out = {cid: f for cid, f in available(cfg).items() if cid in urls}
    log(f"logos: {len(out)} companies have a logo ({got} fetched this run)")
    return out


def available(cfg) -> dict[str, str]:
    """{company id: file name} for logos already in .cache/logos (no network)."""
    d = cfg.cache / "logos"
    try:
        meta = json.loads((d / "meta.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return {cid: m["file"] for cid, m in meta.items() if m.get("file") and (d / m["file"]).exists()}
