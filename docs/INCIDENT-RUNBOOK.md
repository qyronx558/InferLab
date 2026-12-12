# Operations and incident runbook

InferLab has no uptime promise. The laptop can sleep or be switched off at any time.

| When this stops | Public site | Admin console |
| --- | --- | --- |
| Laptop, Wi-Fi, API or worker | Unaffected: static files on Cloudflare Pages | Offline or unavailable |
| Cloudflare Pages | Down until Cloudflare recovers | Unaffected |

Nothing here sends telemetry, and nobody is alerted. You look at the state yourself.

## Look first

Run from the repository root, with `INFERLAB_DATABASE_URL` set as in
[API.md](API.md#operator-setup-powershell), or as in the
[local runbook](LOCAL-RUNBOOK.md#worker-and-gpu) for Docker:

```powershell
uv run --locked inferlab-ops status
```

It prints the heartbeat, stop switch, active job, queue and failures of the last 24 hours,
and works with the API down. The console shows the same on every page, plus all events
under **Activity**.

| Signal | Meaning |
| --- | --- |
| `GET /health` | The API process runs. Says nothing about the database. |
| `GET /health/ready` | The database answers and is migrated; otherwise 503. |
| Worker online | Heartbeat within 90 seconds, and any active lease is still valid. |
| **Worker offline** | Heartbeat older than 90 seconds, the active job's lease expired, or the clock jumped. |
| Worker status unavailable | The console cannot reach the API. An older "online" is not shown. |

Sleep, a lost database connection and a killed worker all look the same: heartbeats stop, so
the console says offline within 90 seconds plus one 10-second poll. Losing Wi-Fi alone does
not stop a worker that uses a local database, so it correctly stays online.

## Stop everything

Choose **Stop all work** in the console, or run this, which also works with the API down:

```powershell
uv run --locked inferlab-ops pause
```

No new job starts, and a responsive worker cancels its active job and confirms the engine
stopped, normally within seconds. The switch survives restarts. A hung worker cannot obey
it: end the worker process, then stop Ollama or `llama-server`.

Turn it off with **Resume queue** or `inferlab-ops resume`. Both refuse if the engine stop was
never confirmed. In that case stop the engine yourself, then start the worker with `--resume`,
which checks again.

## Recover a failed job

1. Find the reason in **Activity** (Failures only) or `inferlab-ops status`.
2. Fix the cause:

   | Reason | Do |
   | --- | --- |
   | `worker_lost` | Start the worker. It recovers the expired job and retries once if time remains. |
   | `engine_unavailable` | Start the engine on loopback. Retried once automatically. |
   | `out_of_memory` | Close GPU programs, or submit a smaller configuration. |
   | `timeout` | Submit a smaller configuration, or one with a longer bound. |
   | `validation_error` | A model, engine, driver or policy pin changed. Submit a new experiment. |

3. Open the experiment and choose **Retry**. This creates a new job; the failed one is kept.

After a crash or sleep, just start the worker again. A job still shown as running is recovered
once its lease (at most 120 seconds) expires. Never edit job rows, leases or lock files, and
never mark a job complete by hand.

## Find an error

Unexpected API and worker errors are written to the process's console. To also keep a file:

```powershell
$env:INFERLAB_ERROR_LOG_FILE = "$PWD\.local\logs\api-errors.log"     # Use a different file
$env:INFERLAB_ERROR_LOG_FILE = "$PWD\.local\logs\worker-errors.log"  # for each process.
```

Each file is capped at 1 MB with four older copies. A record holds the time, error type, code
location and request or job ID, never the message. For an API 500, match `ref=` to the
`X-Request-ID` response header. Uvicorn also prints a full traceback for a 500 to its own
console; review that text before sharing it. In Docker, use `docker compose logs api`.

## Rotate credentials

| Credential | How | Effect |
| --- | --- | --- |
| Admin password, Docker | [LOCAL-RUNBOOK.md](LOCAL-RUNBOOK.md#rotate-credentials) | All sessions end |
| Admin password, native | Generate a hash as in [API.md](API.md#operator-setup-powershell), restart the API | All sessions end |
| TLS certificate | Same Docker section, or replace the native files; remove the old one from the trust store | Browser must trust the new one |
| PostgreSQL password, Docker | Below | API and worker need a restart |
| GitHub login | Revoke at GitHub **Settings > Applications**, then `gh auth login` | Publishing stops until then |
| Cloudflare login | Change the password, sign out other sessions, check recent Pages deployments | Public site keeps serving |

PostgreSQL in Docker, after stopping any native worker:

```powershell
docker compose stop api
docker compose exec db psql -U inferlab -d inferlab -c '\password inferlab'
# Write the same new value, with no line break. Use letters and digits only.
[IO.File]::WriteAllText("$PWD\.local\docker\secrets\db-password", (Read-Host 'New password'))
docker compose up --detach --wait --force-recreate api
```

If a secret reached Git, rotate it first. Removing the commit does not make it safe again.

## Back up and restore

Back up before every migration, and daily while active. Keep the newest seven.

**SQLite.** The copy is consistent while the API and worker run, and is integrity-checked:

```powershell
uv run --locked inferlab-ops backup "C:\LOCAL-BACKUP\inferlab-$(Get-Date -Format yyyyMMdd-HHmmss).db"
```

To restore, stop the API and worker first. Keep the damaged database until you are sure:

```powershell
$stamp = Get-Date -Format yyyyMMdd-HHmmss
Get-ChildItem .local -Filter 'inferlab.db*' | ForEach-Object { Rename-Item $_.FullName "damaged-$stamp-$($_.Name)" }
Copy-Item C:\LOCAL-BACKUP\inferlab-CHOSEN.db .local\inferlab.db
uv run --locked alembic upgrade head
uv run --locked inferlab-ops pause
uv run --locked inferlab-ops status
```

**PostgreSQL in Docker.** Use [these commands](LOCAL-RUNBOOK.md#back-up-and-restore).

After either restore, the database is as old as the backup:

- Pause first, as above. Jobs that were queued then are queued again and would run. Cancel the
  unwanted ones, then resume.
- Sign in again and rotate the admin password if the restore follows a compromise.
- Public reports are unaffected; they are in Git, not in the database.

## Remove a compromised tunnel

This project uses no tunnel ([ADR-003](ADR-003-cloud-database.md)), so any tunnel to this
laptop is unexpected unless you made it. Cut access first, investigate afterwards:

1. **Stop it locally**, in an administrator PowerShell. If that fails, disconnect the network.

   ```powershell
   Stop-Service cloudflared -ErrorAction SilentlyContinue
   Get-Process cloudflared, ngrok -ErrorAction SilentlyContinue | Stop-Process -Force
   ```

2. **Invalidate its token.** Stopping the local copy does not stop someone else's. In the
   Cloudflare dashboard: **Networking > Tunnels >** the tunnel **> Overview > Rotate token**, with
   **Also disconnect existing replicas** selected. Do not install the new token.
3. **Delete** the tunnel and the DNS record that points to it. For a tunnel created with the
   CLI: `cloudflared tunnel cleanup NAME`, then `cloudflared tunnel delete NAME`.
4. **End Access sessions:** Zero Trust **> Access controls > Applications > Edit > Revoke
   existing tokens**. Delete the application if it is no longer needed.
5. **Remove the service:** `cloudflared.exe service uninstall`, as administrator.
6. **Rotate** the admin password, and the database password if it could have been read.
7. **Verify:** `scripts\check-exposure.ps1` passes, and the old hostname fails from mobile data.
8. **Review** Activity for unknown sign-ins and jobs. If you cannot tell what was accessed,
   treat everything on the laptop that the tunnel could reach as exposed.

Steps 2 to 4 follow Cloudflare's [token](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/remote-tunnel-permissions/),
[CLI](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/tunnel-useful-commands/)
and [session](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/session-management/)
guides, read in December 2026. The dashboard location of tunnel deletion and the Windows
uninstall command were not confirmed there. Nothing in this section was tried on a real tunnel.

## Wrong or harmful public data

[Roll back or withdraw](DEPLOYMENT.md#roll-back-or-withdraw) works from any browser signed in to
Cloudflare; the laptop is not needed for a rollback.

## Retention

| Data | Kept | Removed by |
| --- | --- | --- |
| Audit events | 90 days | Worker at start and daily while idle, or `inferlab-ops prune` |
| Expired admin sessions | Until the next prune | Same |
| Error log files | 5 MB per process | Automatic rotation |
| Container logs | 30 MB per service | Docker rotation |
| Experiments, jobs, attempts, runs, reports, request keys | Until you archive them | Never automatic |

Pruning is permanent, works in batches of 500 and records a `retention` event. Preview it with
`inferlab-ops prune --dry-run`. If the worker never runs, neither does the automatic prune.
