# Presenting InferLab

## Three-minute demo

Before you start: Ollama running, the model pulled, one baseline run done so the model is loaded,
and the admin console open and signed in. Rehearse the commands.

| Time | Show | Say |
| --- | --- | --- |
| 0:00 | Live site, Overview | "How fast will a model run on my laptop? Most numbers online can't be checked. InferLab keeps each result with the conditions behind it. The badge says demo data: these figures are invented to show the interface." |
| 0:25 | Compare | "Comparisons show model version, settings, samples and hardware, and state what differs, so a difference isn't mistaken for a cause." |
| 0:50 | Terminal: run the baseline | "This is real. Two warmups, ten requests, pinned model, my RTX 4060." |
| 1:20 | The result | "About 120 tokens per second. The first request, before the model was loaded, once took 47 seconds. Mixing that in would give a meaningless average." |
| 1:45 | README diagram | "The GPU is never on the internet. The site is static files, so it works with my laptop off." |
| 2:10 | Admin console, Stop all work | "Jobs are leased. If the laptop sleeps, the old worker can't overwrite newer results. This is the stop switch." |
| 2:35 | Release checklist | "It isn't version 1.0. Real jobs run through the queue, but no measured report is published yet. I directed AI tools to build this, including the benchmark runner, and this page shows what is proven and what isn't." |

If the live run fails, open the saved file in `experiments/baselines` and say it is a saved run.

## Resume bullets

True today:

- Directed AI coding assistants to build InferLab, a local LLM benchmarking platform (React,
  TypeScript, FastAPI, PostgreSQL/SQLite), in more than 20 scoped pull requests with automated checks.
- Deployed a static results site on Cloudflare Pages with no hosting fee that stays available when
  the local API and worker are off.
- Set the security boundary for a single-GPU job system: loopback-only services, one authenticated
  admin, bounded jobs and no public inference endpoint.
- Published a reproducible baseline of a 3B model on an RTX 4060 Laptop GPU (about 120 tokens/s
  median, 2 sessions of 10 runs) with raw data and protocol.
- Directed the design and testing of a GPU benchmark runner measuring time to first token and
  throughput under separate warm and cold conditions, with verified stop and crash recovery.

Use a bullet only if you can explain it without notes.

Do not claim:

- That you wrote the benchmark runner, metric functions, worker or interface by hand.
- Any speedup or "faster than" figure. No two configurations have been compared.
- A hosted GPU, round-the-clock availability, production users or an uptime figure.
- The dashboard's numbers. They are demo data.

## Questions to prepare for

| Question | Where the answer is |
| --- | --- |
| Why separate warm and cold runs? | [Measured performance](CASE-STUDY.md#measured-performance) |
| What does a fencing token prevent? | [WORKER.md](WORKER.md) |
| Why not just put the API online? | [ADR-001](ADR-001-zero-cost.md), [ADR-003](ADR-003-cloud-database.md) |
| How much memory does context use? | [METRICS.md](METRICS.md) |
| Which parts did AI write? | [Who built what](CASE-STUDY.md#who-built-what) |
