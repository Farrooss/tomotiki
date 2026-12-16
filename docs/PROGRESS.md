# Progress log

Newest first. Each entry: date, what changed, state, next steps. Keep "Next steps" current —
it is what the next Claude session starts from.

## Current state (2026-12-03)
- **Pipeline works end to end locally**: `uv run python -m tomotiki run` → 143 feeds, ~1,800 articles
  in the 48h window, ~200 ranked stories, site in `site/` (~12s; first run ~45s to embed everything).
- 84 tests pass (`uv run pytest`). CI: `test.yml` on every push; `update.yml` every 2 hours (owner's choice 2026-12-03; was 15 min) +
  on push → runs the pipeline, commits `data/*.json`, deploys `site/` to GitHub Pages
  (https://farrooss.github.io/tomotiki/). Pages is enabled with build type "workflow".
- Rewrite stage is ready but **inactive until the owner adds the `ANTHROPIC_API_KEY` repo secret**
  (default model `claude-haiku-5-5`, est. ~$0.05–0.15/day).

## Next steps
0. ✅ (2026-12-16) tomotiki.app/robots.txt is served by the 2600-ways site Worker: the apex redirect rule
   "tomotiki.app to tech" now skips `/robots.txt` as well as `/2600-ways`. See docs/HOSTING-PLAN.md step 4.
1. ✅ Site is live: first CI run succeeded 2026-12-03 (build 1m35s, deploy 11s) →
   https://farrooss.github.io/tomotiki/. Check `gh run list` for failures each session.
2. ✅ Noisy topics fixed 2026-12-03 (see log). Review `tomotiki/topics.py` rules as new false positives show up.
3. Owner adds the `ANTHROPIC_API_KEY` repo secret to turn on headline rewriting (Haiku 5.5).
   Checked 2026-12-04: still not set (log: `rewrite skipped: no API key`); no headline has ever been rewritten.
   Also: the 10:49 UTC 2026-12-04 update run failed to push its data commit (race with an engine push) yet
   reported success — check later runs commit data; consider pull --rebase + retry in the commit step.
4. Tune clustering on a few days of real data; consider entity-based saga merging (known issue 2).
5. Bump GitHub Actions that target deprecated Node 20 (cache@v4, configure-pages@v5,
   setup-uv@v6, deploy-pages@v4) when newer majors exist.
6. ✅ **Custom domain live 2026-12-07: https://tech.tomotiki.app/**. tomotiki.app registered at Cloudflare (owner's account, auto-renew, expires 2027-12-06).
   DNS: `CNAME tech -> farrooss.github.io`, **DNS only** (grey cloud; GitHub must see it to renew the cert).
   Pages custom domain set via API, HTTPS enforced, cert approved; farrooss.github.io/tomotiki/ 301s to it.
   `base_url` set in config/site.yml. Apex tomotiki.app → tech.tomotiki.app: proxied `A @ 192.0.2.1` placeholder + Cloudflare
   Single Redirect "tomotiki.app to tech" (`https://tomotiki.app/*` → `https://tech.tomotiki.app/${1}`, 301,
   query kept) — verified. Open: owner verifies tomotiki.app at github.com/settings/pages (TXT record).
7. **Blogs section (owner request 2026-12-03):** a small "From the bloggers" section with recent
   posts from well-known tech writers (e.g. Daring Fireball/John Gruber, Stratechery/Ben Thompson,
   Simon Willison, Benedict Evans, Platformer/Casey Newton, One Useful Thing/Ethan Mollick,
   Pragmatic Engineer, Paul Graham, Cory Doctorow/Pluralistic, Molly White, Ed Zitron, Om Malik —
   verify feeds and pick ~15–25). Plan: mark them `kind: blog` in sources.yaml (new optional
   `Source.kind`, default "news"); keep blog posts OUT of clustering/ranking and the outlet counts
   (Stratechery and Platformer are currently weighted news sources — decide which bucket); render
   a compact list (author, post title, age, 1-line summary) in the right rail or below "Also big",
   newest first, one post per author, ~6–8 items, plus a `blogs.html` page. Keep it small and calm.
8. **Visitor stats (planned with owner 2026-12-03): GoatCounter now, Cloudflare server stats later.**
   - Owner signs up at goatcounter.com (site code e.g. `tomotiki`) — the only manual step.
   - Repo variable `TOMOTIKI_ANALYTICS` (empty = no tracking at all); templates add GoatCounter's script only when set.
   - Count page views per page/topic, referrers, countries, devices, and OUTBOUND headline clicks
     (event "outbound: <story id> <source>" via data attributes on headline links) — the click data tells
     whether ranking matches what readers want.
   - No cookies → no consent banner; add a one-line privacy note in the footer; ignore the owner's own visits.
   - Not Google Analytics (cookies + consent banner + heavy — against the calm design).
   - On the Cloudflare move: enable Cloudflare's server-side analytics too (counts RSS readers and script blockers;
     GitHub Pages has no logs). Multi-section: one GoatCounter site per subdomain, or one combined site.
   - Later: optional small ranking boost from clicks (keep minor), weekly summary of top pages/clicks/referrers.
9. **Sections (2026-12-07, merged to `main` the same day):** manutd.tomotiki.app and
   handhelds.tomotiki.app live in `sections/<name>/` (see sections/README.md), built by
   `.github/workflows/sections.yml`. They go live on Cloudflare Workers once the owner adds the
   `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` secrets and merges. Moving tech itself to Cloudflare:
   docs/HOSTING-PLAN.md. Then: tune handhelds' threshold and sources on a few days of data; a hub at tomotiki.app.
10. **tomopress (2026-12-04):** tomotiki now runs on the tomopress template's engine (owner asked to rebase it).
   Engine fixes go to https://github.com/Farrooss/tomopress-template, then come here with Actions → Update engine
   (needs the template public with a release; until then copy the engine paths by hand). See the log entry below.

## Known issues / ideas (pick from here)
0. **RSS out:** only one `feed.xml` (top 30 by rank). Offered to owner: per-topic feeds (`/ai/feed.xml` …)
   and a chronological "latest" feed (ranked feeds drop stories that cool before a reader polls). Feed links
   need `TOMOTIKI_BASE_URL` updated when the custom domain goes live.
1. ~~Topics are noisy~~ — fixed with keyword rules in `tomotiki/topics.py`. Remaining: no music/
   entertainment topic (Spotify stories get weak tags); keyword rules can misfire on idioms ("game changer").
2. **Long sagas split** into several stories (Nvidia hearings appeared as 3). Idea: second merge
   pass on shared strong entities (people/companies + event words), Techmeme-style.
3. Google News stand-in links (Reuters/WSJ/AP/Axios/…) stay `news.google.com/...` URLs; they redirect
   fine but can't be deduped against direct links.
4. Weakest sources to cut if noisy: MarkTechPost, AI Business, Slashdot, Teslarati. `blogs.microsoft.com` is flaky.
5. "Heating up today" groups by topic slug; the mock-up showed named themes ("Nvidia & China").
6. Watch CI timing: cron is best-effort; the `.cache` (fastembed model + embeddings) must restore or each run re-embeds (~35s).

## Log

### 2026-12-16 — tomotiki jobs moved to its own repository (owner request 2026-12-16)
- The jobs board now lives in Farrooss/tomotiki-jobs with its own workflow and ticker. Removed `jobs/`
  and `.github/workflows/jobs.yml` here, and jobs.yml from this ticker. The sister-site links to
  jobs.tomotiki.app stay. The jobs entries below are history; new jobs notes go in that repo.
- It never used the tomopress engine, and tomopress-template had no jobs-only code, so nothing
  there was reverted.

### 2026-12-15 Outside ticker for scheduled runs (branch claude/outside-ticker)
- GitHub kept firing the repo's hourly crons only every 6-12 hours, for all workflows together, so
  tech, manutd, handhelds and startrek went stale (every run that did fire succeeded).
- New `ticker/`: a Cloudflare Worker (tomotiki-ticker) with a Cron Trigger at minute 7 each hour that
  starts update and sections every 2 h and jobs every 3 h via workflow_dispatch. If you change
  update_every_hours, change `ticker/src/index.js` too. GitHub's crons stay as a backup.
- Deployed by `.github/workflows/ticker.yml` on push to main. Needs repo secret DISPATCH_TOKEN
  (fine-grained token, Actions: Read and write, this repo only); the workflow copies it into the Worker.
### 2026-12-15 — tomotiki jobs: quick wins (owner request 2026-12-15, "Do 1 to 6 push and merge")
- Placeholder locations ("BLANK", "N/A") dropped; platform tags only from title/department; skill tags from
  the description only for hands-on disciplines (normalize.tags, clean_location).
- Numbered pages `page/2/`... so every job is reachable without the script; home's "more" link points there.
- Same job posted once per city merged into one listing (collect.merge_locations); old addresses redirect.
- JobPosting markup left out when a job has no place or remote countries; company logo added to it.
- `max_age_days` 365 -> 120; old jobs' pages say they left the list and link to the original.
- Logos from each company's own site (tomojobs/logos.py, cached in .cache/logos); link preview image
  static/og.png (made with Pillow, 1200x630) and summary_large_image cards.

### 2026-12-13 — tomotiki jobs (owner request 2026-12-12)
- New automatic jobs board for the game industry in `jobs/` (own package `tomojobs`, see jobs/README.md),
  workflow `.github/workflows/jobs.yml`, Cloudflare Worker `tomotiki-jobs` at jobs.tomotiki.app.
- The owner does not own tomotiki.com (said so 2026-12-13): the board lives at jobs.tomotiki.app only.
- Sources: public company job boards only (Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee,
  Personio, Teamtailor, Breezy, BambooHR), robots.txt honoured. Big publishers on Workday (EA, Activision,
  Ubisoft, Sony) are not covered; a Workday reader is a possible next step if their terms allow it.
- Added "tomotiki jobs" to every site's sister-sites links.
- Next: watch the weekly discovery for false matches; email alerts and paid listings are off until the owner
  picks a service (config only).

### 2026-12-13 Handhelds: data pages (prices, firmware, Deck ratings, release dates)
- Engine from tomopress-template a5b1593 (+ stage fix): new `track` stage and `config/tracker.yml` (docs/TRACKER.md). Switched on for handhelds only (`sections/handhelds/config/tracker.yml`, 18 devices, 9 firmware).
- Pages: devices/, devices/<id>/, changes/, firmware/, games/, calendar/, data/; JSON under api/; llms.txt; rail boxes on news pages.
- Sources: Steam store API, Steam news RSS, Steam Deck ratings, SteamSpy, GitHub releases, Wikidata. Best Buy needs the `BESTBUY_API_KEY` secret (not set yet). Maker web stores skipped (terms ban scraping), so Android and Linux devices have no prices.
- sections.yml passes `GITHUB_TOKEN` and `BESTBUY_API_KEY` to the pipeline. Affiliate templates are empty in tracker.yml.

### 2026-12-13 "Runs on tomopress" footer link on all sites
- All four site.yml files had `credit: false`; set to `true` (owner asked). The footer now links to the tomopress-template repo. That repo is private, so visitors who are not signed in to it get GitHub's not-found page until it is made public.

### 2026-12-12 Star Trek: only Star Trek stories from general outlets
- Google News outlets (Variety, THR, Den of Geek and the rest) now `require: '(?i)star ?trek'`, which also cleared general TV stories saved before the headline-only search. Live top stories checked: all Star Trek.

### 2026-12-12 — "Sister sites", whole-feed refetch, Star Trek feeds checked
- Owner asked to rename Links: every site.yml now sets `labels:` links / links_intro / links_all
  to "Sister sites" wording (engine default stays "Links").
- Engine (template 6ce877d): after the window widens, collect fetches each feed whole once, so the
  Star Trek switch to 10 days brings in TrekMovie's older posts instead of a 304.
- Archive stage fix (template): a saved story that split in two crashed the optional archive step.
- Star Trek CI check: 4 Substacks (HTTP 403), Strange New Pod (429), Trek Central (43 days quiet)
  and 6 blogs with no post in 60 days paused. 31 news sources and 11 blogs stay on.

### 2026-12-12 — More Star Trek sources and blogs
- Owner asked for more than 14 sources and 2 blogs. Added 4 Trek feeds (Trek Central, MovieWeb,
  ComicBook.com, Giant Freakin Robot), 14 outlets through headline-only Google News searches
  (IGN, /Film, TVLine, TheWrap, EW, Inverse, Space.com, The Mary Sue, Forbes, Newsweek, Game Rant,
  SYFY, Nerdist, Paste) and 20 fan blogs (Ex Astris Scientia, Trek Lit Reviews, Fact Trek, Substacks and more).
- TrekCore's feed moved to blog.trekcore.com/feed/; the old URL had not changed since Dec 3.
- Pace normal -> slow (10-day window): TrekMovie posts about one story a day, so a 4-day window
  showed only 3 of its stories. Feeds that fail CI's source report get paused next.

### 2026-12-12 — Star Trek section, new themes, blogs, links and other outlets on rows
- New section `sections/startrek/` → https://startrek.tomotiki.app/ (Bridge theme, 14 news sources,
  4 fan blogs, 6 topics). Added to the `sections.yml` matrix; the custom-domain route in its
  `wrangler.jsonc` creates the DNS record on first deploy.
- Themes (owner): tech → `terminal`, handhelds → `retro` (new in the template), manutd → `breaking`
  (picked: match-day red with a live bar). Section accent overrides removed so each theme's own
  colours show.
- Engine from the template: `/blogs/` page, Links box and `/links/` page (`config/links.yml`), an
  optional Patreon box (off), and story rows that list the other outlets as links beside the dots.
- Every site has `links.yml` linking all four tomotiki sites, and new `kind: blog` feeds (8 tech,
  3 more manutd, 4 handhelds, 4 startrek). Feeds were not checkable from the build machine: read the
  "Report sources" annotation after the first run and disable any that fail.
### 2026-12-12 (themes)
- Follow-up (27fd271): seven sci-fi inspired themes, all 27 in the gallery: bridge, hyperspace,
  spice, redeye, neon, monolith and grid. Previews with `?theme=<name>`; the sites stay on pulse.
- Follow-up (accb09b): light-mode rank numbers now reach 3:1 and source badges keep dark letters
  in every theme, Pulse light included.
- Engine updated from tomopress-template: themes are data now (`static/themes/<name>.yml`), 20 of
  them (classics, nine news-inspired, four originals, two moonshots: teletext and thermal). See
  docs/THEMES.md (copied from the template).
- All three sites set `theme: pulse` explicitly: tech, manutd and handhelds look the same as
  before (sections keep their accents). Built locally from the committed data and checked.
- tech has `theme_gallery: true`: https://tech.tomotiki.app/themes/ shows every theme, and
  `?theme=<name>` previews one on the live site (only in that browser; links keep the preview).
### 2026-12-07 (late evening: sections live, header fix, cron problem)
- **Sections live:** CLOUDFLARE_API_TOKEN (token "tomotiki-sections-deploy": Workers Scripts/Routes
  edit + DNS edit, no expiry) and CLOUDFLARE_ACCOUNT_ID added as repo secrets. First deploy 21:21 local:
  https://manutd.tomotiki.app/ and https://handhelds.tomotiki.app/ (also
  tomotiki-<section>.farrooss.workers.dev). Custom domains were created by `wrangler deploy` itself.
- **Header at medium widths (engine, template 2db498a):** from 761 to 1200px the tagline now sits under
  the wordmark on every site. It used to sit between wordmark and stats and fell to 1-3 words per line
  at ~770px (5 lines on tech, 22 on handhelds). Full desktop width is unchanged; tech's header is ~40px
  taller at medium widths.
- **handhelds:** gn-emulation `require` no longer contains a bare "azahar": it matched Castellon Costa
  Azahar airport. Azahar emulator stories still pass via "3DS"/"emulator".
- **Domain:** tomotiki.app is the only domain; tomotiki.com mentions removed (the owner does not own it).
- **Scheduled updates are unreliable:** GitHub has fired update.yml's hourly cron only ~3 times a day
  since 2026-12-04 (every 8-9 h), and not at all from 01:48Z to 18:20Z today. Manual runs work. Planned
  fix if it keeps happening: a Cloudflare Worker cron trigger that calls `workflow_dispatch` for
  `update` and `sections` hourly, using a fine-grained GitHub token (Actions: write on this repo only).
### 2026-12-07 (evening: review fixes, merged)
- `sections.yml`: only `main` collects and commits section data. Other branches build from the data
  they already have and upload a preview; before this, branch runs committed data that would have
  conflicted with main's hourly data commits on every merge (and spent API credits on test branches).
- manutd topics: "carrington" removed from Academy (it tagged every protest story as Academy); new
  **Fans** topic (protests, supporters' groups, the 1958, boycotts, banners, ticket prices).
- manutd `exclude` narrowed so club news is not dropped: no plain "car", "instagram", "tiktok",
  "holiday", "dinner", "snapped" or "7/10 to" (player statements, holiday fixtures, "snapped up").
### 2026-12-07 (morning: owner's direction for both sections)
- **handhelds:** "no Nintendo, less mainstream": Android and Linux handhelds (AYN, Retroid, Anbernic,
  Miyoo, TrimUI...), emulation on them, mods and niche devices. Nintendo/Switch/PlayStation sources removed;
  site-wide `exclude` drops Nintendo/console stories unless they are about emulation or an enthusiast
  device. Added CNX Software, Hackaday, Android Police, Android Central and Google News searches for
  Android handhelds, Linux handhelds, emulation (gaming only) and the niche PC makers. New topics.
  After the change: 26 sources (25 ok), 46 stories, led by Anbernic, MANGMI, AYANEO, emulation and Proton news.
- **manutd:** "the team, not tabloid celebrity stories": The Sun and Express paused; site-wide `exclude`
  drops celebrity, cars, partners, reality TV and betting stories; club site weight 2.5. 88 stories.
### 2026-12-07 (sections and the Cloudflare plan)
- docs/HOSTING-PLAN.md: how to move hosting from GitHub Pages to Cloudflare Workers, step by step.
  Code is still merged to `main` here (engine: tomopress-template first); Cloudflare only serves.
- New sections, each the tomopress engine with `TOMOPRESS_ROOT=sections/<name>` (no engine change):
  - **manutd** (Man United): sources and topics from the tomopress football example; red accent;
    threshold 0.78, pace normal. First CI run: 352 articles from 18 sources -> 117 stories.
  - **handhelds** (handheld gaming): 35 sources found by a research pass (23 cited feeds, 12 usual
    CMS paths; 12 big-outlet feeds use `require:` filters, 4 Google News searches) and 8 topics;
    teal accent; threshold 0.78 to start.
  - Logo: the tomotiki wordmark plus the section name; favicon in the section's colours.
- `sections.yml`: hourly, `tomopress due` per section, own Actions cache per section, commits
  `sections/<name>/data/*.json`, deploys with wrangler when the Cloudflare secrets exist (else a notice).
  Branches `ccr-*` / `claude/*` only build from their committed data (no collecting, no data commits);
  with secrets they upload a preview version.
- tomopress SUGGESTIONS gained items 11 (blogs page) and 12 (podcasts with an audio player), owner request.
### 2026-12-04 (evening: editor overrides and archive)
- Took the new tomopress engine from the template (main 8fe46fc) by hand: engine paths
  (tomopress/, templates/, static/, tests/, examples/, pyproject.toml, uv.lock) copied as Update
  engine would, plus `.github/workflows/edit-story.yml` and `.github/ISSUE_TEMPLATE/edit-story.yml`
  (Update engine never copies `.github/`).
- New for tomotiki:
  - **Editor overrides:** optional `config/edits.yml` (pin, hide, headlines, merge, split, block),
    `uv run tomopress edit ...`, and the **Edit a story** issue form, which works from a phone.
    The template's docs/CONFIG.md has the details ("edits.yml").
  - **Daily archive:** the new `archive` stage writes `data/archive-YYYY-MM-DD.json` (committed by the
    existing `data/*.json` step); pages at `/archive/` and `/archive/YYYY-MM-DD/`, footer link,
    sitemap. Days end at midnight UTC: set `timezone:` in config/site.yml to change that.
- 295 tests pass (the template's 297 minus its first-run/setup workflow checks). Archive and build
  ran on a copy of the live data: one run stored 30 stories (48 KB).
### 2026-12-04 (moved onto tomopress)
- At the owner's request ("Rebase tomotiki on tomopress"), the `tomotiki/` package, `templates/`, `static/`,
  `tests/` and `sources.yaml` were replaced by the tomopress template's engine (template `main` at 5906ac3
  plus afc5ac1 on its branch `ccr-938817f4-c9pwb1`: the density option and owner logo files).
  tomotiki's own settings are in `config/`:
  - `site.yml`: name, tagline, fast pace, 2-hour updates, threshold 0.74, `credit: false`. The footer
    link would point at a private repo.
  - `sources.yml`: the same 143 feeds. `topics.yml`: the same 17 topics.
  - `logo.html`, `custom.css`, `favicon.svg`: the "Pulse v1" logo and the `t··` favicon, unchanged.
- `data/*.json` carries over as it is (same schema). The first CI run re-embeds once, because the cache key
  is now `tomopress-cache-`.
- Workflows are now the template's `update.yml` (hourly cron, `tomopress due` skips until 2 h have passed),
  `test.yml`, `update-engine.yml` and `add-source.yml`. `update.yml` still reads the old `TOMOTIKI_MODEL` and
  `TOMOTIKI_BASE_URL` variables if the `TOMOPRESS_*` ones aren't set.
- Side by side with the old build from the same data, the page looks the same at desktop and phone width.
  Small differences come from the template:
  - The header counts configured sources (143), not sources with articles in the window (131).
  - The nav orders topics slightly differently.
  - Some topic chips have different colours (chips use `c-1…c-6`).
  - New: 404 page, sitemap.xml and robots.txt.
- 269 tests pass. Feeds and the embedding model couldn't be fetched from the cloud session, so the first full
  run happens in CI.
- Merged to `main` the same day at the owner's request ("Merge and test"); the template's branch was merged
  to its `main` too.
- First CI run on tomopress (push of 745cb99, 2026-12-04 09:16 UTC): tests, build (2 min 27 s, including the one-off
  re-embed) and deploy passed. It committed data: 2,641 articles from 130 active sources → 200 stories.
### 2026-12-03 (density option)
- Added a Compact / Comfortable / Big control (− / + next to the theme toggle), remembered per browser.
  Owner approved from screenshots; phone placement at the end of the scrolling nav accepted. 94 tests pass.
- Earlier the same day a font refresh (Bricolage Grotesque + Geist) was tried and reverted at the owner's
  request: the Fraunces/Inter/JetBrains Mono look stays.
### 2026-12-03 (scheduled runs never fired)
- GitHub never fired the `schedule` trigger (0 scheduled runs in the repo's first ~13 h; every run was a
  push). Config was fine; GitHub is slow to register cron on brand-new repos. Ran `update` by hand and moved
  the cron minute 7 → 13 to re-register it. If scheduled runs still don't appear, add an outside trigger
  that calls `workflow_dispatch` every 2 h.
### 2026-12-03 (schedule)
- Update schedule changed from every 15 min to every 2 hours (owner: "for now"). Revert = cron back to
  `*/15 * * * *` in update.yml. Pushes to main still trigger a run.
### 2026-12-03 (late)
- LIVE ticker scrolls (8 newest, ~35 px/s, pauses on hover anywhere on the strip); LIVE word has a slow tilted
  left-to-right light instead of a dot. CSS/favicon links carry `?v=<hash>` cache-busting.
- Tagline dot and empty-state dot removed (owner). Lead-card outlet chips link to each outlet's own article;
  "+N" expands (details/summary, no JS). 93 tests pass. Visitor-stats plan added as next step 8.
### 2026-12-03 (themes)
- Light/dark: automatic from system settings + Auto/Light/Dark toggle in the nav (saved per browser,
  no flash). See DESIGN.md "Light / dark theme".
### 2026-12-03 (ranking)
- Owner saw newer stories with more outlets ranked below older ones with fewer. Cause: W**0.8 let a few
  high-weight outlets dominate, decay ran from the NEWEST article (one fresh straggler kept old stories
  hot) and a velocity bonus amplified that. New formula: decayed sum per outlet (half-life 12h, prestige
  damped to ±15%/weight point) × stale factor. Inversions in top 30: 11 → 5 (near-ties).
  Eval script idea: count pairs (A above B, B has more outlets and is newer) — keep it low when tuning.
### 2026-12-03 (clean URLs)
- Pages are folders now: `/ai/`, `/latest/` instead of `ai.html` (owner wants clean URLs; future
  form `tech.tomotiki.app/ai`). Links are relative with a `root` prefix. Old `*.html` URLs were live
  for ~1 hour only, so no redirects were added.
### 2026-12-03 (topics)
- Topics now come from each article's own title/summary via regex rules (`tomotiki/topics.py`):
  title hit = 2 pts, summary hit = 1, keep >= 2; specialist sources (<= 2 topics) are a fallback.
  Story topics = topics in >= 30% of its articles. "Heating up today" uses detected topics too.
### 2026-12-03 (later)
- Three agents built the stages in parallel: collector + 143 verified sources; clustering
  (average linkage, threshold 0.74) + ranking + Haiku rewrite; site builder (templates from
  mockup-2, RSS, favicon) + workflows. Lead integrated: rewrite now also covers stories by
  last_updated (matches the "Just in" rail); story age uses publish time, not fetch time;
  atomic `store.write_json`.
### 2026-12-03
- Repo created. Mock-ups and logo work moved to `design/`. Scaffold: `pyproject.toml`,
  `tomotiki/models.py`, `tomotiki/store.py`, `tomotiki/__main__.py`, `CLAUDE.md`, docs.
