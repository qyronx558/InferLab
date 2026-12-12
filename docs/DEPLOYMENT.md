# Deploy the public site to Cloudflare Pages

This publishes `apps/web` as a static, read-only site at `https://<project>.pages.dev`
on the free plan. The site never contacts the laptop, API, worker or GPU. No custom
domain, paid plan, Pages Function or API token is needed.

Cloudflare facts below were checked on 2026-12-12; recheck limits before relying on them.
Cloudflare now recommends Workers Builds for new Git-connected projects. InferLab stays
on Pages, which is still documented and supported, as decided in
[ADR-001](ADR-001-zero-cost.md).

## 1. Check the build locally

```powershell
npm.cmd run build:pages
```

Expected: `Public build accepted`. Unlike `npm run build`, this command:

- removes the admin console and the local API address; `/admin/*` only explains that
  administration is local;
- fails if a `VITE_` variable is not on the public allowlist, if private console code is
  in the bundle, or if the release exceeds 2,000 files or 5 MiB per file.

## 2. Create the Pages project

You need a free Cloudflare account and access to the GitHub repository.

1. In the [Cloudflare dashboard](https://dash.cloudflare.com), open **Workers & Pages**
   and select **Create application**.
2. At the bottom, follow the link to continue to **Pages** (not Workers), then select
   **Import an existing Git repository**.
3. Select **GitHub**. When GitHub asks, choose **Only select repositories** and pick
   only `InferLab`. Select the repository, then **Begin setup**.
4. Enter these settings:

   | Field | Value |
   | --- | --- |
   | Project name | Your choice; it becomes `<project>.pages.dev` |
   | Production branch | `main` |
   | Framework preset | None |
   | Build command | `npm ci && npm run build:pages` |
   | Build output directory | `apps/web/dist` |
   | Root directory (advanced) | Leave empty: the npm lockfile is at the repository root |

5. Add these environment variables:

   | Variable | Value | Why |
   | --- | --- | --- |
   | `NODE_VERSION` | `22` | Matches CI |
   | `SKIP_DEPENDENCY_INSTALL` | `1` | The build command installs; skips detected Python files |
   | `VITE_APP_TITLE` | `InferLab` | Optional public title |

6. Select **Save and Deploy**, then open the `https://<project>.pages.dev` address.

A project created through Git integration cannot be switched to Direct Upload later.

## 3. Limit automatic builds

The free plan allows 500 builds a month; ADR-001 budgets 100. In the project, open
**Settings > Build > Branch control** and set **Preview branch control** to **None**.
Otherwise every pushed branch gets a preview URL, and preview URLs are public by default.

Every push to `main` deploys to production. Merge only reviewed changes, or turn off
**Enable automatic production branch deployments** there and deploy when you choose.

## Public variables

Every `VITE_` value is readable by any visitor. Never put a password, token, hash,
connection string or private URL in one. Only these are accepted:

| Variable | Default | Meaning |
| --- | --- | --- |
| `VITE_APP_TITLE` | `InferLab` | Display title |
| `VITE_SNAPSHOT_BASE_URL` | unset | Bare HTTPS origin that serves `/data/v1`. Unset means this site, which is recommended |

A different snapshot origin must also send CORS headers and be added to `connect-src` in
`apps/web/public/_headers`; the build fails if the second step is missed.
`VITE_API_BASE_URL` is rejected on purpose: the public site has no API.

## Routing, HTTPS and caching

- **HTTPS** and its certificate are automatic on `pages.dev`.
- **Page routes** such as `/compare` work on refresh because Pages falls back to
  `index.html` when there is no top-level `404.html`.
- **Missing files** under `/data` and `/assets` return a real 404, because each folder
  has its own `404.html`.
- Do not add a top-level `404.html`, which breaks page routes, or a
  `/* /index.html 200` redirect, which would also replace JavaScript and JSON files.
  The build rejects both.

| Content | Cache rule |
| --- | --- |
| HTML and `/data/v1/manifest.json` | Pages default: revalidate on every request |
| `/assets/*` and content-hashed `/data/v1` files | One year, immutable |

`apps/web/public/_headers` also sets a content security policy. It allows connections to
the site's own origin only, so the browser itself blocks any call to a local service. Do
not enable Cloudflare Web Analytics or other injected scripts; the policy blocks them.

## Publish reviewed results

Until a release exists, the site shows bundled data labeled **DEMO DATA**. To publish:

```powershell
uv run --locked python scripts/publish_release.py prepare
# Review every file in .local\publish\v1, then use the hash that prepare printed:
uv run --locked python scripts/publish_release.py push --approve <SHA256>
```

This opens a pull request; merging it deploys the data. See
[PRIVATE-CONNECTIVITY.md](PRIVATE-CONNECTIVITY.md) for what it checks. The repository is public, so data is public as soon as it
is pushed, before deployment. Removing it later does not recall copies or Git history.

## Smoke test after each deployment

Automated, on desktop and emulated mobile sizes:

```powershell
$env:PUBLIC_SITE_URL = 'https://<project>.pages.dev'
npm.cmd run test:e2e -- public-site
Remove-Item Env:PUBLIC_SITE_URL
```

Run `npm.cmd exec --workspace @inferlab/web -- playwright install chromium` once first.
While the site shows DEMO DATA, drop `-- public-site` to run the accessibility and layout
tests against it too.

Manual checklist:

- [ ] The API, worker, Ollama and Docker stack are **stopped**: `docker compose down`.
- [ ] On a real phone using **mobile data**, not home Wi-Fi, the address loads.
- [ ] Overview, Experiments, Compare, Models, Reports and Methodology open from the menu.
- [ ] Refreshing on `/compare` works, and the charts appear.
- [ ] The page is marked DEMO DATA, or shows the expected release ID and date.
- [ ] `/admin` says administration is local and has no password field.
- [ ] The browser Network panel shows requests to `<project>.pages.dev` only.
- [ ] The Cloudflare plan is still Free, with no Functions or custom domain added.

Record the date, commit, deployment URL and results for gates D01 and D12 in
[RELEASE-GATES.md](RELEASE-GATES.md).

## Roll back or withdraw

A failed build leaves the current site online. To return to an earlier version, open
**Deployments**, find a successful production deployment, then choose **Rollback to this
deployment** from its three-dot menu.

Rollback does not change Git, so the next push to `main` deploys `main` again. Revert the
commit as well. To withdraw data, publish a release without it, then delete the older
deployments that contain it: each keeps its own public URL.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Build fails on `VITE_... is not allowed` | Remove that variable from the Pages project. If it held a secret, rotate it. |
| Build tries to install Python packages | Set `SKIP_DEPENDENCY_INSTALL` to `1`. |
| `Public build rejected: ... private console code` | The build command is `build`; use `build:pages`. |
| Blank page after deploy | Check the browser console for a content security policy error. |
| Output directory not found | Use `apps/web/dist` and leave the root directory empty. |

To reproduce Pages behavior locally, without an account:

```powershell
npm.cmd run build:pages
npx.cmd wrangler@4 pages dev apps/web/dist --ip 127.0.0.1 --port 8788
# In another terminal:
$env:PUBLIC_SITE_URL = 'http://127.0.0.1:8788'; npm.cmd run test:e2e
```

References: [serving Pages](https://developers.cloudflare.com/pages/configuration/serving-pages/),
[headers](https://developers.cloudflare.com/pages/configuration/headers/),
[Git integration](https://developers.cloudflare.com/pages/get-started/git-integration/),
[branch control](https://developers.cloudflare.com/pages/configuration/branch-build-controls/),
[limits](https://developers.cloudflare.com/pages/platform/limits/),
[rollbacks](https://developers.cloudflare.com/pages/configuration/rollbacks/).
