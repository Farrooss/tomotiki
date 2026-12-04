# tomotiki

**Tech news with a pulse.** An automated tech-news front page: every couple of hours it reads
100+ tech news feeds, groups articles about the same event, ranks them by how much of the
web is covering them, rewrites clickbait headlines into plain specific ones, and publishes a
single fast static page.

No editors, no social media embeds, no images, no nested sub-stories: one clear headline and
a short description per story, linking to the original source.

tomotiki runs on **tomopress** (https://github.com/Farrooss/tomopress-template), the engine that
grew out of it. Everything that makes it tomotiki lives in `config/`:

| File | What |
|---|---|
| `config/site.yml` | name, tagline, pace, update interval, threshold, rewrite settings |
| `config/sources.yml` | the 143 feeds and their weights |
| `config/topics.yml` | the 17 topic pages and their keyword rules |
| `config/logo.html`, `config/custom.css`, `config/favicon.svg` | tomotiki's own logo and favicon |

`tomopress/`, `templates/`, `static/`, `tests/` and `examples/` are the engine. Don't edit them
here: change the template, then bring the change in with **Actions → Update engine**.

## Run locally

```sh
uv sync
uv run tomopress check              # validate config/
uv run tomopress run                # collect → cluster → rewrite → build
python -m http.server -d site 8000  # open http://localhost:8000
```

Headline rewriting uses the Claude API and is optional: set `ANTHROPIC_API_KEY`
(and optionally `TOMOPRESS_MODEL`) to enable it. Every setting is in `docs/CONFIG.md`.

## How it's built
See `docs/ARCHITECTURE.md`. Design and logo: `docs/DESIGN.md` and `design/`.
