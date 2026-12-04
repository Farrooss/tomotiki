# tomotiki — notes for Claude

You are continuing work on **tomotiki**, an automated tech-news front page (like Techmeme,
but with no editors). Read these files before doing anything:

1. `docs/PROGRESS.md` — what is done, what is in progress, what to do next. **Update it at
   the end of every work session** (and whenever you finish a step), then commit and push.
2. `docs/ARCHITECTURE.md` — pipeline, data model, file ownership, decisions and why.
3. `docs/DESIGN.md` — the approved look, logo and headline rules. Don't drift from it.

## The product in one paragraph
Every 2 hours (for now; `update_every_hours` in config/site.yml) a GitHub Actions job reads ~100+ tech RSS feeds, groups articles about
the same event (embeddings + similarity), ranks the groups by how many outlets cover them,
their importance and recency, rewrites clickbait headlines into plain specific ones (Claude
API, optional), and publishes one static page to GitHub Pages. One headline + short
description per story, no nested sub-stories, no social media, no images.

## How to work here
- **tomotiki runs on the tomopress engine** (https://github.com/Farrooss/tomopress-template, local
  checkout usually `~/Work/tomopress-template`). tomotiki's own files: `config/` (site.yml, sources.yml,
  topics.yml, logo.html, custom.css, favicon.svg), `docs/`, `design/`, `data/`.
  `tomopress/`, `templates/`, `static/`, `tests/`, `examples/`, `pyproject.toml`, `uv.lock` are the
  engine: change them in the template repo, never here, then update with Actions → Update engine
  (or copy those paths from the template by hand while it is private and has no release).
- Python 3.13, managed with `uv`. `uv sync` then `uv run pytest` and `uv run tomopress run`
  (`uv run tomopress check` validates config/). Every setting: `docs/CONFIG.md`.
- Stages: `collect` → `cluster` → `rewrite` → `build` (see `tomopress/__main__.py`).
- Never commit `site/` (generated) or secrets. `data/*.json` IS committed by the CI job
  (it is the pipeline's memory between runs) — don't hand-edit it.
- The rewrite stage needs `ANTHROPIC_API_KEY` (a GitHub Actions secret). Without it the
  stage must skip cleanly and the site still builds with original headlines.
- Commit in small steps with clear messages; push to `origin main` when a step works.
- The user (repo owner) prefers: calm design, dark theme, specific headlines that name
  people/companies/numbers, no self-referential UI boxes, no images.
- Test visually with headless playwright-cli sessions (`playwright-cli -s=<name> ...`)
  against a local `python -m http.server`; never drive the user's visible browser
  without telling them.
