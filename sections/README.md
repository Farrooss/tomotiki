# tomotiki sections

Each folder here is one tomotiki section with its own subdomain. The tech site is the
repo's top-level `config/` and `data/` (https://tech.tomotiki.app/).

| Section | Address | Folder |
|---|---|---|
| Man United | https://manutd.tomotiki.app/ | `manutd/` |
| Handheld gaming | https://handhelds.tomotiki.app/ | `handhelds/` |
| Star Trek | https://startrek.tomotiki.app/ | `startrek/` |

A section is the same tomopress engine pointed at its folder with `TOMOPRESS_ROOT`:

```
sections/<name>/
  config/          site.yml, sources.yml, topics.yml, logo.html, custom.css, favicon.svg (owner files)
  data/            the pipeline's memory, committed by CI (never hand-edit)
  site/            the built site (gitignored)
  .cache/          embedding model and vectors (gitignored, kept in the Actions cache)
  wrangler.jsonc   Cloudflare Workers config: worker name and custom domain
```

Try one on your laptop:

```
TOMOPRESS_ROOT=$PWD/sections/manutd uv run tomopress run
python -m http.server -d sections/manutd/site 8000
```

Owner tools work the same way, for example
`TOMOPRESS_ROOT=$PWD/sections/handhelds uv run tomopress add-source <url>` or `... check-sources`.
The **Add a source** and **Edit a story** issue forms only change the tech site's `config/` for now.

CI: `.github/workflows/sections.yml` runs every hour and updates each section when its
`update_every_hours` has passed; it deploys to Cloudflare once the `CLOUDFLARE_API_TOKEN` and
`CLOUDFLARE_ACCOUNT_ID` repo secrets exist (see `docs/HOSTING-PLAN.md`).

To add a section: copy a folder, change `config/` and the names in `wrangler.jsonc`, empty
`data/` (keep `.gitkeep`), and add the name to the matrix in `sections.yml`.
