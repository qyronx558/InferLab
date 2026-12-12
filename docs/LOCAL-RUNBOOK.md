# Local Docker runbook

The Compose stack gives a reproducible local PostgreSQL, API and web console. It is
optional: the native commands in the [README](../README.md) still work. It is a
single-operator loopback stack, not a deployment target.

| Service | Purpose | Address on the host |
| --- | --- | --- |
| `web` | Built dashboard and `/admin` console, served by nginx | `https://127.0.0.1:5173` |
| `api` | FastAPI over HTTPS | `https://127.0.0.1:8000` |
| `db` | PostgreSQL 17, named volume `inferlab_db-data` | `127.0.0.1:55432` |
| `migrate` | One-shot `alembic upgrade head` on every `up` | none |
| `setup` | One-shot, opt-in: creates secrets and a certificate | none |
| `worker` | Opt-in, CPU-only; see [Worker](#worker-and-gpu) | none |

## Start

Prerequisite: Docker Desktop running with the WSL 2 backend. From the repository root
in PowerShell:

```powershell
docker compose build
docker compose run --rm setup      # First time only; prompts for an admin password.
docker compose up --detach --wait
docker compose ps
```

Expected: `db`, `api` and `web` are `healthy`. `migrate` exits 0 and is listed only by
`docker compose ps --all`.

`setup` writes to the Git-ignored `.local/docker` directory and keeps files that
already exist. The admin password (12 characters minimum) is stored only as an
Argon2id hash. Treat the whole directory as secret.

Stop the native dev servers first, because they use the same ports. To change a port,
copy `.env.example` to `.env`, edit it, then run `docker compose build` again: the API
address is compiled into the web bundle.

### Trust the certificate

Login requires HTTPS, and the browser must accept the certificate for both the web and
API origins. Choose one:

- **Per browser session.** Open `https://127.0.0.1:8000/health`, accept the warning,
  then do the same for `https://127.0.0.1:5173`. If the API origin is skipped, the
  console reports that it cannot reach the API.
- **For your Windows user.** Windows asks for confirmation:

  ```powershell
  Import-Certificate -FilePath .local\docker\tls\cert.pem -CertStoreLocation Cert:\CurrentUser\Root
  # Undo:
  Get-ChildItem Cert:\CurrentUser\Root | Where-Object Subject -eq 'CN=InferLab local development' | Remove-Item
  ```

  The certificate covers only `localhost` and `127.0.0.1` and is not a CA, so it cannot
  vouch for other sites. Keep `.local\docker\tls\key.pem` private. It lasts 365 days.

### What works after start

The public dashboard, admin login, experiment list and worker status. New submissions
return `runner_not_configured` until you wire an owner-written admission provider; see
[API.md](API.md). This is the same as running natively.

## Stop

```powershell
docker compose stop     # Keep containers; resume with `docker compose up --detach --wait`.
docker compose down     # Remove containers; keep the database volume.
```

`api` normally exits with 143, which is a handled SIGTERM. Exit 137 means Docker had to
kill a process after its grace period. Restart policy is `no`, so nothing comes back by
itself after a reboot.

**Data loss:** `docker compose down --volumes` permanently deletes the database. Make a
backup first.

## Worker and GPU

Run GPU inference and the worker **natively on Windows**. The containers deliberately
have no GPU access:

- The engine adapters accept loopback origins only. Inside a container, loopback is the
  container, so it cannot reach Ollama or llama-server on Windows. Allowing
  `host.docker.internal` would weaken that SSRF boundary.
- CUDA in Docker Desktop needs the WSL 2 backend, a Windows NVIDIA driver with WSL
  support, and CUDA images of several GB. Do not install a Linux GPU driver inside WSL.
- WSL 2 adds a virtualization layer and its own memory limit. Results from it are a
  different hardware condition and must not be mixed with native results.
- 8 GB of VRAM is shared with the desktop and any other GPU process. Containers do not
  partition it.

Point a native worker at the Compose database. The [user guide](USER-GUIDE.md#4-run-benchmarks-through-the-queue)
has the full steps for the included Ollama runner. For your own plugin, see [WORKER.md](WORKER.md):

```powershell
$password = (Get-Content .local\docker\secrets\db-password -Raw).Trim()
$env:INFERLAB_DATABASE_URL = "postgresql+psycopg://inferlab:$password@127.0.0.1:55432/inferlab"
$env:INFERLAB_WORKER_POLICY_FILE = 'C:\LOCAL-CONFIG\worker-policy.json'
$env:INFERLAB_RUNNER_FACTORY = 'owner_inferlab.runner:create_runner'
uv run --locked inferlab-worker
```

The optional worker container is for testing a CPU-only plugin. Put the policy and
plugin module in `.local/docker/worker`, set both worker variables in `.env`, then run
`docker compose --profile worker up --detach`. Unconfigured, it prints "not configured"
and exits 0.

**Never run the native and container workers together.** Each one takes an OS file lock
to protect the GPU, but Windows and the container do not share that lock. The database
allows only one active job, but that does not replace the GPU lock.

## Back up and restore

```powershell
docker compose exec -T db pg_dump -U inferlab -Fc -f /tmp/inferlab.dump inferlab
docker compose cp db:/tmp/inferlab.dump .local\inferlab.dump
```

Restoring replaces current data. Stop every writer, including a native worker:

```powershell
docker compose stop api
docker compose cp .local\inferlab.dump db:/tmp/restore.dump
docker compose exec -T db pg_restore -U inferlab -d inferlab --clean --if-exists --exit-on-error /tmp/restore.dump
docker compose up --detach --wait
```

`up` applies pending migrations automatically, so back up before starting a newer
version of the code.

## Rotate credentials

```powershell
# Admin password; every existing session is revoked.
docker compose run --rm setup python docker/provision.py --rotate-admin
docker compose restart api

# TLS certificate, for example after it expires.
docker compose down
Remove-Item .local\docker\tls\cert.pem, .local\docker\tls\key.pem
docker compose run --rm setup
docker compose up --detach --wait
```

PostgreSQL reads `db-password` only when its volume is first created. Editing or
deleting that file later locks the apps out of the existing database, so keep it with
your backups.

For failed jobs, the stop switch, SQLite backups and compromise, see the
[incident runbook](INCIDENT-RUNBOOK.md).

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `cannot find the file specified ... dockerDesktopLinuxEngine` | Start Docker Desktop and wait until it is running. |
| `db` exits with "superuser password is not specified" | The stack was started before `setup`. Run `docker compose down`, then `setup`, then `up`. |
| `ports are not available` | Something else uses the port, often a native dev server. Stop it or change the port in `.env`. |
| `password authentication failed` | `db-password` no longer matches the volume. Restore the original file. |
| Console says it cannot reach the API | Accept or trust the certificate for `https://127.0.0.1:8000` too. |
| `invalid_origin` at login | Open `https://127.0.0.1:5173`, not `localhost`. |
| A service is unhealthy | `docker compose logs --tail 50 api` (or `db`, `web`, `migrate`). |

## Verify

```powershell
uv run --locked python scripts/verify_docker_stack.py
uv run --locked pytest tests/test_docker_stack.py
```

The first command needs Docker. It builds a disposable `inferlab-verify` project with
its own ports, secrets and volume, checks startup, login, outage recovery, shutdown,
persistence and rotation, then removes it. It does not touch the `inferlab` stack. The
second is static, runs in CI and checks port binding, privileges, secret handling, image
pins and the build-context allowlist.

## Security and limits

- Ports bind to `127.0.0.1`. Do not change that or forward them. Uvicorn listens on
  `0.0.0.0` only inside its container.
- App containers run as a non-root user with a read-only filesystem and no Linux
  capabilities. PostgreSQL uses its official entrypoint, which starts as root and then
  drops to its own user.
- Secrets are mounted files, absent from images and `docker inspect`. Anyone who can use
  your Docker daemon or read `.local/docker` can read them.
- `.dockerignore` is an allowlist, so weights, databases, `.env` files and `.local`
  never enter a build.
- Base images are pinned by digest and do not receive security fixes until the digests
  are updated.
- Verified on Docker Desktop for Windows. On native Linux, uid 10001 needs access to
  `.local/docker`.
