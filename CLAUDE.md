# tomotiki — notes for Claude

You are continuing work on **tomotiki**, an automated tech-news front page (like Techmeme,
but with no editors). Read these files before doing anything:

1. `docs/PROGRESS.md` — what is done, what is in progress, what to do next. **Update it at
   the end of every work session** (and whenever you finish a step), then commit and push.
2. `docs/ARCHITECTURE.md` — pipeline, data model, file ownership, decisions and why.
3. `docs/DESIGN.md` — the approved look, logo and headline rules. Don't drift from it.

## The product in one paragraph
Every 2 hours (for now; was 15 min) a GitHub Actions job reads ~100+ tech RSS feeds, groups articles about
the same event (embeddings + similarity), ranks the groups by how many outlets cover them,
their importance and recency, rewrites clickbait headlines into plain specific ones (Claude
API, optional), and publishes one static page to GitHub Pages. One headline + short
description per story, no nested sub-stories, no social media, no images.

## How to work here
- Python 3.13, managed with `uv`. `uv sync` then `uv run pytest` and `uv run python -m tomotiki run`.
- Stages: `collect` → `cluster` → `rewrite` → `build` (see `tomotiki/__main__.py`).
  Data contract lives in `tomotiki/models.py`; state I/O only through `tomotiki/store.py`.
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
