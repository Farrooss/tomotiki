# Progress log

Newest first. Each entry: date, what changed, state, next steps. Keep "Next steps" current —
it is what the next Claude session starts from.

## Current state
- Scaffold, data model, CLI and notes written. Design + logo approved (`docs/DESIGN.md`).
- In progress (parallel agents): collector + sources, clustering/ranking/rewrite, site builder + CI.

## Next steps
1. Finish the three stages (see ARCHITECTURE file ownership) and make `uv run python -m tomotiki run` work end to end locally.
2. Enable GitHub Pages (Settings → Pages → Source: GitHub Actions) and run the workflow once.
3. Owner adds `ANTHROPIC_API_KEY` secret to turn on headline rewriting.
4. Tune clustering threshold on a few days of real data.
5. Domain tomotiki.com: buy, add CNAME, point DNS at GitHub Pages.
6. Later: multi-section refactor (tech becomes one section; niche sections) — see ARCHITECTURE "Future: multiple sections".

## Log
### 2026-12-03
- Repo created. Mock-ups and logo work moved to `design/`. Scaffold: `pyproject.toml`,
  `tomotiki/models.py`, `tomotiki/store.py`, `tomotiki/__main__.py`, `CLAUDE.md`, docs.
