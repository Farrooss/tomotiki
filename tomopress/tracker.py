"""Data pages: prices, price history, firmware, game compatibility and release dates.

Optional. A site turns it on with config/tracker.yml (docs/TRACKER.md). The `track` stage
(between archive and build in `run`) reads every source the file names, adds what it found to
data/tracker.json and writes a change log. The build stage then renders:

    devices/            every device: price now, lowest price tracked, newest firmware
    devices/<id>/       one device: prices per store, price history chart, firmware, news
    changes/            "What changed": price drops and rises, new lows, firmware releases,
                        Steam Deck status changes and new or moved release dates, newest first
    firmware/           every firmware or OS with its newest releases
    games/              the most played Steam games and how they run on Steam Deck
    calendar/           release dates of devices (Wikidata and tracker.yml), with countdowns
    data/               what the data is, where it comes from, and the feed for AI assistants
    api/*.json          the same data as plain JSON (index.json lists every file)
    llms.txt            a short guide to the site and its JSON for AI assistants

No AI and no humans in the loop: every sentence on these pages is a fixed template filled in
with names, numbers and dates that a source returned. Sources (all read politely, with an
honest User-Agent, a timeout and a few requests per run):

    steam      Valve's Steam store: Steam Deck prices (store/api/appdetails, packagedetails)
    bestbuy    Best Buy Products API (needs BESTBUY_API_KEY; skipped without it)
    github     GitHub releases of firmware projects (api.github.com; GITHUB_TOKEN raises limits)
    feed       any RSS/Atom feed, for example Steam's news feed for SteamOS updates
    steamspy   SteamSpy's top 100 games of the last two weeks (steamspy.com/api.php)
    deck       Steam Deck Verified status for those games (Steam store)
    wikidata   release dates of handheld game consoles (query.wikidata.org, CC0)

A source that fails is recorded in data/tracker.json ("sources") and the rest carry on; the
site always builds from what was collected before.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator

from . import config, store

log = logging.getLogger("tomopress.tracker")

STEAM_DECK_APP = 1675200
HISTORY_DAYS = 800          # price points kept per offer
CHANGES_KEPT = 400          # newest changes kept in data/tracker.json
RELEASES_KEPT = 15          # releases kept per firmware
FIRST_RUN_RECENT_DAYS = 14  # on a firmware's first fetch, releases this recent count as changes
TIMEOUT = 20.0

# English page text. tracker.yml `labels:` overrides any of them.
LABELS: dict[str, str] = {
    "nav_devices": "Devices",
    "nav_changes": "What changed",
    "nav_firmware": "Firmware",
    "nav_games": "Games",
    "nav_calendar": "Release dates",
    "nav_data": "Data & API",
    "devices_title": "Devices and prices",
    "devices_intro": "Every device this site tracks, with its price today, the lowest price seen since tracking began and its newest firmware. Prices are checked every few hours.",
    "changes_title": "What changed",
    "changes_intro": "Price drops and rises, new lows, firmware releases, Steam Deck ratings and release dates, newest first.",
    "firmware_title": "Firmware and operating systems",
    "firmware_intro": "The newest releases of every firmware, custom firmware and operating system this site follows, read from each project's own release page.",
    "games_title": "Games on Steam Deck",
    "games_intro": "The {n} most played Steam games of the last two weeks (SteamSpy) and Valve's own Steam Deck rating for each.",
    "calendar_title": "Release dates",
    "calendar_intro": "Release dates of handheld devices, coming up and recent. Dates come from Wikidata and from the makers.",
    "data_title": "Data and API",
    "col_device": "Device",
    "col_price": "Price now",
    "col_lowest": "Lowest tracked",
    "col_firmware": "Newest firmware",
    "col_store": "Store",
    "col_option": "Model",
    "col_regular": "Usual price",
    "col_checked": "Checked",
    "col_game": "Game",
    "col_deck": "Steam Deck",
    "col_players": "Players now",
    "col_date": "Date",
    "col_released": "Released",
    "no_price": "no price yet",
    "at_store": "at {store}",
    "buy_at": "{store}",
    "lowest_now": "Lowest price tracked",
    "lowest_since": "since {date}",
    "history": "Price history",
    "history_note": "Each point is the price on a day it was checked. Tracking began on {date}.",
    "latest_news": "News about the {device}",
    "released": "Released {date}",
    "release_due": "Due {date}",
    "in_days": "in {n} days",
    "today": "today",
    "days_ago": "{n} days ago",
    "deck_3": "Verified",
    "deck_2": "Playable",
    "deck_1": "Unsupported",
    "deck_0": "Unknown",
    "box_prices": "Handheld prices",
    "box_firmware": "New firmware",
    "box_coming": "Coming up",
    "all_devices": "All devices and prices",
    "all_changes": "Everything that changed",
    "all_firmware": "All firmware",
    "all_dates": "All release dates",
    "upcoming": "Coming up",
    "recent": "Released recently",
    "prerelease": "pre-release",
    "empty": "Nothing here yet. The data arrives with the next update.",
    "sources_title": "Where the data comes from",
    "change_drop": "{device} ({option}) dropped from {old} to {new} at {store}",
    "change_rise": "{device} ({option}) went up from {old} to {new} at {store}",
    "change_low": "{device} ({option}) is at its lowest price tracked: {new} at {store}",
    "change_firmware": "{firmware} {version} released",
    "change_deck": "{game} is now {status} on Steam Deck (was {old})",
    "change_date": "{device}: release date {old} → {new}",
    "change_new_date": "{device}: release date {new} added",
    "firmware_for": "For",
    "maker_page": "Maker's page",
}

CHANGE_KINDS = ("price_drop", "price_rise", "new_low", "firmware", "deck", "date")


# --------------------------------------------------------------------------- config

class Offer(BaseModel):
    """Where one model of a device is sold and how to read its price."""

    store: Literal["steam", "bestbuy"]
    option: str = ""     # the model shown on the page, e.g. "512 GB OLED"
    match: str = ""      # steam: regex on Valve's purchase option text; bestbuy: regex on the product name
    exclude: str = ""    # regex that rules out an option (e.g. "w/o PSU")
    sku: str = ""        # bestbuy: the product's SKU (best)
    query: str = ""      # bestbuy: search words when there is no SKU

    @field_validator("match", "exclude")
    @classmethod
    def _regex(cls, v: str) -> str:
        if v:
            re.compile(v)
        return v

    @property
    def key(self) -> str:
        return f"{self.store}:{self.sku or self.match or self.query or self.option}"


class Device(BaseModel):
    id: str
    name: str
    maker: str = ""
    kind: str = ""                    # free text shown as a tag: "PC", "Android", "Linux"
    released: date | None = None      # when known; Wikidata fills it otherwise
    aliases: list[str] = Field(default_factory=list)  # regexes that find news about it (default: its name)
    firmware: list[str] = Field(default_factory=list)  # firmware ids that run on it
    compat: str = ""                  # "steam_deck": link the Steam Deck games list
    site: str = ""                    # the maker's product page
    offers: list[Offer] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _slug(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", v):
            raise ValueError("use lowercase letters, digits and dashes")
        return v

    @property
    def patterns(self) -> list[re.Pattern]:
        words = self.aliases or [re.escape(self.name)]
        return [re.compile(w, re.I) for w in words]


class Firmware(BaseModel):
    id: str
    name: str
    github: str = ""                  # owner/repo: read its releases
    feed: str = ""                    # or an RSS/Atom feed (e.g. Steam news for SteamOS)
    match: str = ""                   # feed: regex the item title must match
    site: str = ""                    # the project's home page
    official: bool = False            # the maker's own firmware (else custom firmware)
    prereleases: bool = False         # also list pre-releases

    @field_validator("match")
    @classmethod
    def _regex(cls, v: str) -> str:
        if v:
            re.compile(v)
        return v


class Games(BaseModel):
    steam_deck: bool = True
    top: int = Field(default=50, ge=1, le=100)
    checks_per_run: int = Field(default=25, ge=0, le=100)
    recheck_days: float = 7


class Calendar(BaseModel):
    wikidata: bool = True
    since: date = date(2023, 1, 1)
    recheck_hours: float = 24


class Affiliate(BaseModel):
    """Optional store link templates. {url} is the store's own product address, url-encoded
    with {url_encoded}. Empty = plain links."""

    bestbuy: str = ""
    steam: str = ""


class TrackerConfig(BaseModel):
    currency: str = "USD"
    country: str = "us"               # store region (Steam cc=, prices in that currency)
    devices: list[Device] = Field(default_factory=list)
    firmware: list[Firmware] = Field(default_factory=list)
    games: Games = Games()
    calendar: Calendar = Calendar()
    affiliate: Affiliate = Affiliate()
    labels: dict[str, str] = Field(default_factory=dict)

    @field_validator("labels")
    @classmethod
    def _known(cls, v: dict[str, str]) -> dict[str, str]:
        unknown = sorted(set(v) - set(LABELS))
        if unknown:
            raise ValueError(f"unknown label(s) {unknown}")
        return v

    @property
    def L(self) -> dict[str, str]:
        return {**LABELS, **self.labels}

    def device(self, did: str) -> Device | None:
        return next((d for d in self.devices if d.id == did), None)

    def firmware_by_id(self) -> dict[str, Firmware]:
        return {f.id: f for f in self.firmware}


def config_path() -> Path:
    return config.config_dir() / "tracker.yml"


def enabled() -> bool:
    return config_path().is_file()


def load_config(path: Path | None = None) -> TrackerConfig:
    import yaml

    path = path or config_path()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise config.ConfigError(f"tracker.yml: not valid YAML: {e}") from e
    try:
        cfg = TrackerConfig(**raw)
    except ValidationError as e:
        raise config.ConfigError(f"tracker.yml has problems:\n{e}") from None
    ids = [d.id for d in cfg.devices]
    if len(ids) != len(set(ids)):
        raise config.ConfigError("tracker.yml: two devices share an id")
    fw = cfg.firmware_by_id()
    for d in cfg.devices:
        missing = [f for f in d.firmware if f not in fw]
        if missing:
            raise config.ConfigError(f"tracker.yml: {d.id} names unknown firmware {missing}")
    return cfg


# --------------------------------------------------------------------------- state

def state_path() -> Path:
    return store.DATA / "tracker.json"


def empty_state() -> dict:
    return {"version": 1, "started": "", "updated": "", "prices": {}, "firmware": {}, "games": {},
            "games_meta": {}, "calendar": {}, "calendar_meta": {}, "changes": [], "sources": {}}


def load_state() -> dict:
    path = state_path()
    if not path.exists():
        return empty_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("data/tracker.json is unreadable; starting again")
        return empty_state()
    return {**empty_state(), **data}


def save_state(state: dict) -> None:
    store.write_json(state_path(), state)


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse(s: str) -> datetime | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def money(value: float | None, currency: str = "USD") -> str:
    if value is None:
        return "–"
    sym = {"USD": "$", "GBP": "£", "EUR": "€", "CAD": "CA$", "AUD": "A$", "JPY": "¥"}.get(currency.upper())
    text = f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"
    return f"{sym}{text}" if sym else f"{text} {currency.upper()}"


def add_change(state: dict, now: datetime, kind: str, text: str, **extra) -> None:
    state["changes"].insert(0, {"at": _iso(now), "kind": kind, "text": text, **extra})
    del state["changes"][CHANGES_KEPT:]


def _source(state: dict, name: str, now: datetime, ok: bool, items: int = 0, error: str = "") -> None:
    state["sources"][name] = {"ok": ok, "checked": _iso(now), "items": items, "error": error[:300]}


def _scrub(text: str) -> str:
    """Never let an API key end up in data/ or a log."""
    for var in ("BESTBUY_API_KEY", "GITHUB_TOKEN"):
        val = os.environ.get(var)
        if val:
            text = text.replace(val, "***")
    return re.sub(r"(apiKey=)[^&\s]+", r"\1***", text)


# --------------------------------------------------------------------------- price sources

class Price(BaseModel):
    price: float
    regular: float | None = None
    url: str = ""
    title: str = ""            # what the store calls it
    available: bool = True


def steam_options(client: httpx.Client, country: str) -> list[dict]:
    """Valve's Steam Deck purchase options: [{packageid, text, price}] in the store's currency."""
    r = client.get("https://store.steampowered.com/api/appdetails",
                   params={"appids": STEAM_DECK_APP, "cc": country, "l": "english"})
    r.raise_for_status()
    data = r.json()[str(STEAM_DECK_APP)]
    if not data.get("success"):
        raise ValueError("Steam returned no data for the Steam Deck")
    out = []
    for group in data["data"].get("package_groups", []):
        for sub in group.get("subs", []):
            text = re.sub(r"\s+-\s+[^\s]*\d[\d.,]*\s*$", "", sub.get("option_text", "")).strip()
            cents = sub.get("price_in_cents_with_discount")
            if cents is None:
                continue
            out.append({"packageid": sub.get("packageid"), "text": text, "price": cents / 100})
    return out


def steam_regular(client: httpx.Client, country: str, ids: list[int]) -> dict[int, float]:
    """Usual (undiscounted) price per package, when Steam gives it. Steam takes one id per call."""
    out = {}
    for pid in ids:
        r = client.get("https://store.steampowered.com/api/packagedetails",
                       params={"packageids": str(pid), "cc": country})
        r.raise_for_status()
        item = r.json().get(str(pid)) or {}
        price = (item.get("data") or {}).get("price") or {}
        if item.get("success") and "initial" in price:
            out[pid] = price["initial"] / 100
        time.sleep(0.3)
    return out


def pick_steam(options: list[dict], offer: Offer) -> dict | None:
    for o in options:
        if offer.match and not re.search(offer.match, o["text"], re.I):
            continue
        if offer.exclude and re.search(offer.exclude, o["text"], re.I):
            continue
        return o
    return None


BESTBUY_FIELDS = "sku,name,salePrice,regularPrice,onSale,url,orderable,onlineAvailability"


def bestbuy_price(client: httpx.Client, offer: Offer, key: str) -> Price | None:
    if offer.sku:
        r = client.get(f"https://api.bestbuy.com/v1/products/{quote(offer.sku)}.json",
                       params={"apiKey": key, "show": BESTBUY_FIELDS})
        if r.status_code == 404:
            return None
        r.raise_for_status()
        items = [r.json()]
    else:
        words = [w for w in re.findall(r"[\w+]+", offer.query) if w]
        if not words:
            return None
        q = "&".join(f"search={quote(w)}" for w in words)
        r = client.get(f"https://api.bestbuy.com/v1/products(({q}))",
                       params={"apiKey": key, "show": BESTBUY_FIELDS, "format": "json", "pageSize": 20,
                               "sort": "salePrice.asc"})
        r.raise_for_status()
        items = r.json().get("products", [])
    best = None
    for it in items:
        name = it.get("name", "")
        if offer.match and not re.search(offer.match, name, re.I):
            continue
        if offer.exclude and re.search(offer.exclude, name, re.I):
            continue
        if it.get("salePrice") is None:
            continue
        p = Price(price=float(it["salePrice"]), regular=it.get("regularPrice"), url=it.get("url", ""),
                  title=name, available=bool(it.get("onlineAvailability", True)))
        if best is None or (p.available, -p.price) > (best.available, -best.price):
            best = p
    return best


def record_price(state: dict, now: datetime, device: Device, offer: Offer, p: Price, L: dict,
                 currency: str, store_name: str) -> None:
    key = f"{device.id}|{offer.key}"
    rec = state["prices"].setdefault(key, {"device": device.id, "store": offer.store, "option": offer.option,
                                           "currency": currency, "history": []})
    rec.update({"device": device.id, "store": offer.store, "option": offer.option or p.title,
                "currency": currency, "url": p.url, "title": p.title, "regular": p.regular,
                "available": p.available, "checked": _iso(now)})
    hist = rec["history"]
    day = now.date().isoformat()
    old = hist[-1][1] if hist else None
    low_before = min((h[1] for h in hist), default=None)
    if hist and hist[-1][0] == day:
        hist[-1][1] = p.price
    else:
        hist.append([day, p.price])
    cutoff = (now.date() - timedelta(days=HISTORY_DAYS)).isoformat()
    rec["history"] = [h for h in hist if h[0] >= cutoff]
    if old is None or abs(old - p.price) < 0.005:
        return
    fields = {"device": device.name, "option": rec["option"] or device.name, "store": store_name,
              "old": money(old, currency), "new": money(p.price, currency)}
    link = {"device_id": device.id}
    if p.price < old:
        if low_before is not None and p.price < low_before - 0.005:
            add_change(state, now, "new_low", L["change_low"].format(**fields), **link)
        else:
            add_change(state, now, "price_drop", L["change_drop"].format(**fields), **link)
    else:
        add_change(state, now, "price_rise", L["change_rise"].format(**fields), **link)


STORE_NAMES = {"steam": "Steam", "bestbuy": "Best Buy"}


def track_prices(state: dict, cfg: TrackerConfig, client: httpx.Client, now: datetime) -> None:
    L = cfg.L
    offers = [(d, o) for d in cfg.devices for o in d.offers]
    steam = [(d, o) for d, o in offers if o.store == "steam"]
    if steam:
        try:
            options = steam_options(client, cfg.country)
            chosen = [(d, o, pick_steam(options, o)) for d, o in steam]
            try:
                regular = steam_regular(client, cfg.country, [c["packageid"] for _, _, c in chosen if c])
            except (httpx.HTTPError, ValueError, KeyError) as e:
                log.warning("steam packagedetails: %s", e)
                regular = {}
            found = 0
            for d, o, c in chosen:
                if not c:
                    log.warning("steam: no purchase option matches %s (%s)", d.id, o.match)
                    continue
                found += 1
                p = Price(price=c["price"], regular=regular.get(c["packageid"]),
                          url="https://store.steampowered.com/steamdeck", title=c["text"])
                record_price(state, now, d, o, p, L, cfg.currency, "Steam")
            _source(state, "steam", now, found > 0, found,
                    "" if found else "no purchase option matched")
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            _source(state, "steam", now, False, 0, _scrub(f"{type(e).__name__}: {e}"))
            log.warning("steam prices failed: %s", _scrub(str(e)))

    bb = [(d, o) for d, o in offers if o.store == "bestbuy"]
    key = os.environ.get("BESTBUY_API_KEY", "").strip()
    if bb and not key:
        _source(state, "bestbuy", now, False, 0, "BESTBUY_API_KEY is not set")
    elif bb:
        found, errors = 0, []
        for d, o in bb:
            try:
                p = bestbuy_price(client, o, key)
                time.sleep(0.25)   # Best Buy allows 5 calls a second
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
                errors.append(_scrub(f"{d.id}: {type(e).__name__}: {e}"))
                continue
            if p:
                found += 1
                record_price(state, now, d, o, p, L, cfg.currency, "Best Buy")
        _source(state, "bestbuy", now, found > 0 or not errors, found, "; ".join(errors))


# --------------------------------------------------------------------------- firmware

def github_releases(client: httpx.Client, repo: str) -> list[dict]:
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = client.get(f"https://api.github.com/repos/{repo}/releases", params={"per_page": 20}, headers=headers)
    r.raise_for_status()
    out = []
    for rel in r.json():
        if rel.get("draft"):
            continue
        out.append({"id": str(rel.get("id")), "version": rel.get("tag_name") or rel.get("name") or "",
                    "title": (rel.get("name") or rel.get("tag_name") or "").strip(),
                    "url": rel.get("html_url", ""), "published": rel.get("published_at") or rel.get("created_at") or "",
                    "prerelease": bool(rel.get("prerelease"))})
    return out


def feed_releases(client: httpx.Client, url: str, match: str) -> list[dict]:
    import feedparser

    r = client.get(url)
    r.raise_for_status()
    parsed = feedparser.parse(r.content)
    out = []
    for e in parsed.entries:
        title = (e.get("title") or "").strip()
        if match and not re.search(match, title, re.I):
            continue
        when = e.get("published_parsed") or e.get("updated_parsed")
        published = _iso(datetime(*when[:6], tzinfo=timezone.utc)) if when else ""
        link = e.get("link", "")
        out.append({"id": e.get("id") or link or title, "version": title, "title": title, "url": link,
                    "published": published, "prerelease": bool(re.search(r"\b(beta|preview)\b", title, re.I))})
    return out


def _stale_firmware_change(c: dict) -> bool:
    at, src = _parse(c.get("at", "")), _parse(c.get("at_source", ""))
    return c.get("kind") == "firmware" and bool(at and src) and at - src > timedelta(days=FIRST_RUN_RECENT_DAYS)


def track_firmware(state: dict, cfg: TrackerConfig, client: httpx.Client, now: datetime) -> None:
    L = cfg.L
    state["changes"] = [c for c in state["changes"] if not _stale_firmware_change(c)]
    for c in state["changes"]:   # lines written before the name was dropped from the version
        for fw in cfg.firmware:
            if c.get("kind") == "firmware" and c["text"].startswith(f"{fw.name} {fw.name} "):
                c["text"] = c["text"][len(fw.name) + 1:]
    for fw in cfg.firmware:
        name = f"firmware:{fw.id}"
        try:
            if fw.github:
                rels = github_releases(client, fw.github)
            elif fw.feed:
                rels = feed_releases(client, fw.feed, fw.match)
            else:
                continue
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            _source(state, name, now, False, 0, _scrub(f"{type(e).__name__}: {e}"))
            log.warning("%s failed: %s", name, _scrub(str(e)))
            continue
        if not fw.prereleases:
            rels = [r for r in rels if not r["prerelease"]]
        rels.sort(key=lambda r: r["published"], reverse=True)
        known = state["firmware"].get(fw.id)
        seen = {r["id"] for r in known["releases"]} if known else set()
        recent = _iso(now - timedelta(days=FIRST_RUN_RECENT_DAYS))
        for r in reversed(rels):
            # Only fresh releases are news: an old one that drops out of the kept window and comes back
            # from the API must not be announced again.
            is_new = r["published"] >= recent and (r["id"] not in seen if known else True)
            if is_new:
                version = r["version"] or r["title"]
                if version.lower().startswith(fw.name.lower()):
                    version = version[len(fw.name):].strip()   # "SteamOS 3.9.8" -> "3.9.8"
                add_change(state, now, "firmware",
                           L["change_firmware"].format(firmware=fw.name, version=version),
                           firmware_id=fw.id, url=r["url"], at_source=r["published"])
        merged = {r["id"]: r for r in (known["releases"] if known else [])}
        merged.update({r["id"]: r for r in rels})
        keep = sorted(merged.values(), key=lambda r: r["published"], reverse=True)[:RELEASES_KEPT]
        state["firmware"][fw.id] = {"releases": keep, "checked": _iso(now)}
        _source(state, name, now, True, len(rels))
        time.sleep(0.2)


# --------------------------------------------------------------------------- games

def deck_status(client: httpx.Client, appid: int) -> int:
    r = client.get("https://store.steampowered.com/saleaction/ajaxgetdeckappcompatibilityreport",
                   params={"nAppID": appid, "l": "english"})
    r.raise_for_status()
    res = r.json().get("results") or {}
    return int(res.get("resolved_category", 0) or 0)


def track_games(state: dict, cfg: TrackerConfig, client: httpx.Client, now: datetime) -> None:
    if not cfg.games.steam_deck:
        return
    L = cfg.L
    meta = state["games_meta"]
    fetched = _parse(meta.get("top_fetched", ""))
    if not fetched or now - fetched > timedelta(hours=20):   # SteamSpy refreshes once a day
        try:
            r = client.get("https://steamspy.com/api.php", params={"request": "top100in2weeks"})
            r.raise_for_status()
            rows = sorted(r.json().values(), key=lambda g: -(g.get("ccu") or 0))
            meta["top"] = [{"appid": int(g["appid"]), "name": g.get("name", ""), "ccu": g.get("ccu") or 0,
                            "developer": g.get("developer", "")} for g in rows]
            meta["top_fetched"] = _iso(now)
            _source(state, "steamspy", now, True, len(rows))
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            _source(state, "steamspy", now, False, 0, f"{type(e).__name__}: {e}")
    top = meta.get("top", [])[: cfg.games.top]
    games = state["games"]
    stale = now - timedelta(days=cfg.games.recheck_days)
    todo = [g for g in top if (_parse(games.get(str(g["appid"]), {}).get("checked", "")) or datetime.min.replace(tzinfo=timezone.utc)) < stale]
    done, errors = 0, 0
    for g in todo[: cfg.games.checks_per_run]:
        rec = games.setdefault(str(g["appid"]), {"name": g["name"]})
        try:
            status = deck_status(client, g["appid"])
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            errors += 1
            continue
        finally:
            time.sleep(0.5)
        old = rec.get("deck")
        if old is not None and old != status:
            add_change(state, now, "deck", L["change_deck"].format(
                game=g["name"], status=L[f"deck_{status}"], old=L[f"deck_{old}"]),
                appid=g["appid"])
        rec.update({"name": g["name"], "deck": status, "checked": _iso(now)})
        done += 1
    if todo or errors:
        _source(state, "deck", now, done > 0 or not todo, done, f"{errors} failed" if errors else "")


# --------------------------------------------------------------------------- calendar

WIKIDATA_SPARQL = """
SELECT ?item ?itemLabel ?date ?precision ?makerLabel WHERE {{
  {{ VALUES ?classname {{ "handheld game console"@en "handheld gaming PC"@en "handheld video game console"@en }}
     ?class rdfs:label ?classname . ?item wdt:P31/wdt:P279? ?class . }}
  UNION {{ VALUES ?name {{ {names} }} ?item rdfs:label ?name . }}
  VALUES (?p ?psv) {{ (p:P577 psv:P577) (p:P571 psv:P571) }}
  ?item ?p ?st . ?st ?psv ?v . ?v wikibase:timeValue ?date ; wikibase:timePrecision ?precision .
  OPTIONAL {{ ?item wdt:P176 ?maker }}
  FILTER(?date >= "{since}T00:00:00Z"^^xsd:dateTime)
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
}} LIMIT 1000
"""


def wikidata_dates(client: httpx.Client, since: date, names: list[str] | None = None) -> list[dict]:
    """Release dates of handheld consoles, and of the configured devices found by their English name."""
    quoted = " ".join(json.dumps(n) + "@en" for n in (names or []) if n) or '"-"@en'
    r = client.get("https://query.wikidata.org/sparql",
                   params={"query": WIKIDATA_SPARQL.format(since=since.isoformat(), names=quoted), "format": "json"},
                   headers={"Accept": "application/sparql-results+json"}, timeout=60)
    r.raise_for_status()
    best: dict[str, dict] = {}
    bindings = r.json()["results"]["bindings"]
    log.info("wikidata: %d rows", len(bindings))
    for b in bindings:
        qid = b["item"]["value"].rsplit("/", 1)[-1]
        label = b.get("itemLabel", {}).get("value", qid)
        if re.fullmatch(r"Q\d+", label):
            continue   # no English name
        prec = int(b.get("precision", {}).get("value", 11))
        when = b["date"]["value"][:10]
        if prec < 9:
            continue   # decade or vaguer
        shown = when[:4] if prec == 9 else when[:7] if prec == 10 else when
        item = {"id": qid, "name": label, "date": when, "shown": shown, "precision": prec,
                "maker": b.get("makerLabel", {}).get("value", ""),
                "url": f"https://www.wikidata.org/wiki/{qid}", "source": "Wikidata"}
        if qid not in best or item["precision"] > best[qid]["precision"] or (
                item["precision"] == best[qid]["precision"] and item["date"] < best[qid]["date"]):
            best[qid] = item
    return list(best.values())


def track_calendar(state: dict, cfg: TrackerConfig, client: httpx.Client, now: datetime) -> None:
    if not cfg.calendar.wikidata:
        return
    meta = state["calendar_meta"]
    fetched = _parse(meta.get("fetched", ""))
    query = hashlib.sha1((WIKIDATA_SPARQL + "|".join(d.name for d in cfg.devices)).encode()).hexdigest()[:10]
    if fetched and meta.get("query") == query and now - fetched < timedelta(hours=cfg.calendar.recheck_hours):
        return
    try:
        items = wikidata_dates(client, cfg.calendar.since, [d.name for d in cfg.devices])
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        _source(state, "wikidata", now, False, 0, f"{type(e).__name__}: {e}")
        return
    if not items:
        _source(state, "wikidata", now, False, 0, "the query found no release dates")
        return
    L = cfg.L
    cal = state["calendar"]
    first = not cal
    for it in items:
        old = cal.get(it["id"])
        if not first and old is None:
            add_change(state, now, "date", L["change_new_date"].format(device=it["name"], new=it["shown"]),
                       url=it["url"])
        elif old and old.get("shown") != it["shown"]:
            add_change(state, now, "date", L["change_date"].format(device=it["name"], old=old["shown"], new=it["shown"]),
                       url=it["url"])
        cal[it["id"]] = it
    meta["fetched"] = _iso(now)
    meta["query"] = query   # a changed query fetches again at once
    _source(state, "wikidata", now, True, len(items))


# --------------------------------------------------------------------------- stage

def client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, follow_redirects=True, transport=transport,
                        headers={"User-Agent": config.user_agent()})


def track(state: dict, cfg: TrackerConfig, now: datetime, transport: httpx.BaseTransport | None = None) -> dict:
    if not state.get("started"):
        state["started"] = _iso(now)
    with client(transport) as c:
        for step in (track_prices, track_firmware, track_games, track_calendar):
            try:
                step(state, cfg, c, now)
            except Exception:   # one broken source must never stop the others or the build
                log.exception("tracker step %s failed", step.__name__)
    state["updated"] = _iso(now)
    return state


def main(transport: httpx.BaseTransport | None = None) -> None:
    if not enabled():
        log.info("no config/tracker.yml: nothing to track")
        return
    logging.getLogger("httpx").setLevel(logging.WARNING)
    from .models import utcnow

    cfg = load_config()
    state = track(load_state(), cfg, utcnow(), transport)
    save_state(state)
    bad = [f"{k} ({v['error']})" for k, v in state["sources"].items() if not v["ok"]]
    log.info("tracked %d prices, %d firmware, %d games; %d changes; failing: %s",
             len(state["prices"]), len(state["firmware"]), len(state["games"]), len(state["changes"]),
             ", ".join(bad) or "none")
