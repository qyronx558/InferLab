# InferLab case study

## The problem

People choose a local language model and a GPU from speed numbers that often cannot be checked: no
exact model file, no settings, no sample count, and first-run loading time mixed with normal use.
Two such numbers cannot be compared fairly.

InferLab is two things:

1. **A private lab** on one laptop, where the owner queues a bounded experiment, runs it on the
   GPU and keeps the evidence.
2. **A public site** that shows only results the owner has reviewed, each with its conditions.

It is for someone deciding what a given GPU can run, and for engineers who want to see how a
measurement was made. It is not a chatbot, a model host or a public GPU service.

## Architecture

```mermaid
flowchart TB
  subgraph Internet
    V[Visitor] --> P[Cloudflare Pages<br/>React build + checksummed JSON]
    GH[GitHub repository + CPU-only CI] --> P
  end
  subgraph Laptop[Laptop: every port on 127.0.0.1]
    C[Admin console, HTTPS] -->|session + CSRF| API[FastAPI]
    API --> DB[(SQLite or PostgreSQL)]
    W[Worker] <-->|lease, heartbeat, results| DB
    W -->|separate process| R[Runner plugin<br/>not written yet]
    R --> E[Ollama or llama.cpp] --> GPU[RTX 4060 Laptop, 8 GB]
    DB --> X[Export: validate, strip private data, hash]
  end
  X -->|owner approves the exact hash| GH
```

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> leased: worker claims with a new fencing token
  leased --> running
  running --> completed: all results saved in one transaction
  leased --> failed
  running --> failed
  failed --> queued: at most one automatic retry
  queued --> cancelled
  running --> cancelled: after the engine is confirmed stopped
```

Decisions that shaped it:

| Decision | Reason | Cost |
| --- | --- | --- |
| Publish static files, not a live API | Works with the laptop off; free; nothing to attack | Results change only on release |
| One GPU job at a time | 8 GB of memory; overlapping jobs would spoil measurements | Slow queue |
| Database as the queue | No extra service; survives restarts | Needs leases and fencing |
| Expiring lease plus fencing token | A worker that wakes from sleep cannot overwrite newer results | More states to test |
| Pause if the engine stop is unconfirmed | Never run two GPU jobs by accident | Needs a person to resume |

## Measured performance

On 2026-12-12, on an RTX 4060 Laptop GPU (8 GB, driver 610.91), Ollama 0.40.22, Windows 11, mains
power. Model: stable-code 3B, Q4_0, context 4096. Warm, one request at a time, 256 output tokens.

| Session | Samples | Median tokens/s | Min to max | Median request time |
| --- | --- | --- | --- | --- |
| [Run 1](../experiments/baselines/2026-12-12-stable-code-3b-q4_0-run1.json) | 10 | 119.92 | 119.44 to 120.09 | 2151.8 ms |
| [Run 2](../experiments/baselines/2026-12-12-stable-code-3b-q4_0-run2.json) | 10 | 119.76 | 119.35 to 120.03 | 2154.8 ms |

These are Ollama's own counters, collected by a small AI-written example, not by InferLab's queue
or a finished benchmark runner. [Repeat them yourself](BENCHMARK-PROTOCOL.md).

What the data shows:

- **Generation is stable.** The medians differ by 0.1% between sessions, and the spread inside each
  is under 1%. All 20 measured outputs were identical, so every sample did the same work.
- **Writing the answer is almost all of the time.** About 99% of a warm request is token
  generation, so a faster prompt step would not help this short-prompt case.
- **The first request is a different thing.** In run 1 the first warmup took 47.5 s, of which 30.4 s
  was loading the model. Averaging it in would have hidden both facts. It is a single observation,
  not a cold-start benchmark.
- **Memory matches the theory.** The project's cache formula gives 1.342 GB for this model at 4096
  tokens (assuming 2-byte values). Adding the 1.609 GB model file predicts 2.951 GB. Ollama
  reported 2.944 GB, all on the GPU: 0.2% apart. Context length therefore costs nearly as much
  memory here as the model itself.

What it does not show: a speedup. Only one configuration was measured, so there is nothing to
compare it with, and nothing here says the model's answers are good. Numbers on the public
dashboard are synthetic demo data and are unrelated to this table.

## Screenshots

| Public comparison (demo data) | Local admin console (real API, empty test database) |
| --- | --- |
| ![Compare page with demo data](images/compare-demo-data.png) | ![Activity page with the stop switch on](images/admin-activity.png) |

## Limitations

- **No benchmark runner.** The queue, worker and safety checks are tested with simulated runners;
  no real model has run through them.
- The published-report schema does not accept Q4_0 models, so the baseline above lives in the
  repository, not on the dashboard.
- One laptop, one GPU and one operator. Heat, power plan and background programs affect results.
- The lab is available only while the laptop is on. There is no uptime promise and no alerting.
- Not tested: real laptop sleep during a job, stopping a real GPU engine, and the latest changes in
  the Docker stack.

## Cost

| Item | Monthly fee | What you still pay or risk |
| --- | --- | --- |
| Cloudflare Pages (site) | 0 | 500 builds a month; terms can change |
| GitHub and CI | 0 for a public repository | CPU only |
| Domain | 0 (`pages.dev`) | A custom domain costs money |
| Database, API, worker | 0 (local) | Only while the laptop is on |
| GPU | 0 (already owned) | Laptop, electricity, wear |
| Cloud GPU, telemetry, cloud database | Not used | None |

Limits and sources: [ADR-001](ADR-001-zero-cost.md). Free tiers are not guaranteed.

## Security model

| Threat | Protection | What remains |
| --- | --- | --- |
| Stranger uses the GPU | No route from the internet; all ports on loopback | A compromised laptop |
| Website leaks private data | Field allowlist, secret and path scan, approval of an exact hash | Published data cannot be recalled |
| Stolen or forged admin request | Argon2id password, secure cookie, CSRF and exact-origin checks, lockout, rate limits | One account, no second factor |
| Malicious job input | Only registered models and prompts; no shell, URL or file path | The runner plugin is trusted code |
| Runaway job | Token, time and queue limits; stop switch | An engine that ignores stop needs a person |
| Altered site data | SHA-256 check in the browser | Whoever controls hosting controls both |

Details: [ADR-002](ADR-002-single-admin-auth.md), [ADR-003](ADR-003-cloud-database.md),
[incident runbook](INCIDENT-RUNBOOK.md). There has been no outside security review.

## Who built what

| Part | Origin |
| --- | --- |
| Scope, zero-cost and no-public-GPU rules, stage order, merges, accounts and deployment | Owner |
| Staged prompts in the [rulebook](../InferLab_Production_Prompt_Rulebook.pdf) that directed the work | Prepared for the owner; authorship of the text is not recorded here |
| React interface, API, worker, database, tests, documentation | AI-generated under the owner's direction |
| Python metric functions and engine connectors (`packages/inferlab_core`) | AI-generated under the owner's direction |
| Baseline script and its first run | AI-generated and AI-run on the owner's laptop, at the owner's request |
| **Owner's own Python algorithms** | **None yet.** The benchmark runner is reserved for the owner |
| Model execution | [Ollama](https://ollama.com), which does the actual inference |
| Frameworks | React, Vite, Tailwind, shadcn/ui, TanStack Query, Plotly; FastAPI, Pydantic, SQLAlchemy, Alembic, httpx, argon2 |

Update this table when you write the runner, and not before.

## Similar products

Checked on each product's own site on 2026-12-12.

| Product | What it does | How InferLab differs |
| --- | --- | --- |
| [Artificial Analysis](https://artificialanalysis.ai/methodology) | Company that measures quality, speed and price of models and hosted APIs | InferLab looks at your own GPU, not cloud APIs |
| [MLPerf Inference](https://mlcommons.org/benchmarks/inference-datacenter/) (MLCommons) | Industry benchmark suite for datacenter systems | Far larger and stricter; not for one laptop |
| [MLPerf Client](https://mlcommons.org/benchmarks/client/) (MLCommons) | LLM and image benchmark for personal computers | The closest established equivalent |
| [LocalScore](https://www.localscore.ai/) (Mozilla Builders project) | Tests local models and collects public scores | Crowd database; InferLab is one owner's reviewed evidence |
| [GuideLLM](https://github.com/vllm-project/guidellm) (vLLM project) | Load-tests model servers | For servers with many users |
| [AIPerf](https://github.com/ai-dynamo/aiperf) | Measures latency and throughput of model servers | Same |
| [llama-bench](https://github.com/ggml-org/llama.cpp/blob/master/tools/llama-bench/README.md) (llama.cpp) | Command-line speed test | A tool without storage, review or publishing |

These are more mature than InferLab. Its value is as a small, inspectable example of the whole path
from a bounded GPU job to a reviewed public result, not as a competitor.
