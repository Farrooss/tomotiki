# tomotiki jobs

An automatic jobs board for the video game industry: **https://jobs.tomotiki.app/**. No AI and no editors. Every job comes
from a company's own public job-board feed, is labelled by fixed rules, and links back to the
original posting for applying.

It is its own small package (`tomojobs`), separate from the tomopress news engine, because a jobs
board reads different sources and builds different pages. It shares the tomotiki look.

## How it works

1. **discover** (`uv run tomojobs discover`, Mondays and whenever `config/candidates.yml` changes):
   for each company in `candidates.yml` it tries the usual board names on Greenhouse, Lever, Ashby,
   Workable, SmartRecruiters, Recruitee, Personio, Teamtailor, Breezy and BambooHR. A board is kept
   only when its own name is that company (or its postings name it) and at least 30% of its jobs
   mention games (`games_check: false` skips that for platforms like Discord). Results go to
   `config/companies.yml`, which you can edit by hand (`disabled: true` pauses a company).
2. **collect** (every 3 hours, `update_every_hours` in `site.yml`): reads every board, honours each
   host's robots.txt, labels each job (discipline from `categories.yml`, level, job type, remote or
   hybrid, country and region, salary from the feed or the posting's own text, skill tags from
   `tags.yml`), drops duplicates and remembers first-seen dates in `data/state.json`.
   Placeholder locations ("BLANK", "N/A") are dropped. Platform tags (Mobile, consoles, VR/XR)
   come only from the title or department, and skill tags are read from the description only for
   hands-on disciplines, so company boilerplate doesn't tag every job. A job a company posts once
   per city (same title, same text apart from pay and city) becomes one listing with every
   location; the other copies' addresses point to it. Jobs posted more than `max_age_days` ago
   leave the list, and their page says so and links to the original. A board that
   fails keeps its last jobs for up to 3 days. Jobs that vanish get a "closed" page for 14 days.
3. **logos** (part of `run`): takes each company's logo from its own website (the host its job
   links point to; apple-touch-icon or a large icon), keeps it in `.cache/logos/` for 30 days and
   honours robots.txt. Companies without one keep their coloured initials.
4. **build** writes the static site to `site/`: home with search and filters plus numbered pages
   (`page/2/`, ...) so every job is reachable by plain links, job pages with schema.org JobPosting
   data (left out when a job has no place or remote countries, which Google's job search needs), companies, disciplines, locations, remote, salaries, stats, saved jobs,
   RSS alert feeds for every company, discipline and country, sitemap, and a link preview image
   (`static/og.png`) for shared links.

The workflow is `.github/workflows/jobs.yml`; it commits `data/` and `config/companies.yml` and
deploys `site/` to the Cloudflare Worker `tomotiki-jobs` (`wrangler.jsonc`).

## Options (config/site.yml), all off by default

- `alerts.email_form_action`: the subscribe URL of an RSS-to-email service. When set, the alerts page
  shows an email form that posts the chosen feed to it. Empty: RSS feeds only.
- `monetize.paid_listings`: shows "Post a job" with `price`, `checkout_url` and `contact_email`. Paid
  jobs go in `config/featured.yml` and are pinned to the top with a "Featured" label.
- `analytics_token`: a Cloudflare Web Analytics token (no cookies).

## Local use

    uv sync && uv run pytest -q
    uv run tomojobs run        # collect + build (needs network access to the job boards)
