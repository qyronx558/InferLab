# How to use InferLab

Pick the level you need. Each one works without the next.

| Level | You get | You need | Works today |
| --- | --- | --- | --- |
| 1. Browse | The public site | A browser | Yes, with demo data |
| 2. Measure | A real speed number for your GPU | uv, Ollama | Yes |
| 3. Operate | Admin console, stop switch, activity log | Docker Desktop | Yes, but it cannot run jobs yet |
| 4. Benchmark | Jobs that run through the queue | Your own runner code | **No: you write this** |
| 5. Publish | Your results on the public site | GitHub, Cloudflare | Yes, with a reviewed JSON file |

## 1. Browse

Open <https://inferlab.pages.dev>. **Compare** puts two configurations side by side and states
what differs between them. **Methodology** explains the metrics. A `DEMO DATA` badge means the
numbers are invented to show the interface.

## 2. Measure your GPU

Follow the [benchmark protocol](BENCHMARK-PROTOCOL.md). In the result:

- `median` is the typical speed in tokens per second. As a rough guide, a token is a bit less than
  a word.
- `min` and `max` far apart mean something else was using the machine. Run it again.
- `model_bytes_on_gpu` below `model_bytes` means the model did not fit, which makes it much slower.

## 3. Open the admin console

With Docker Desktop running, in PowerShell from the project folder:

```powershell
docker compose build
docker compose run --rm setup            # First time only; choose an admin password.
docker compose up --detach --wait
```

1. Open `https://127.0.0.1:8000/health` and accept the certificate warning.
2. Open `https://127.0.0.1:5173/admin`, accept it again, and sign in.
3. **Experiments** lists jobs, **Activity** shows what happened, and **Stop all work** is the stop
   switch.
4. Finish with `docker compose down`. Your data is kept.

New experiments are refused with "No operator runner is configured" until level 4 is done.
Problems: [local runbook](LOCAL-RUNBOOK.md#troubleshooting).

## 4. Add your own benchmark runner

This is the part the project leaves for you, and the part worth explaining in an interview.

1. Read [BENCHMARK-RUNNER-DESIGN.md](BENCHMARK-RUNNER-DESIGN.md), then
   [METRICS.md](METRICS.md).
2. Start outside the queue: stream one request through `OllamaEngine`, note the time before
   sending, at the first text and at the end, and compute time to first token with `ttft_ms`.
3. Add warmups and repetitions. Compare your speed with the baseline from level 2; a large gap
   means a bug in one of them.
4. Wrap it in the plugin interface in [WORKER.md](WORKER.md#runner-plugin-boundary), including a
   real check that the engine has stopped.
5. Supply the approved model list and provenance to the API, as described in [API.md](API.md).
6. Queue a short experiment, start the worker, and watch it in the console.

Keep your own commits for this separate, so your authorship is visible in the history.

## 5. Publish a result

```powershell
uv run --locked python scripts/publish_release.py prepare --fixture C:\LOCAL-REVIEW\reports.json
# Read every file in .local\publish\v1, then use the hash it printed:
uv run --locked python scripts/publish_release.py push --approve <SHA256>
```

`push` opens a pull request; merging it updates the site. The repository is public, so data is
public as soon as you push. See [PRIVATE-CONNECTIVITY.md](PRIVATE-CONNECTIVITY.md).

## Everyday commands

| Need | Command |
| --- | --- |
| What is happening? | `uv run --locked inferlab-ops status` |
| Stop everything | `uv run --locked inferlab-ops pause` |
| Back up | `uv run --locked inferlab-ops backup C:\LOCAL-BACKUP\name.db` (SQLite) |
| Something broke | [Incident runbook](INCIDENT-RUNBOOK.md) |
