# Progress log

Newest first. Each entry: date, what changed, state, next steps. Keep "Next steps" current —
it is what the next Claude session starts from.

## Current state (2026-12-03)
- **Pipeline works end to end locally**: `uv run python -m tomotiki run` → 143 feeds, ~1,800 articles
  in the 48h window, ~200 ranked stories, site in `site/` (~12s; first run ~45s to embed everything).
- 84 tests pass (`uv run pytest`). CI: `test.yml` on every push; `update.yml` every 15 min +
  on push → runs the pipeline, commits `data/*.json`, deploys `site/` to GitHub Pages
  (https://farrooss.github.io/tomotiki/). Pages is enabled with build type "workflow".
- Rewrite stage is ready but **inactive until the owner adds the `ANTHROPIC_API_KEY` repo secret**
  (default model `claude-haiku-5-5`, est. ~$0.05–0.15/day).

## Known issues / ideas (pick from here)
1. **Topics are noisy**: articles inherit their *source's* default topics (e.g. a Warren Buffett story
   tagged "Apple", Spotify tagged "Google"). Fix: per-article topic detection (keyword/entity rules
   or embedding similarity to topic descriptions) in collect or cluster; keep source topics as a weak prior.
2. **Long sagas split** into several stories (Nvidia hearings appeared as 3). Idea: second merge
   pass on shared strong entities (people/companies + event words), Techmeme-style.
3. Google News stand-in links (Reuters/WSJ/AP/Axios/…) stay `news.google.com/...` URLs; they redirect
   fine but can't be deduped against direct links.
4. Weakest sources to cut if noisy: MarkTechPost, AI Business, Slashdot, Teslarati. `blogs.microsoft.com` is flaky.
5. "Heating up today" groups by topic slug; the mock-up showed named themes ("Nvidia & China").
6. Watch CI timing: cron is best-effort; the `.cache` (fastembed model + embeddings) must restore or each run re-embeds (~35s).

## Log
### 2026-12-03 (later)
- Three agents built the stages in parallel: collector + 143 verified sources; clustering
  (average linkage, threshold 0.74) + ranking + Haiku rewrite; site builder (templates from
  mockup-2, RSS, favicon) + workflows. Lead integrated: rewrite now also covers stories by
  last_updated (matches the "Just in" rail); story age uses publish time, not fetch time;
  atomic `store.write_json`.
### 2026-12-03
- Repo created. Mock-ups and logo work moved to `design/`. Scaffold: `pyproject.toml`,
  `tomotiki/models.py`, `tomotiki/store.py`, `tomotiki/__main__.py`, `CLAUDE.md`, docs.
