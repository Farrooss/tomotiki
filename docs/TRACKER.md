# Data pages: prices, firmware, game ratings and release dates

A site can carry data pages beside its news: device prices with price history and the lowest
price tracked, firmware releases, Valve's Steam Deck rating for the most played Steam games, and
release dates. They switch on when `config/tracker.yml` exists. Delete the file and the pages,
`api/` and `llms.txt` disappear on the next build.

Everything is collected by the `track` stage on each pipeline run. No page text is written by a
person or an AI model: every sentence comes from a fixed template filled with numbers and names
from the sources below. A starting file for a handheld gaming site is in
`examples/tracker-handhelds.yml`.

## What it builds

| Page | What it shows |
|---|---|
| `devices/` | Every device with its best current price, lowest tracked price and newest firmware |
| `devices/<id>/` | One device: offers, price chart, release date, firmware, matching news stories |
| `changes/` | Price drops, rises, new lows, firmware releases, rating and date changes |
| `firmware/` | Newest releases of each firmware and which devices it runs on |
| `games/` | Most played Steam games and their Steam Deck rating |
| `calendar/` | Upcoming and recent release dates |
| `data/` | The JSON files, the sources and whether each one worked on the last run |

The news pages get three small boxes in the side rail (price drops, firmware, coming soon) and a
Devices link in the menu.

For AI assistants and other programs: `api/index.json`, `api/devices.json`, `api/devices/<id>.json`,
`api/changes.json`, `api/firmware.json`, `api/games.json`, `api/calendar.json`, `api/sources.json`,
plus `llms.txt` at the site root and Product / Dataset JSON-LD on the pages.

## Sources

Only sources whose terms allow this use are read, at a polite rate.

| Source | Used for | Key |
|---|---|---|
| Steam store API (`appdetails`, `packagedetails`) | Steam Deck prices | none |
| Steam news RSS | SteamOS updates | none |
| Steam Deck compatibility report | Deck ratings | none |
| SteamSpy `top100in2weeks` | which games to rate | none |
| Best Buy Products API | prices of other PC handhelds | `BESTBUY_API_KEY` |
| GitHub Releases API | community firmware | `GITHUB_TOKEN` (optional, raises the rate limit) |
| Wikidata SPARQL (CC0) | release dates | none |

Not used, on purpose: maker web stores whose terms forbid scraping, ProtonDB (its robots.txt
blocks AI crawlers), RAWG (no redistribution). Android and Linux handhelds therefore have no
prices unless a store with an API sells them.

Steam data is shown under Valve's Steam Web API terms: no Valve endorsement is implied, and links
to Steam are plain links.

## tracker.yml

```yaml
currency: USD
country: us            # Steam store region
affiliate:             # optional link templates; {url} or {url_encoded} is the store's own link
  bestbuy: ""
  steam: ""
devices:
  - id: steam-deck-oled        # used in the page address
    name: Steam Deck OLED
    maker: Valve
    kind: PC                   # PC, Android, Linux… (groups the devices page)
    released: 2023-11-16       # optional; otherwise taken from Wikidata by name
    aliases: ['steam deck']    # regexes that find the device in news stories
    compat: steam_deck         # shows the Steam Deck games list on its page
    firmware: [steamos]        # ids from the firmware list
    offers:
      - {store: steam, option: 512 GB OLED, match: '512 GB OLED', exclude: 'w/o PSU'}
      - {store: bestbuy, query: 'Lenovo Legion Go 2', match: 'Legion Go 2', exclude: 'case|cover'}
      - {store: bestbuy, sku: '6588542'}   # or a fixed Best Buy SKU
firmware:
  - {id: steamos, name: SteamOS, official: true, feed: 'https://store.steampowered.com/feeds/news/app/1675200/', match: 'steamos'}
  - {id: bazzite, name: Bazzite, github: ublue-os/bazzite}
games: {steam_deck: true, top: 60, checks_per_run: 25, recheck_days: 7}
calendar: {wikidata: true, since: 2023-01-01}
labels: {}             # override any page text (see LABELS in tomopress/tracker.py)
```

`match` and `exclude` are case-insensitive regexes on the store's own product name (for Steam, the
purchase option text). An offer key is the store plus the SKU, `match`, `query` or `option`, in
that order; changing it starts a new price history.

## Keys

Keys are read from the environment and never written to `data/` or the site. In GitHub Actions,
pass them to the "Run pipeline" step:

```yaml
env:
  GITHUB_TOKEN: ${{ github.token }}
  BESTBUY_API_KEY: ${{ secrets.BESTBUY_API_KEY }}
```

Without `BESTBUY_API_KEY` the Best Buy offers are skipped and `data/` says so.

## State

`data/tracker.json` keeps the price history (one point a day, 800 days), the newest firmware
releases, ratings, dates and the last 400 changes. CI commits it with the rest of `data/`. Don't
edit it by hand.
