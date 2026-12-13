"""The tracker stage (prices, firmware, Steam Deck ratings, release dates) and its data pages.

Every source is faked with httpx.MockTransport, so nothing here touches the network.
"""

import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from tomopress import build, config, store, tracker, tracker_build

from tests.conftest import EXAMPLE, REPO, use_config
from tests.test_build import load_fixture_articles, load_fixture_stories

NOW = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)

SITE = """
name: Handheld Wire
tagline: Handheld gaming news
base_url: https://handhelds.example.com
"""

TRACKER = """
currency: USD
devices:
  - id: steam-deck-oled
    name: Steam Deck OLED
    maker: Valve
    kind: PC
    released: 2023-11-16
    aliases: ['steam deck']
    compat: steam_deck
    firmware: [steamos, bazzite]
    offers:
      - {store: steam, option: 512 GB OLED, match: '512 GB OLED', exclude: 'w/o PSU'}
  - id: rog-ally-x
    name: ROG Ally X
    maker: ASUS
    kind: PC
    aliases: ['ally x']
    firmware: [bazzite]
    offers:
      - {store: bestbuy, option: 1 TB, query: 'ROG Ally X', match: 'Ally X', exclude: 'case'}
  - id: trimui-brick
    name: TrimUI Brick
    maker: TrimUI
    kind: Linux
    firmware: [nextui]
firmware:
  - {id: steamos, name: SteamOS, official: true, feed: 'https://store.steampowered.com/feeds/news/app/1675200/', match: 'steamos'}
  - {id: bazzite, name: Bazzite, github: ublue-os/bazzite}
  - {id: nextui, name: NextUI, github: LoveRetro/NextUI}
games:
  steam_deck: true
  top: 3
  checks_per_run: 2
calendar:
  wikidata: true
  since: 2024-01-01
affiliate:
  bestbuy: "https://aff.example.com/?u={url_encoded}"
"""


class Sources:
    """A fake internet: every source the tracker reads, with prices that tests can change."""

    def __init__(self):
        self.oled = 54900        # cents
        self.bestbuy = 799.99
        self.bazzite = [("101", "43.20261201", "2026-12-01T10:00:00Z")]
        self.deck = {1: 3, 2: 2, 3: 1}
        self.calls: list[str] = []
        self.fail: set[str] = set()

    def __call__(self, req: httpx.Request) -> httpx.Response:
        host, path, q = req.url.host, req.url.path, dict(req.url.params)
        self.calls.append(f"{host}{path}")
        if host in self.fail:
            return httpx.Response(503)
        if path == "/api/appdetails":
            subs = [{"packageid": 946113, "option_text": "Steam Deck 512 GB OLED - $549.00",
                     "price_in_cents_with_discount": self.oled},
                    {"packageid": 1186054, "option_text": "Steam Deck 512 GB OLED w/o PSU - $529.00",
                     "price_in_cents_with_discount": 52900}]
            return httpx.Response(200, json={"1675200": {"success": True, "data": {
                "type": "hardware", "package_groups": [{"subs": subs}]}}})
        if path == "/api/packagedetails":
            return httpx.Response(200, json={"946113": {"success": True, "data": {"price": {"initial": 54900}}}})
        if host == "api.bestbuy.com":
            assert q.get("apiKey") == "bb-secret"
            return httpx.Response(200, json={"products": [
                {"sku": 1, "name": "ASUS ROG Ally X case", "salePrice": 39.99, "url": "https://www.bestbuy.com/case"},
                {"sku": 2, "name": "ASUS ROG Ally X 1TB", "salePrice": self.bestbuy, "regularPrice": 799.99,
                 "url": "https://www.bestbuy.com/site/ally-x/2.p", "onlineAvailability": True}]})
        if host == "api.github.com":
            repo = path.split("/")[3]
            rels = self.bazzite if repo == "bazzite" else [("201", "v6.4", "2025-06-01T00:00:00Z")]
            return httpx.Response(200, json=[
                {"id": i, "tag_name": tag, "name": tag, "html_url": f"https://github.com/x/{repo}/releases/{tag}",
                 "published_at": when, "draft": False, "prerelease": False} for i, tag, when in rels]
                + [{"id": 999, "tag_name": "testing", "draft": False, "prerelease": True,
                    "published_at": "2026-12-02T00:00:00Z"}])
        if path.startswith("/feeds/news"):
            return httpx.Response(200, text="""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
              <item><title>SteamOS 3.7.20 Released</title><link>https://store.steampowered.com/news/1</link>
                <guid>n1</guid><pubDate>Mon, 30 Nov 2026 18:00:00 GMT</pubDate></item>
              <item><title>Weekend sale</title><link>https://store.steampowered.com/news/2</link>
                <guid>n2</guid><pubDate>Tue, 01 Dec 2026 18:00:00 GMT</pubDate></item>
            </channel></rss>""")
        if host == "steamspy.com":
            return httpx.Response(200, json={str(i): {"appid": i, "name": f"Game {i}", "ccu": 100 - i,
                                                      "developer": "Dev"} for i in (1, 2, 3)})
        if path.endswith("ajaxgetdeckappcompatibilityreport"):
            return httpx.Response(200, json={"success": 1, "results": {
                "resolved_category": self.deck[int(q["nAppID"])]}})
        if host == "query.wikidata.org":
            return httpx.Response(200, json={"results": {"bindings": [
                {"item": {"value": "http://www.wikidata.org/entity/Q1"}, "itemLabel": {"value": "Steam Deck OLED"},
                 "date": {"value": "2023-11-16T00:00:00Z"}, "precision": {"value": "11"}},
                {"item": {"value": "http://www.wikidata.org/entity/Q2"}, "itemLabel": {"value": "Future Handheld"},
                 "date": {"value": "2027-03-01T00:00:00Z"}, "precision": {"value": "10"}},
                {"item": {"value": "http://www.wikidata.org/entity/Q3"}, "itemLabel": {"value": "Q3"},
                 "date": {"value": "2026-01-01T00:00:00Z"}, "precision": {"value": "11"}}]}})
        return httpx.Response(404)


@pytest.fixture
def tracked(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ROOT", tmp_path)
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    monkeypatch.setattr(store, "SITE", tmp_path / "site")
    monkeypatch.setattr(tracker.time, "sleep", lambda s: None)
    monkeypatch.setenv("BESTBUY_API_KEY", "bb-secret")
    cfg_dir = tmp_path / "config"
    shutil.copytree(EXAMPLE, cfg_dir)
    (cfg_dir / "tracker.yml").write_text(TRACKER)
    monkeypatch.setenv("TOMOPRESS_CONFIG", str(cfg_dir))
    config.reset()
    return Sources()


def run(src: Sources, when: datetime) -> dict:
    cfg = tracker.load_config()
    state = tracker.track(tracker.load_state(), cfg, when, httpx.MockTransport(src))
    tracker.save_state(state)
    return state


def kinds(state: dict) -> list[str]:
    return [c["kind"] for c in state["changes"]]


def test_off_without_tracker_yml(tmp_path, monkeypatch):
    use_config(monkeypatch, tmp_path / "config", SITE)
    assert not tracker.enabled()
    assert tracker_build.prepare([], NOW, "https://x.example") is None


def test_examples_load():
    cfg = tracker.load_config(REPO / "examples" / "tracker-handhelds.yml")
    assert len(cfg.devices) >= 10
    assert all(f in cfg.firmware_by_id() for d in cfg.devices for f in d.firmware)


def test_config_rejects_unknown_firmware(tracked):
    tracker.config_path().write_text("devices:\n  - {id: a, name: A, firmware: [nope]}\n")
    with pytest.raises(config.ConfigError, match="unknown firmware"):
        tracker.load_config()


def test_first_run_records_prices_and_recent_firmware(tracked):
    state = run(tracked, NOW)
    oled = state["prices"]["steam-deck-oled|steam:512 GB OLED"]
    assert oled["history"] == [["2026-12-02", 549.0]]
    assert oled["regular"] == 549.0
    ally = state["prices"]["rog-ally-x|bestbuy:Ally X"]
    assert ally["history"][-1][1] == 799.99 and "case" not in ally["title"]
    # Recent releases count as news on the first fetch, old ones and prereleases do not.
    fw = [c["text"] for c in state["changes"] if c["kind"] == "firmware"]
    assert any("Bazzite" in t for t in fw) and any("SteamOS 3.7.20" in t for t in fw)
    assert not any("NextUI" in t for t in fw)
    assert [r["version"] for r in state["firmware"]["steamos"]["releases"]] == ["SteamOS 3.7.20 Released"]
    assert "testing" not in json.dumps(state["firmware"])
    # Only checks_per_run Deck reports per run; Wikidata items without an English name are dropped.
    assert len(state["games"]) == 2
    assert set(state["calendar"]) == {"Q1", "Q2"}
    assert state["calendar"]["Q2"]["shown"] == "2027-03"
    assert "price_drop" not in kinds(state)
    assert all(v["ok"] for v in state["sources"].values())


def test_price_drop_new_low_and_rise(tracked):
    run(tracked, NOW)
    tracked.oled = 49900
    state = run(tracked, NOW + timedelta(days=1))
    assert kinds(state).count("new_low") == 1
    tracked.oled = 52900
    state = run(tracked, NOW + timedelta(days=2))
    assert "price_rise" in kinds(state)
    tracked.oled = 51900   # lower than yesterday, not the lowest ever
    state = run(tracked, NOW + timedelta(days=3))
    assert "price_drop" in kinds(state)
    hist = state["prices"]["steam-deck-oled|steam:512 GB OLED"]["history"]
    assert [h[1] for h in hist] == [549.0, 499.0, 529.0, 519.0]
    # Two checks on one day keep one point.
    state = run(tracked, NOW + timedelta(days=3, hours=2))
    assert len(state["prices"]["steam-deck-oled|steam:512 GB OLED"]["history"]) == 4


def test_new_firmware_and_deck_change(tracked):
    run(tracked, NOW)
    tracked.bazzite = tracked.bazzite + [("102", "43.20261215", "2026-12-15T10:00:00Z")]
    tracked.deck[1] = 2
    state = run(tracked, NOW + timedelta(days=13))
    fw = [c for c in state["changes"] if c["kind"] == "firmware"]
    assert fw[0]["text"].count("43.20261215") == 1
    assert sum("43.20261201" in c["text"] for c in fw) == 1   # not announced twice
    deck = [c for c in state["changes"] if c["kind"] == "deck"]
    assert deck and "Game 1" in deck[0]["text"]


def test_broken_source_and_missing_key(tracked, monkeypatch):
    monkeypatch.delenv("BESTBUY_API_KEY")
    tracked.fail = {"api.github.com"}
    state = run(tracked, NOW)
    assert state["sources"]["bestbuy"]["error"] == "BESTBUY_API_KEY is not set"
    assert not state["sources"]["firmware:bazzite"]["ok"]
    assert state["prices"]["steam-deck-oled|steam:512 GB OLED"]["history"]   # the rest still ran
    assert "bb-secret" not in tracker.state_path().read_text()


def test_scrub_hides_keys(monkeypatch):
    monkeypatch.setenv("BESTBUY_API_KEY", "abc123")
    assert "abc123" not in tracker._scrub("GET https://api.bestbuy.com/v1/x?apiKey=abc123&show=sku failed")


def test_data_pages_api_and_llms(tracked):
    run(tracked, NOW)
    tracked.oled = 49900
    run(tracked, NOW + timedelta(hours=30))
    out = store.SITE
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW + timedelta(hours=31))
    for page in ("devices", "devices/steam-deck-oled", "devices/trimui-brick", "changes", "firmware",
                 "games", "calendar", "data"):
        assert (out / page / "index.html").is_file(), page
    device = (out / "devices" / "steam-deck-oled" / "index.html").read_text()
    assert "$499" in device and "<svg" in device and '"@type": "Product"' in device
    assert "lowest" in device.lower()
    ally = (out / "devices" / "rog-ally-x" / "index.html").read_text()
    assert "aff.example.com" in ally and 'rel="sponsored' in ally
    api = json.loads((out / "api" / "devices.json").read_text())
    oled = next(d for d in api["devices"] if d["id"] == "steam-deck-oled")
    assert oled["offers"][0]["price"] == 499.0 and oled["offers"][0]["lowest_tracked"] == 499.0
    for name in ("index", "changes", "firmware", "games", "calendar", "sources"):
        json.loads((out / "api" / f"{name}.json").read_text())
    assert json.loads((out / "api" / "devices" / "trimui-brick.json").read_text())["id"] == "trimui-brick"
    llms = (out / "llms.txt").read_text()
    assert "api/devices.json" in llms
    home = (out / "index.html").read_text()
    assert 'href="devices/"' in home or "devices/" in home
    assert "bb-secret" not in "".join(p.read_text() for p in out.rglob("*.json"))


def test_pages_removed_when_tracking_stops(tracked):
    run(tracked, NOW)
    out = store.SITE
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW)
    assert (out / "devices").is_dir()
    tracker.config_path().unlink()
    build.build(load_fixture_stories(), load_fixture_articles(), out, NOW)
    assert not (out / "devices").exists() and not (out / "api").exists() and not (out / "llms.txt").exists()


def test_track_stage_runs_from_the_cli(tracked, monkeypatch):
    from tomopress import __main__ as cli

    monkeypatch.setattr(tracker, "client", lambda transport=None: httpx.Client(transport=httpx.MockTransport(tracked)))
    cli.run_stage("track")
    assert tracker.state_path().is_file()
    for stage in cli.STAGES:
        __import__(f"tomopress.{cli.MODULES.get(stage, stage)}")


def test_old_release_beyond_kept_window_is_not_news(tracked, monkeypatch):
    monkeypatch.setattr(tracker, "RELEASES_KEPT", 1)
    tracked.bazzite = [("101", "old", "2025-01-01T00:00:00Z"), ("102", "new", "2026-12-01T00:00:00Z")]
    run(tracked, NOW)
    state = run(tracked, NOW + timedelta(hours=2))
    texts = [c["text"] for c in state["changes"] if c["kind"] == "firmware"]
    assert not any("old" in t for t in texts)
    state["changes"].append({"at": "2026-12-02T20:00:00Z", "kind": "firmware", "text": "stale",
                             "at_source": "2026-01-01T00:00:00Z"})
    tracker.save_state(state)
    state = run(tracked, NOW + timedelta(hours=3))
    assert "stale" not in [c["text"] for c in state["changes"]]
