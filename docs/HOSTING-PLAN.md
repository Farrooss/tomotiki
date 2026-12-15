# Plan: move tomotiki's hosting to Cloudflare

Written 2026-12-07. Status: **plan only — nothing has moved yet.** Today:

- **Domain and DNS:** tomotiki.app is registered at Cloudflare and its DNS runs there.
  - `tech` is a DNS-only CNAME to `farrooss.github.io`.
  - The apex redirects to tech.
- **Hosting:** GitHub Pages serves the tech site. `update.yml` builds it and deploys it every 2 hours.
- **Code and data:** they live on GitHub, in `main`.

## Why move

- **More than one subdomain from one repo.** GitHub Pages serves one custom domain per repo. The
  new sections need their own:
  - manutd.tomotiki.app
  - handhelds.tomotiki.app

  Cloudflare Workers can serve any number of subdomains, one small Worker per section.
- **Free and unlimited.** Cloudflare's docs say: "Requests to static assets are free and
  unlimited". A Worker on the Free plan can hold 20,000 files of up to 25 MiB each. The largest
  build is about 300 files.
- **Faster:** the sites come from Cloudflare's edge, next to the DNS.
- **Visitor stats:** Cloudflare Web Analytics and the zone's traffic analytics, with no cookies.
  GitHub Pages gives no logs. This is the "Cloudflare server stats later" part of PROGRESS step 8.
- **Previews:** every branch can get its own test URL before it's merged.

## What stays the same

- **Same repo, same pipeline, same schedule.** GitHub Actions still collects, ranks and builds.
  Only the last step changes: it uploads `site/` with `wrangler` instead of `deploy-pages`.
- **Same rules for `data/*.json`:** CI commits them to `main`, as now.
- **Same engine:** tomopress. Engine work still goes to tomopress-template first.

## Where we merge new code afterwards

**Still `main` in Farrooss/tomotiki.** Cloudflare is only the web server. GitHub stays the source
of truth, and Actions deploys whatever is on `main`.

| Change | Where it goes |
|---|---|
| Settings, sources, topics, logos | Branch, then merge to tomotiki `main`. The sections are in `sections/<name>/config/`. |
| Engine (`tomopress/`, `templates/`, `static/`, tests) | tomopress-template `main` first, then into tomotiki with Actions → Update engine (or by hand until the template's v0.1 release). |
| Workflows, wrangler configs, docs | Branch, then merge to tomotiki `main`. |

- **Branches:** with the Cloudflare secrets in place, a push to a `ccr-*` or `claude/*` branch builds
  that branch's sections. Each is uploaded as a preview version:
  `https://<branch>-tomotiki-<section>.<account>.workers.dev`.
  - You test there, then merge.
  - Nothing on a branch touches the live sites.
- **Don't connect Cloudflare's own Git integration (Workers Builds).** It would deploy on its own,
  next to Actions. The two would race, and Workers Builds can't commit `data/` back.

## Steps

### 1. Give GitHub Actions a Cloudflare token (owner, about 5 minutes)

1. Cloudflare dashboard → **My Profile → API Tokens → Create Token** → template **"Edit Cloudflare Workers"**.
   - Account resources: your account.
   - Zone resources: tomotiki.app.

   The template includes Workers Scripts Edit and Workers Routes Edit, which custom domains need.
2. Copy the **Account ID**. It's on the right of the Workers & Pages overview.
3. In GitHub, go to tomotiki → **Settings → Secrets and variables → Actions → New repository secret**:
   - `CLOUDFLARE_API_TOKEN`
   - `CLOUDFLARE_ACCOUNT_ID`

   Never paste either into a chat.
4. Turn on a workers.dev subdomain once: **Workers & Pages → your subdomain**. Preview URLs live there.

### 2. Sections go live first (automatic once step 1 is done)

- `.github/workflows/sections.yml` is ready (merge the `ccr-c6c79cf6-lgvtph` branch first). On
  `main` it runs `wrangler deploy` in `sections/manutd/` and `sections/handhelds/`.
- Their `wrangler.jsonc` files set the custom domains. Cloudflare then creates the DNS records and
  the certificates itself:
  - `manutd.tomotiki.app`
  - `handhelds.tomotiki.app`
- No DNS work is needed. Neither name has a record today.
- To check: Actions → sections → Run workflow, then open the two addresses.

### 3. Move tech.tomotiki.app (one short switch)

1. Change the end of `update.yml`: replace the `configure-pages` / `upload-pages-artifact` /
   `deploy-pages` steps with `npx wrangler@4 deploy`, run from the repo root. The root
   `wrangler.jsonc` already exists: Worker `tomotiki`, assets `site/`. Add to it:
   `"routes": [{ "pattern": "tech.tomotiki.app", "custom_domain": true }]`
   - Keep the data commit step as it is.
   - Remove `pages: write` and `id-token: write` from `permissions`.
2. **DNS:**
   - Delete the `tech` CNAME (to farrooss.github.io) just before the first deploy. Cloudflare's
     docs say a custom domain can't be made on a hostname that has a CNAME.
   - Note: Wrangler in CI replaces a conflicting record without asking. Delete it by hand anyway,
     so it's a deliberate step.
   - Expect a minute or two of downtime while the new certificate is issued.
3. GitHub → tomotiki → Settings → Pages: remove the custom domain, then set Source to "None". The
   old https://farrooss.github.io/tomotiki/ URL then stops redirecting, so links to it break.
   - It only existed for 4 days before the domain, so that's acceptable.
   - Or leave Pages on for a few weeks as a fallback.
4. The apex:
   - Keep the Single Redirect `tomotiki.app/*` → `tech.tomotiki.app/${1}` for now.
   - Later, the apex becomes a small hub page linking the sections: another Worker with
     `"pattern": "tomotiki.app"`, and drop the redirect and the `192.0.2.1` placeholder.
   - Until then `tomotiki.app/robots.txt` is served by the 2600-ways site Worker (route
     `tomotiki.app/robots.txt`, Farrooss/2600-ways dev/WEBSITE.md), so the redirect rule skips `/robots.txt`
     as well as `/2600-ways`. A hub Worker would take over robots.txt and keep its
     `Sitemap: https://tomotiki.app/2600-ways/sitemap.xml` line.
5. `base_url` in `config/site.yml` doesn't change: it's still `https://tech.tomotiki.app/`.

### 4. After the move

- **Web Analytics:** Cloudflare → Web Analytics → add site, for each hostname.
  - Automatic setup works because Worker custom domains are proxied.
  - This is the "server-side" half of the visitor-stats plan. GoatCounter stays optional for click stats.
- **Caching:** the defaults are fine. Page URLs end in `/` (`/ai/`), and Workers' default
  `html_handling: auto-trailing-slash` serves `ai/index.html` and redirects `/ai` → `/ai/`.
- **404s:** `not_found_handling: "404-page"` serves the engine's `404.html`.
- **Docs to update:**
  - PROGRESS.md step 6
  - ARCHITECTURE.md "Hosting"
  - README
  - Remove the "Check GitHub Pages" steps from `update.yml`.

## Rollback

- Re-add the `tech` CNAME to `farrooss.github.io` (DNS only).
- Set the Pages custom domain again.
- Revert the `update.yml` commit.

Data is unaffected: it lives in git either way.

## Risks and notes

- The API token can deploy Workers on the account. Scope it to this account and zone only, and
  rotate it if it leaks.
- Cron jobs still run on GitHub, and GitHub's scheduled runs are best-effort (see PROGRESS
  2026-12-03). Cloudflare doesn't fix that.
- The free plan allows 100 Workers per account and 100 previews per Worker. That's plenty.
- `data/` growth in git is unchanged. That's tomopress SUGGESTIONS item 4. Three sites now commit
  data, so it matters a little more.
