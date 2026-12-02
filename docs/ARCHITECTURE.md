# Architecture

## Pipeline (runs every 2 hours for now — cron `7 */2 * * *` — in GitHub Actions, `.github/workflows/update.yml`)

| Stage | Module | Reads | Writes |
|---|---|---|---|
| collect | `tomotiki/collect.py` + `sources.yaml` | feeds, `data/articles.json` | `data/articles.json` (48h rolling window, deduped by canonical URL) |
| cluster | `tomotiki/cluster.py` | `data/articles.json`, previous `data/stories.json` | `data/stories.json` (ranked `Story` list, headline = original) |
| rewrite | `tomotiki/rewrite.py` | `data/stories.json`, `data/rewrites.json` | `data/stories.json` (headline/description filled), `data/rewrites.json` cache |
| build | `tomotiki/build.py` + `templates/` + `static/` | `data/stories.json` | `site/index.html`, `site/latest/index.html`, `site/<topic>/index.html`, `site/feed.xml`, `site/favicon.svg` |

`python -m tomotiki run` runs all four; `rewrite` is optional (failure or missing key → skipped).
The workflow commits changed `data/*.json` back to `main` (keeps state between runs and keeps
the scheduled workflow alive — GitHub disables cron on repos idle for 60 days), then deploys
`site/` with `actions/deploy-pages`.

## Data model
See `tomotiki/models.py` (single source of truth): `Source`, `Article`, `Story`, `Rewrite`.

## Key decisions
- **Hosting: GitHub Pages + Actions cron (free, public repo).** Cron is best-effort (often
  10–30 min late). Planned upgrade path: Cloudflare Workers (~$5/mo) — keep stages free of
  GitHub-specific code so only the scheduler/deploy changes.
- **Grouping:** `fastembed` with `BAAI/bge-small-en-v1.5` (ONNX, CPU, no torch) on
  "title. summary". Average linkage with a pairwise floor: an article joins the cluster with the
  best mean similarity if mean >= 0.74 (env `TOMOTIKI_THRESHOLD`), no member < 0.64, span <= 36h;
  then a best-pair-first merge pass. Embeddings cached in `.cache/` (actions/cache in CI).
  Known weakness: long sagas (e.g. multi-day hearings) split into a few stories — idea: merge
  on shared strong entities. Debug: `uv run python -m tomotiki.cluster --explain`.
- **Ranking:** decayed sum over distinct outlets: each outlet adds `(1 + (weight-1)*0.15) × 0.5^(age of its
  first article / 12h)`, times a stale factor once the newest article is > 6h old. Outlet count
  dominates, newer coverage counts more, prestige only nudges (owner rule: newer + more outlets
  must outrank older + fewer). Details in `cluster.py`'s docstring.
- **Rewriting:** Claude API (`anthropic` SDK, structured JSON output via `client.messages.parse`
  with a Pydantic model). Model id from env `TOMOTIKI_MODEL`, default `claude-haiku-5-5`
  (owner's choice 2026-12-03, ~$1/month; `claude-opus-5-5` would be ~$30/month). Only stories shown on the page and not
  in the cache are sent. Cache key = lead article id + original headline.
- **Topics:** detected per article from its own text by readable regex rules (`tomotiki/topics.py`),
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
- One sources file + data dir + built site per section (e.g. `sections/tech/sources.yaml`,
  `data/tech/`, `site/tech/`); each section's site is deployed at the ROOT of its subdomain, so
  the current relative-link, folder-per-page layout carries over unchanged.
- Topic rules (`tomotiki/topics.py`) become per-section config (tech: ai/chips/…; manutd: transfers/injuries/…).
- Keep stage code section-agnostic (pass paths/config in, don't hard-code "tech").
- Hosting: GitHub Pages serves one custom domain per repo (one repo per section, or move to
  Cloudflare Pages/Workers which handle many subdomains from one project).
- Branding: the logo stays site-wide; "Tech news with a pulse" is the tech section's tagline.
Not implemented yet — do it as a refactor once the tech pipeline runs reliably.

## File ownership (for parallel work)
- collect: `tomotiki/collect.py`, `sources.yaml`, `tests/test_collect.py`
- cluster/rank/rewrite: `tomotiki/cluster.py`, `tomotiki/rewrite.py`, `tests/test_cluster.py`, `tests/test_rewrite.py`
- site/deploy: `tomotiki/build.py`, `templates/`, `static/`, `.github/workflows/`, `tests/test_build.py`
- shared (change only with care): `tomotiki/models.py`, `tomotiki/store.py`, `tomotiki/__main__.py`, `pyproject.toml`
