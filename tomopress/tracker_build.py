"""Turn config/tracker.yml + data/tracker.json into page data, charts and JSON files.

Used by tomopress.build when config/tracker.yml exists (see tomopress/tracker.py for the stage
that collects the data and docs/TRACKER.md for the owner's side). Nothing here fetches anything
or writes prose: it sorts, sums and fills fixed templates.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from markupsafe import Markup, escape

from . import tracker
from .models import Story

PAGES = {"devices": "devices/", "changes": "changes/", "firmware": "firmware/", "games": "games/",
         "calendar": "calendar/", "data": "data/"}
RESERVED = set(PAGES) | {"api", "llms"}
STALE_DAYS = 3          # a price checked longer ago than this is shown as old
BOX_PRICES = 5
BOX_FIRMWARE = 5
BOX_COMING = 3
CHANGES_PAGE = 200
NEWS_PER_DEVICE = 8
RELEASES_PER_FIRMWARE = 6
CHART_COLOURS = ["var(--hot)", "var(--cool)", "var(--violet)", "var(--hot2)", "var(--green)", "var(--soft)"]


def _today(now: datetime) -> date:
    return now.astimezone(timezone.utc).date()


def _days(a: str, now: datetime) -> int | None:
    try:
        return (date.fromisoformat(a[:10]) - _today(now)).days
    except ValueError:
        return None


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def store_link(store_id: str, url: str, cfg: tracker.TrackerConfig) -> tuple[str, bool]:
    """The link to show and whether it is an affiliate link (rel=sponsored)."""
    template = getattr(cfg.affiliate, store_id, "") if store_id in ("bestbuy", "steam") else ""
    if template and url:
        return template.replace("{url_encoded}", quote(url, safe="")).replace("{url}", url), True
    return url, False


def chart_svg(series: list[dict], currency: str, width: int = 640, height: int = 190) -> Markup:
    """A small line chart (inline SVG, theme colours): one stepped line per store/model."""
    pts = [(date.fromisoformat(d), p) for s in series for d, p in s["history"]]
    if len(pts) < 1:
        return Markup("")
    d0 = min(d for d, _ in pts)
    d1 = max(d for d, _ in pts)
    one_day = d1 == d0
    if one_day:
        d1 = d0 + timedelta(days=1)
    lo = min(p for _, p in pts)
    hi = max(p for _, p in pts)
    pad = max((hi - lo) * 0.12, hi * 0.02, 1)
    lo, hi = lo - pad, hi + pad
    left, right, top, bottom = 58, 12, 10, 26
    w, h = width - left - right, height - top - bottom

    def x(d: date) -> float:
        return left + (d - d0).days / (d1 - d0).days * w

    def y(p: float) -> float:
        return top + (hi - p) / (hi - lo) * h

    parts = [f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(", ".join(s["label"] for s in series))}" preserveAspectRatio="none">']
    for frac in (0, 0.5, 1):
        py = top + frac * h
        val = hi - frac * (hi - lo)
        parts.append(f'<line x1="{left}" x2="{width - right}" y1="{py:.1f}" y2="{py:.1f}" class="grid"/>')
        parts.append(f'<text x="{left - 8}" y="{py + 4:.1f}" text-anchor="end">{escape(tracker.money(round(val), currency))}</text>')
    parts.append(f'<text x="{left}" y="{height - 6}">{d0.isoformat()}</text>')
    if not one_day:
        parts.append(f'<text x="{width - right}" y="{height - 6}" text-anchor="end">{d1.isoformat()}</text>')
    for i, s in enumerate(series):
        colour = CHART_COLOURS[i % len(CHART_COLOURS)]
        hist = [(date.fromisoformat(d), p) for d, p in s["history"]]
        if not hist:
            continue
        path = []
        for j, (d, p) in enumerate(hist):
            if j == 0:
                path.append(f"M{x(d):.1f},{y(p):.1f}")
            else:
                path.append(f"H{x(d):.1f}V{y(p):.1f}")
        path.append(f"H{x(max(d1, hist[-1][0])):.1f}" if len(hist) > 1 else f"H{left + w:.1f}")
        parts.append(f'<path d="{" ".join(path)}" fill="none" stroke="{colour}" stroke-width="2.2" vector-effect="non-scaling-stroke"/>')
        lx, ly = hist[-1]
        parts.append(f'<circle cx="{x(lx):.1f}" cy="{y(ly):.1f}" r="3.2" fill="{colour}"/>')
    parts.append("</svg>")
    legend = "".join(f'<li><i style="background:{CHART_COLOURS[i % len(CHART_COLOURS)]}"></i>{escape(s["label"])}</li>'
                     for i, s in enumerate(series))
    return Markup("".join(parts) + f'<ul class="legend">{legend}</ul>')


def _release_dates(cfg: tracker.TrackerConfig, state: dict) -> dict[str, dict]:
    """device id -> {date, shown, source, url} from tracker.yml, else a Wikidata name match."""
    by_name: dict[str, dict] = {}
    for item in state.get("calendar", {}).values():
        by_name.setdefault(_norm(item["name"]), item)
    out = {}
    for d in cfg.devices:
        if d.released:
            out[d.id] = {"date": d.released.isoformat(), "shown": d.released.isoformat(), "source": "", "url": ""}
            continue
        names = [d.name] + ([f"{d.maker} {d.name}"] if d.maker else [])
        hit = next((by_name[_norm(n)] for n in names if _norm(n) in by_name), None)
        if hit:
            out[d.id] = {k: hit[k] for k in ("date", "shown", "source", "url")}
    return out


def device_news(device: tracker.Device, stories: list[Story]) -> list[Story]:
    pats = device.patterns
    hits = [s for s in stories
            if any(p.search(f"{s.headline} {s.original_headline} {s.description}") for p in pats)]
    seen, out = set(), []
    for s in sorted(hits, key=lambda s: s.first_seen, reverse=True):
        if s.id not in seen and s.url not in seen:
            seen.update({s.id, s.url})
            out.append(s)
    return out[:NEWS_PER_DEVICE]


def _short(name: str, rel: dict) -> dict:
    """Shown as "<firmware name> <version>", so a version that already starts with the name loses it."""
    v = rel.get("version") or ""
    if v.lower().startswith(name.lower() + " "):
        rel = {**rel, "version": v[len(name):].strip()}
    return rel


def prepare(stories: list[Story], now: datetime, base_url: str,
            cfg: tracker.TrackerConfig | None = None, state: dict | None = None) -> dict | None:
    """Everything the data pages, boxes and JSON need, or None when tracking is off."""
    if cfg is None:
        if not tracker.enabled():
            return None
        cfg = tracker.load_config()
    state = state if state is not None else tracker.load_state()
    L = cfg.L
    cur = cfg.currency
    fw_by_id = cfg.firmware_by_id()
    dates = _release_dates(cfg, state)
    started = (state.get("started") or "")[:10]

    firmware = []
    for fw in cfg.firmware:
        rels = [_short(fw.name, r) for r in (state["firmware"].get(fw.id) or {}).get("releases", [])]
        firmware.append({"fw": fw, "releases": rels, "latest": rels[0] if rels else None,
                         "devices": [d for d in cfg.devices if fw.id in d.firmware]})
    fw_view = {f["fw"].id: f for f in firmware}

    devices = []
    for d in cfg.devices:
        offers = []
        for o in d.offers:
            rec = state["prices"].get(f"{d.id}|{o.key}")
            if not rec or not rec.get("history"):
                offers.append({"offer": o, "store": tracker.STORE_NAMES[o.store], "option": o.option or d.name,
                               "price": None, "rec": None})
                continue
            hist = rec["history"]
            low = min(hist, key=lambda h: (h[1], h[0]))
            checked = tracker._parse(rec.get("checked", ""))
            link, sponsored = store_link(o.store, rec.get("url", ""), cfg)
            offers.append({"offer": o, "store": tracker.STORE_NAMES[o.store], "option": rec.get("option") or o.option,
                           "price": hist[-1][1], "regular": rec.get("regular"), "low": low[1], "low_date": low[0],
                           "checked": checked, "stale": not checked or now - checked > timedelta(days=STALE_DAYS),
                           "url": link, "sponsored": sponsored, "history": hist, "rec": rec,
                           "available": rec.get("available", True)})
        priced = [o for o in offers if o["price"] is not None and not o["stale"]]
        best = min(priced, key=lambda o: o["price"]) if priced else None
        all_points = [(h[1], h[0]) for o in offers if o.get("history") for h in o["history"]]
        lowest = min(all_points) if all_points else None
        newest_fw = None
        for fid in d.firmware:
            r = fw_view.get(fid, {}).get("latest")
            if r and (newest_fw is None or r["published"] > newest_fw[1]["published"]):
                newest_fw = (fw_by_id[fid], r)
        series = [{"label": f'{o["option"]} · {o["store"]}', "history": o["history"]} for o in offers if o.get("history")]
        devices.append({
            "d": d, "page": f"devices/{d.id}/", "offers": offers, "best": best,
            "lowest": {"price": lowest[0], "date": lowest[1]} if lowest else None,
            "at_lowest": bool(best and lowest and best["price"] <= lowest[0] + 0.005 and len({p[1] for p in all_points}) > 1),
            "newest_fw": newest_fw, "release": dates.get(d.id),
            "firmware": [fw_view[f] for f in d.firmware if f in fw_view],
            "chart": chart_svg(series, cur) if series else Markup(""),
            "news": device_news(d, stories),
        })

    by_device = {v["d"].id: v for v in devices}
    changes = []
    for c in state.get("changes", [])[:CHANGES_PAGE]:
        at = tracker._parse(c.get("at", ""))
        if not at:
            continue
        target = by_device.get(c.get("device_id", ""))
        link = target["page"] if target else ""
        if not link and c.get("firmware_id"):
            link = PAGES["firmware"] + "#fw-" + c["firmware_id"]
        changes.append({**c, "when": at, "link": link, "external": c.get("url", "") if not link else ""})

    games_meta = state.get("games_meta", {})
    games = []
    for g in games_meta.get("top", [])[: cfg.games.top]:
        rec = state["games"].get(str(g["appid"]), {})
        status = rec.get("deck")
        games.append({**g, "deck": status, "deck_label": L[f"deck_{status}"] if status is not None else "",
                      "url": f"https://store.steampowered.com/app/{g['appid']}/"})
    counts = {k: sum(1 for g in games if g["deck"] == k) for k in (3, 2, 1, 0)}

    cal_items = []
    for item in state.get("calendar", {}).values():
        cal_items.append({**item, "page": ""})
    known = {_norm(i["name"]) for i in cal_items}
    for v in devices:
        if v["release"] and _norm(v["d"].name) not in known:
            r = v["release"]
            cal_items.append({"id": v["d"].id, "name": v["d"].name, "date": r["date"], "shown": r["shown"],
                              "maker": v["d"].maker, "url": r.get("url", ""), "source": r.get("source", ""),
                              "precision": 11})
    names = {_norm(v["d"].name): v["page"] for v in devices}
    for i in cal_items:
        i["page"] = names.get(_norm(i["name"]), "")
        i["days"] = _days(i["date"], now) if i.get("precision", 11) >= 11 else None
    today = _today(now).isoformat()
    upcoming = sorted((i for i in cal_items if i["date"][:10] > today), key=lambda i: i["date"])
    recent = sorted((i for i in cal_items if i["date"][:10] <= today and _days(i["date"], now) > -400),
                    key=lambda i: i["date"], reverse=True)

    releases = sorted(({"fw": f["fw"], **r} for f in firmware for r in f["releases"][:3]),
                      key=lambda r: r["published"], reverse=True)

    boxes = []
    priced_devices = sorted((v for v in devices if v["best"]), key=lambda v: (not v["at_lowest"], v["best"]["price"]))
    if priced_devices:
        boxes.append({"kind": "prices", "title": L["box_prices"], "more": PAGES["devices"], "more_label": L["all_devices"],
                      "rows": priced_devices[:BOX_PRICES]})
    if releases:
        boxes.append({"kind": "firmware", "title": L["box_firmware"], "more": PAGES["firmware"],
                      "more_label": L["all_firmware"], "rows": releases[:BOX_FIRMWARE]})
    if upcoming:
        boxes.append({"kind": "coming", "title": L["box_coming"], "more": PAGES["calendar"],
                      "more_label": L["all_dates"], "rows": upcoming[:BOX_COMING]})

    nav = [{"key": "devices", "label": L["nav_devices"], "page": PAGES["devices"]},
           {"key": "changes", "label": L["nav_changes"], "page": PAGES["changes"]},
           {"key": "firmware", "label": L["nav_firmware"], "page": PAGES["firmware"]}]
    if cfg.games.steam_deck:
        nav.append({"key": "games", "label": L["nav_games"], "page": PAGES["games"]})
    nav.append({"key": "calendar", "label": L["nav_calendar"], "page": PAGES["calendar"]})
    nav.append({"key": "data", "label": L["nav_data"], "page": PAGES["data"]})

    sources = [{"name": k, **v} for k, v in sorted(state.get("sources", {}).items())]
    return {"cfg": cfg, "L": L, "currency": cur, "money": lambda v: tracker.money(v, cur),
            "devices": devices, "firmware": firmware, "changes": changes, "games": games, "counts": counts,
            "upcoming": upcoming, "recent": recent[:60], "boxes": boxes, "nav": nav, "started": started,
            "sources": sources, "updated": state.get("updated", ""), "base_url": base_url, "releases": releases}


# --------------------------------------------------------------------------- structured data

def device_jsonld(v: dict, base_url: str, currency: str) -> dict:
    d = v["d"]
    out = {"@context": "https://schema.org", "@type": "Product", "name": d.name,
           "url": base_url + v["page"]}
    if d.maker:
        out["brand"] = {"@type": "Brand", "name": d.maker}
    offers = [o for o in v["offers"] if o["price"] is not None and not o["stale"]]
    if offers:
        prices = [o["price"] for o in offers]
        out["offers"] = {"@type": "AggregateOffer", "priceCurrency": currency, "lowPrice": min(prices),
                         "highPrice": max(prices), "offerCount": len(offers),
                         "offers": [{"@type": "Offer", "price": o["price"], "priceCurrency": currency,
                                     "url": o["rec"].get("url", ""), "name": o["option"],
                                     "seller": {"@type": "Organization", "name": o["store"]},
                                     "availability": "https://schema.org/InStock" if o["available"]
                                     else "https://schema.org/OutOfStock"} for o in offers]}
    if v["release"]:
        out["releaseDate"] = v["release"]["shown"]
    return out


def dataset_jsonld(tv: dict, site_name: str, base_url: str) -> dict:
    return {"@context": "https://schema.org", "@type": "Dataset", "name": f"{site_name} data",
            "description": "Prices, price history, firmware releases, Steam Deck ratings and release dates of handheld devices, collected automatically.",
            "url": base_url + PAGES["data"], "isAccessibleForFree": True,
            "dateModified": tv["updated"] or None,
            "distribution": [{"@type": "DataDownload", "encodingFormat": "application/json",
                              "contentUrl": base_url + f"api/{n}.json"} for n in ("devices", "changes", "firmware", "games", "calendar")]}


# --------------------------------------------------------------------------- JSON for programs

ATTRIBUTION = {
    "steam": "Steam Deck prices and Steam Deck ratings: Valve's Steam store (store.steampowered.com). Not endorsed by Valve.",
    "bestbuy": "Best Buy prices: Best Buy Products API (bestbuy.com).",
    "github": "Firmware releases: each project's GitHub releases.",
    "steamspy": "Most played games: SteamSpy (steamspy.com).",
    "wikidata": "Release dates: Wikidata (CC0), plus the site's own device list.",
}


def api_files(tv: dict, site_name: str, base_url: str) -> dict[str, dict | list]:
    cfg = tv["cfg"]
    cur = tv["currency"]
    devices = []
    for v in tv["devices"]:
        d = v["d"]
        devices.append({
            "id": d.id, "name": d.name, "maker": d.maker, "kind": d.kind, "page": base_url + v["page"],
            "maker_page": d.site or None,
            "release_date": v["release"]["shown"] if v["release"] else None,
            "currency": cur,
            "price_now": v["best"]["price"] if v["best"] else None,
            "price_now_store": v["best"]["store"] if v["best"] else None,
            "lowest_tracked": v["lowest"],
            "at_lowest_tracked": v["at_lowest"],
            "offers": [{"store": o["store"], "model": o["option"], "price": o["price"], "usual_price": o.get("regular"),
                        "lowest_tracked": o.get("low"), "lowest_tracked_on": o.get("low_date"),
                        "checked": tracker._iso(o["checked"]) if o.get("checked") else None,
                        "url": (o["rec"] or {}).get("url") or None, "history": o.get("history", [])} for o in v["offers"]],
            "firmware": [{"id": f["fw"].id, "name": f["fw"].name,
                          "latest": ({k: f["latest"][k] for k in ("version", "title", "published", "url")} if f["latest"] else None)}
                         for f in v["firmware"]],
            "steam_deck_games": base_url + "api/games.json" if d.compat == "steam_deck" else None,
        })
    firmware = [{"id": f["fw"].id, "name": f["fw"].name, "official": f["fw"].official,
                 "home": f["fw"].site or (f"https://github.com/{f['fw'].github}" if f["fw"].github else None),
                 "devices": [d.id for d in f["devices"]],
                 "releases": [{k: r[k] for k in ("version", "title", "published", "url", "prerelease")} for r in f["releases"]]}
                for f in tv["firmware"]]
    changes = [{"at": c["at"], "kind": c["kind"], "text": c["text"],
                "device": c.get("device_id"), "firmware": c.get("firmware_id"),
                "url": (base_url + c["link"]) if c["link"] else (c.get("url") or None)} for c in tv["changes"]]
    games = [{"appid": g["appid"], "name": g["name"], "players_now": g["ccu"], "steam_deck": g["deck_label"] or None,
              "steam_deck_code": g["deck"], "url": g["url"]} for g in tv["games"]]
    calendar = [{"name": i["name"], "maker": i.get("maker") or None, "date": i["shown"], "source": i.get("source") or None,
                 "source_url": i.get("url") or None, "page": (base_url + i["page"]) if i.get("page") else None}
                for i in tv["upcoming"] + tv["recent"]]
    meta = {"site": site_name, "updated": tv["updated"], "tracking_since": tv["started"], "currency": cur,
            "attribution": [ATTRIBUTION[k] for k in ("steam", "bestbuy", "github", "steamspy", "wikidata")]}
    index = {**meta, "description": "Handheld device data, collected automatically every few hours. Every file is plain JSON.",
             "files": {n: base_url + f"api/{n}.json" for n in ("devices", "changes", "firmware", "games", "calendar", "sources")},
             "per_device": base_url + "api/devices/{id}.json", "human_pages": base_url + PAGES["devices"],
             "guide": base_url + "llms.txt"}
    out: dict[str, dict | list] = {
        "api/index.json": index,
        "api/devices.json": {**meta, "devices": devices},
        "api/changes.json": {**meta, "changes": changes},
        "api/firmware.json": {**meta, "firmware": firmware},
        "api/games.json": {**meta, "source": "SteamSpy top 100 in 2 weeks; Valve's Steam Deck Verified program",
                           "codes": {"3": "Verified", "2": "Playable", "1": "Unsupported", "0": "Unknown"}, "games": games},
        "api/calendar.json": {**meta, "dates": calendar},
        "api/sources.json": {**meta, "sources": tv["sources"]},
    }
    for dev in devices:
        out[f"api/devices/{dev['id']}.json"] = {**meta, **dev}
    return out


def llms_txt(tv: dict, site_name: str, base_url: str, summary: str) -> str:
    lines = [f"# {site_name}", "", f"> {summary}", "",
             "Prices, price history (lowest price tracked), firmware releases, Steam Deck ratings and release dates "
             "for handheld gaming devices. Collected automatically from store APIs and project release pages; "
             "no text on the data pages is written by a person or an AI model.", "",
             "## Data (JSON)", ""]
    for name, what in (("index", "list of every file"), ("devices", "every device with prices per store, price history and newest firmware"),
                       ("changes", "price drops, new lows, firmware releases, rating and date changes, newest first"),
                       ("firmware", "firmware and operating systems with their releases"),
                       ("games", "most played Steam games and their Steam Deck rating"),
                       ("calendar", "device release dates, upcoming and recent"),
                       ("sources", "status of each data source")):
        lines.append(f"- [{name}.json]({base_url}api/{name}.json): {what}")
    lines += ["", "## Pages", ""]
    for n in tv["nav"]:
        lines.append(f"- [{n['label']}]({base_url}{n['page']})")
    lines += ["", "## Devices", ""]
    for v in tv["devices"]:
        lines.append(f"- [{v['d'].name}]({base_url}{v['page']}) (JSON: {base_url}api/devices/{v['d'].id}.json)")
    lines += ["", "## Attribution", ""] + [f"- {a}" for a in ATTRIBUTION.values()] + [""]
    return "\n".join(lines)
