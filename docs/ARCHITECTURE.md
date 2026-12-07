# Architecture

**Since 2026-12-04 tomotiki is an instance of the tomopress template.** The engine (`tomopress/`,
`templates/`, `static/`, `tests/`, `examples/`) comes from https://github.com/Farrooss/tomopress-template
and is replaced as a whole by the "Update engine" workflow; tomotiki's own files are `config/`,
`data/`, `design/` and `docs/`. The engine's design is described in that repo's `docs/PLAN.md` and
`docs/ABOUT.md`; the notes below are tomotiki's history and decisions, with paths updated.

## Pipeline (every 2 hours for now — `update_every_hours: 2` in `config/site.yml`; the workflow's hourly cron skips runs that aren't due)

| Stage | Module | Reads | Writes |
|---|---|---|---|
| collect | `tomopress/collect.py` + `config/sources.yml` | feeds, `data/articles.json` | `data/articles.json` (48h rolling window, deduped by canonical URL) |
| cluster | `tomopress/cluster.py` | `data/articles.json`, previous `data/stories.json` | `data/stories.json` (ranked `Story` list, headline = original) |
| rewrite | `tomopress/rewrite.py` | `data/stories.json`, `data/rewrites.json` | `data/stories.json` (headline/description filled), `data/rewrites.json` cache |
| build | `tomopress/build.py` + `templates/` + `static/` + `config/` | `data/stories.json` | `site/index.html`, `site/latest/index.html`, `site/<topic>/index.html`, `site/feed.xml`, `site/favicon.svg` |

`uv run tomopress run` runs all four; `rewrite` is optional (failure or missing key → skipped).
The workflow commits changed `data/*.json` back to `main` (keeps state between runs and keeps
the scheduled workflow alive — GitHub disables cron on repos idle for 60 days), then deploys
`site/` with `actions/deploy-pages`.

## Data model
See `tomopress/models.py` (single source of truth): `Source`, `Article`, `Story`, `Rewrite`.

## Key decisions
- **Hosting: GitHub Pages + Actions cron (free, public repo).** Cron is best-effort (often
  10–30 min late). Planned upgrade path: Cloudflare Workers (~$5/mo) — keep stages free of
  GitHub-specific code so only the scheduler/deploy changes.
- **Grouping:** `fastembed` with `BAAI/bge-small-en-v1.5` (ONNX, CPU, no torch) on
  "title. summary". Average linkage with a pairwise floor: an article joins the cluster with the
  best mean similarity if mean >= 0.74 (`threshold:` in `config/site.yml`), no member < 0.64, span <= 36h;
  then a best-pair-first merge pass. Embeddings cached in `.cache/` (actions/cache in CI).
  Known weakness: long sagas (e.g. multi-day hearings) split into a few stories — idea: merge
  on shared strong entities. Debug: `uv run python -m tomopress.cluster --explain`.
- **Ranking:** decayed sum over distinct outlets: each outlet adds `(1 + (weight-1)*0.15) × 0.5^(age of its
  first article / 12h)`, times a stale factor once the newest article is > 6h old. Outlet count
  dominates, newer coverage counts more, prestige only nudges (owner rule: newer + more outlets
  must outrank older + fewer). Details in `cluster.py`'s docstring.
- **Rewriting:** Claude API (`anthropic` SDK, structured JSON output via `client.messages.parse`
  with a Pydantic model). Model id from `model:` in `config/site.yml` or the repo variable `TOMOPRESS_MODEL` (old `TOMOTIKI_MODEL` still read), default `claude-haiku-5-5`
  (owner's choice 2026-12-03, ~$1/month; `claude-opus-5-5` would be ~$30/month). Only stories shown on the page and not
  in the cache are sent. Cache key = lead article id + original headline.
- **Topics:** detected per article from its own text by readable regex rules (`config/topics.yml`, engine in `tomopress/topics.py`),
  not inherited from the source (broad sources made tags meaningless). Source topics only as a
  fallback for specialist sources.
- **Clean URLs:** every page is a folder with `index.html` (`/ai/`, `/latest/`), all internal links
  relative via a `root` prefix (`./` or `../`), never `.html` in links (a test enforces it).
- **Design:** static HTML, one CSS file, no JS needed, no images except `favicon.svg`.

## Future: multiple sections (owner's plan, 2026-12-03)
Tech is planned to become ONE section of a wider site with niche news sections (owner thinks
niche topics will grow readership). **Each section gets its own subdomain**, topics are paths:
`tech.tomotiki.com/ai`, `manutd.tomotiki.com/transfers`; `tomotiki.com` becomes a hub.
Keep that path cheap:
- One sources file + data dir + built site per section (e.g. `sections/tech/sources.yml`,
  `data/tech/`, `site/tech/`); each section's site is deployed at the ROOT of its subdomain, so
  the current relative-link, folder-per-page layout carries over unchanged.
- Topic rules (now `config/topics.yml`) become per-section config (tech: ai/chips/…; manutd: transfers/injuries/…).
- Keep stage code section-agnostic (pass paths/config in, don't hard-code "tech").
- Hosting: GitHub Pages serves one custom domain per repo (one repo per section, or move to
  Cloudflare Pages/Workers which handle many subdomains from one project).
- Branding: the logo stays site-wide; "Tech news with a pulse" is the tech section's tagline.
**Started 2026-12-07** without an engine change: tech stays at the repo root (`config/`, `data/`);
each other section is `sections/<name>/` built with `TOMOPRESS_ROOT` (see sections/README.md) and served
by Cloudflare Workers (docs/HOSTING-PLAN.md). Moving tech into `sections/tech/` is optional later.

## File ownership
- tomotiki: `config/` (settings, sources, topics, logo), `docs/`, `design/`, `.github/workflows/update.yml`
  (only the `TOMOTIKI_*` variable fallbacks differ from the template's).
- engine (change in tomopress-template, never here): `tomopress/`, `templates/`, `static/`, `tests/`, `examples/`,
  `pyproject.toml`, `uv.lock`.
- CI: `data/*.json` (never hand-edit).
