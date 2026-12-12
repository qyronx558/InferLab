# How to use InferLab

Pick the level you need. Each one works without the next.

| Level | You get | You need | Works today |
| --- | --- | --- | --- |
| 1. Browse | The public site | A browser | Yes, with demo data |
| 2. Measure | A real speed number for your GPU | uv, Ollama | Yes |
| 3. Operate | Admin console, stop switch, activity log | Docker Desktop | Yes |
| 4. Benchmark | Jobs that run through the queue | Level 3, Ollama, an NVIDIA GPU | Yes; tested without Docker |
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

## 4. Run benchmarks through the queue

You need level 3 running, Ollama running, and a `Q4_K_M`, `Q5_K_M`, `Q8_0` or 16-bit model that fits
your GPU. **Plug the laptop in**: on battery the GPU is much slower.

**Once**, approve a model you already have (`ollama list`) and restart the API:

```powershell
uv sync --locked
uv run --locked inferlab-runner-setup --model qwen3.5:9b --output .local\docker\runner
Add-Content .env 'INFERLAB_ADMISSION_FILE=/etc/inferlab/runner/admission.json' -Encoding ascii
docker compose build; docker compose up --detach --wait
```

**Each time**, start the worker in its own window and leave it open. Ctrl+C stops it:

```powershell
$password = (Get-Content .local\docker\secrets\db-password -Raw).Trim()
$env:INFERLAB_DATABASE_URL = "postgresql+psycopg://inferlab:$password@127.0.0.1:55432/inferlab"
$env:INFERLAB_WORKER_POLICY_FILE = '.local\docker\runner\policy.json'
$env:INFERLAB_RUNNER_FACTORY = 'inferlab_worker.ollama_runner:create_runner'
uv run --locked inferlab-worker
```

1. In the console choose **New experiment**. A good first one: context 2048, input 64, output 256,
   temperature 0, top-p 1, seed 42, 2 warmups, 10 repetitions, timeout 900.
2. Choose **Queue experiment** and watch it go from queued to completed.
3. Read the numbers in a second window, with the same `INFERLAB_DATABASE_URL`. The ID is under the
   title in the console:

```powershell
uv run --locked inferlab-ops results exp-your-id
```

After updating Ollama, the model or the GPU driver, jobs fail with `validation_error` on purpose. Run
the setup command again, then restart the API (`docker compose restart api`) and the worker.

If a job fails with `engine_unavailable`, Ollama is not running or another model is loaded. Check with
`ollama ps`, and free the GPU with `ollama stop <model>`.

What is measured, and how: [BENCHMARK-RUNNER.md](BENCHMARK-RUNNER.md).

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
| Read a finished benchmark | `uv run --locked inferlab-ops results exp-your-id` |
| Stop everything | `uv run --locked inferlab-ops pause` |
| Back up | `uv run --locked inferlab-ops backup C:\LOCAL-BACKUP\name.db` (SQLite) |
| Something broke | [Incident runbook](INCIDENT-RUNBOOK.md) |
