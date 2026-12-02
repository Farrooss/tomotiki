# tomotiki

**Tech news with a pulse.** An automated tech-news front page: every couple of hours it reads
100+ tech news feeds, groups articles about the same event, ranks them by how much of the
web is covering them, rewrites clickbait headlines into plain specific ones, and publishes a
single fast static page.

No editors, no social media embeds, no images, no nested sub-stories: one clear headline and
a short description per story, linking to the original source.

## Run locally

```sh
uv sync
uv run python -m tomotiki run      # collect → cluster → rewrite → build
python -m http.server -d site 8000 # open http://localhost:8000
```

Headline rewriting uses the Claude API and is optional: set `ANTHROPIC_API_KEY`
(and optionally `TOMOTIKI_MODEL`) to enable it.

## How it's built
See `docs/ARCHITECTURE.md`. Design and logo: `docs/DESIGN.md` and `design/`.
