# InferLab

A local lab for measuring how fast language models run on your own GPU, and a public site
for showing reviewed results.

**[Live site](https://inferlab.pages.dev)** (demo data) · [Case study](docs/CASE-STUDY.md) ·
[How to use it](docs/USER-GUIDE.md) · [Reproduce the benchmark](docs/BENCHMARK-PROTOCOL.md)

![Public dashboard, showing synthetic demo data](docs/images/overview-demo-data.png)

## Why

"Will this model run well on my laptop?" is hard to answer honestly. Speed depends on the exact
model file, settings, hardware and whether the model was already loaded, and many posted numbers
leave those out. InferLab keeps every result attached to the conditions that produced it, and
shows a missing value as missing instead of zero.

## Status

| Part                                                         | State                                                                                               |
| ------------------------------------------------------------ | --------------------------------------------------------------------------------------------------- |
| Public website                                               | Live on free hosting; shows **synthetic demo data**, labelled as such                               |
| Local API, admin console, job queue, worker                  | Work and are tested with simulated runners                                                          |
| Ollama and llama.cpp connectors                              | Implemented, tested against mocks                                                                   |
| Real measurement                                             | [One small baseline](docs/CASE-STUDY.md#measured-performance): stable-code 3B at about 120 tokens/s |
| Benchmark runner (time to first token, cold starts, quality) | **Not written yet.** Reserved for the project owner                                                 |

So this is not v1.0 yet. The [release checklist](docs/RELEASE-CHECKLIST-V1.md) lists what is left.
There is no hosted GPU: everything that runs a model runs on the owner's laptop, when it is on.

## How it fits together

```mermaid
flowchart LR
  V[Visitor] -->|HTTPS| P[Cloudflare Pages<br/>static site + reviewed JSON]
  subgraph L[Owner's laptop, loopback only]
    A[Admin console] --> API[FastAPI] --> DB[(Database<br/>and job queue)]
    W[Worker<br/>one GPU job at a time] --> DB
    W --> R[Benchmark runner<br/>not written yet] --> E[Ollama or llama.cpp<br/>on the GPU]
  end
  DB -->|reviewed and approved export| G[GitHub pull request] --> P
```

No arrow points from the internet into the laptop. The site keeps working when the laptop is off.

## Try it

To reproduce the baseline you need [uv](https://docs.astral.sh/uv/), [Ollama](https://ollama.com)
and about 2 GB of free disk space. An NVIDIA GPU is optional, but changes the result.

```powershell
git clone https://github.com/qyronx558/InferLab.git; cd InferLab
ollama pull stable-code:3b-code-q4_0
uv run --locked python examples/ollama_baseline.py --output my-result.json
```

To run the dashboard locally, install Node.js 22.13+ (22.x) or 24.x, then:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup.ps1
npm.cmd run dev:web      # http://127.0.0.1:5173
```

The [user guide](docs/USER-GUIDE.md) continues with the admin console, your own runner and
publishing.

## Who built what

The code, including the Python metric functions, was written by AI assistants under the owner's
direction. The owner set the scope and constraints, worked through it in reviewed stages, and
operates the deployment. Details and third-party credits are in the
[case study](docs/CASE-STUDY.md#who-built-what).

## Documentation

| Read                                                                                                                               | For                                                                |
| ---------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| [Case study](docs/CASE-STUDY.md)                                                                                                   | Purpose, design, results, limits, cost, security, similar products |
| [User guide](docs/USER-GUIDE.md)                                                                                                   | Step-by-step use                                                   |
| [Benchmark protocol](docs/BENCHMARK-PROTOCOL.md)                                                                                   | Repeating the published baseline                                   |
| [Release checklist](docs/RELEASE-CHECKLIST-V1.md)                                                                                  | Review against the original requirements                           |
| [Demo script and resume bullets](docs/PORTFOLIO-KIT.md)                                                                            | Presenting the project                                             |
| [Development guide](docs/DEVELOPMENT.md)                                                                                           | Setup, commands, checks                                            |
| [Deployment](docs/DEPLOYMENT.md), [Docker](docs/LOCAL-RUNBOOK.md), [incidents](docs/INCIDENT-RUNBOOK.md)                           | Operating it                                                       |
| [PRD](docs/PRD.md), [architecture](docs/ARCHITECTURE.md), [API](docs/API.md), [worker](docs/WORKER.md), [metrics](docs/METRICS.md) | Design detail                                                      |
