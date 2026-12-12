# Private publishing and connectivity

[ADR-003](ADR-003-cloud-database.md) decides that the MVP uses no cloud database and no
tunnel. Part 1 is the supported path. Parts 2 and 3 are conditional procedures to use only
if that decision changes.

```text
Laptop (loopback only)                              Internet
worker -> local database -> prepare -> .local/publish
                                          | owner reviews, approves hash
                                          v
                                        push --outbound HTTPS--> GitHub pull request
                                                                   | CI, merge
                                                                   v
visitor <------------------ static files <------------------ Cloudflare Pages

No arrow points into the laptop.
```

## 1. Publish reviewed reports

```powershell
# Stage from the local database. Sends nothing.
uv run --locked python scripts/publish_release.py prepare
# Or from a reviewed JSON file:
uv run --locked python scripts/publish_release.py prepare --fixture C:\LOCAL-REVIEW\reports.json

# Read every file in .local\publish\v1, then use the hash that prepare printed:
uv run --locked python scripts/publish_release.py push --approve <SHA256>
```

`prepare` validates the public schema and rejects secrets, paths and raw logs. `push` then:

- refuses if any staged file was added or changed, or if the hash is not the approved one;
- works in a temporary checkout of `origin/main`, so local edits and unpushed commits
  cannot leak;
- commits only `apps/web/public/data/v1` and opens a pull request. Merging deploys it.

The worker never holds a GitHub credential and cannot publish. `push` uses your own Git
and `gh` login. The repository is public, so **data is public when pushed, not when
merged**. A later deletion does not recall it from Git history or other copies.

Current limit: no API or console action creates `published_reports` rows yet, so a
database release is empty until that approval step exists, and `prepare` refuses an empty
release. `--fixture` works today.

### Check that nothing is exposed

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\check-exposure.ps1
```

It fails if a project port or GPU engine listens beyond loopback, if a known tunnel
program is running, or if Windows forwards a port. It cannot see a router or another
machine. Keep `OLLAMA_HOST` unset or on `127.0.0.1`, and start `llama-server` with
`--host 127.0.0.1`.

## 2. Neon, only if ADR-003 is reversed

### Free plan limits

Checked 2026-12-12 in [Neon's plan documentation](https://neon.com/docs/introduction/plans).
No card is required. Recheck before use.

| Limit | Free plan | When reached |
| --- | --- | --- |
| Compute | 100 CU-hours per project per month | Compute is suspended until the next period |
| Storage | 1 GB per project | Writes that grow storage fail |
| Public transfer | 5 GB per project per month | Compute is suspended until the next period |
| Branches | 10 per project | Creating another fails |
| Restore window | 6 hours, up to 1 GB of changes | Older states are unavailable |
| Idle pause | After 5 minutes; cannot be disabled | The next connection waits for a restart |

Neon says it does not delete data at a limit. Do not add a card or enable a paid plan as a
fallback. Because a running worker prevents the idle pause, run it only while benchmarking
or keep the queue local and copy only published data.

### Provision

1. Create a free project at [neon.com](https://neon.com) in a nearby region. Do not use
   its console role in the app: that role belongs to `neon_superuser`.
2. Copy the **direct** hostname, without `-pooler`.
3. Generate three different passwords with a password manager. Connect as the console role
   and run this in database `inferlab`, replacing the placeholders:

```sql
CREATE ROLE inferlab_migrator LOGIN PASSWORD 'REPLACE_MIGRATOR';
CREATE ROLE inferlab_app LOGIN PASSWORD 'REPLACE_APP' CONNECTION LIMIT 10;
CREATE ROLE inferlab_publisher LOGIN PASSWORD 'REPLACE_PUBLISHER' CONNECTION LIMIT 2;

REVOKE ALL ON DATABASE inferlab FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE inferlab TO inferlab_migrator, inferlab_app, inferlab_publisher;
GRANT USAGE, CREATE ON SCHEMA public TO inferlab_migrator;
GRANT USAGE ON SCHEMA public TO inferlab_app, inferlab_publisher;
```

4. Migrate as `inferlab_migrator`, then run this **as `inferlab_migrator`**, which owns the
   tables:

```sql
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO inferlab_app;
REVOKE ALL ON alembic_version FROM inferlab_app;
GRANT SELECT ON published_reports TO inferlab_publisher;
```

Repeat step 4 after any migration that adds a table. Neon records SQL-set passwords in
`pg_stat_statements`, visible to privileged roles; its
[roles guide](https://neon.com/docs/manage/roles) describes a reset that avoids this.

| Role | Used by | Can do |
| --- | --- | --- |
| `inferlab_migrator` | Alembic, by hand | Change the schema |
| `inferlab_app` | API and worker | Read and write rows; no schema changes |
| `inferlab_publisher` | `publish_release.py prepare` | Read `published_reports` only |

### Connect with verified TLS

`sslmode=require` encrypts but does not verify the server. Use `verify-full`. On Windows,
`sslrootcert=system` fails certificate verification with the bundled psycopg library, so
use the CA file that is already installed:

```powershell
$ca = (uv run --locked python -m certifi).Replace('\', '/')
$env:INFERLAB_DATABASE_URL = "postgresql+psycopg://inferlab_migrator:PASSWORD@ep-NAME.REGION.aws.neon.tech/inferlab?sslmode=verify-full&sslrootcert=$ca&channel_binding=require"
uv run --locked alembic upgrade head
uv run --locked alembic check
```

Percent-encode special characters in passwords. Set the URL only in the process that needs
it. Never put it in Git, Cloudflare Pages, CI or a `VITE_` variable.

### Direct or pooled

Use the **direct** hostname. One API and one worker, each with SQLAlchemy's default pool of
at most 15, need at most 30 connections; the smallest Neon compute allows 105 to
applications. The role limit above reduces that to 10, so raise it only if you see
`too many connections`.

The `-pooler` hostname uses PgBouncer in transaction mode. It is for many short-lived
clients, which this project does not have, and it does not support session features such as
`SET` and session advisory locks. Never use it for migrations or `pg_dump`.

### Back up and leave

The 6-hour restore window is not a backup. Before each migration, and daily while active,
export over the direct hostname, outside the repository:

```powershell
# The role password is prompted for. pg_dump must be at least the server's major version.
$env:PGSSLMODE = 'verify-full'; $env:PGSSLROOTCERT = $ca
pg_dump --host ep-NAME.REGION.aws.neon.tech --username inferlab_migrator --format custom --no-owner --no-acl --file C:\LOCAL-BACKUP\inferlab.dump inferlab
```

Test each backup by restoring it into the local Docker database with the commands in
[LOCAL-RUNBOOK.md](LOCAL-RUNBOOK.md#back-up-and-restore). The same dump is the exit path.
Exports count towards the transfer limit. To shut down, export, delete the Neon project
and remove the URL from every process.

## 3. Cloudflare Tunnel for admin access, only if ADR-003 is reversed

Never tunnel Ollama, `llama-server`, PostgreSQL or the worker, and never use a
`trycloudflare.com` quick tunnel. Today a tunnel would not give a working console: the API
rejects non-loopback hosts and origins. Supporting one needs a reviewed code change that
verifies the Access token while keeping the password, CSRF, origin and rate-limit checks.

If that change is made and you already own a domain on Cloudflare, the order matters:

1. Create the **Access application first**, for the exact admin hostname, with one Allow
   policy for your own email address. Access denies everyone else. If the route exists
   before the application, it is open to the internet.
2. Create a named tunnel that forwards only that hostname to `https://127.0.0.1:8000`, with
   a catch-all `http_status:404` rule. Keep origin TLS verification on and trust the local
   certificate explicitly.
3. Enable **Protect with Access** on the tunnel route. The API must also validate the
   `Cf-Access-Jwt-Assertion` signature, issuer, audience and expiry.
4. From a signed-out browser on mobile data, confirm that every path, including `/health`
   and `/api/v1/public/reports`, stops at the Access login.
5. Stop the tunnel when not in use: `Stop-Service cloudflared`. If it may be compromised,
   delete the tunnel in the dashboard, revoke Access sessions and rotate the admin password.

`check-exposure.ps1` intentionally fails while a tunnel runs, so each use is a deliberate,
recorded exception.

References: [Neon pooling](https://neon.com/docs/connect/connection-pooling),
[Neon TLS](https://neon.com/docs/connect/connect-securely),
[Access applications](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/),
[token validation](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/),
[quick tunnels](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/).
