# ADR-003: No cloud database or public tunnel for the MVP

Date: 2026-12-12. Status: accepted. Provider facts were checked on this date.

## Decision

Do not provision Neon, and do not expose FastAPI through a tunnel. Published data stays
in static, checksummed files on Cloudflare Pages. The database stays on the owner's
laptop. Reviewed reports leave it through an outbound-only
[private publish process](PRIVATE-CONNECTIVITY.md).

## Why a cloud database is not needed

| Question | Finding |
| --- | --- |
| Does the public site read a database? | No. It reads `/data/v1` from its own origin, and its content security policy blocks every other origin. |
| Must results be readable with the laptop off? | Already true: Pages serves them. |
| Do several machines share the queue? | No. One worker and one GPU are on the same laptop as the database. |
| Does it improve safety? | No. It adds an internet-reachable store of queue, session and audit data, plus a credential to protect. |
| Is PostgreSQL itself needed? | The optional [Docker stack](LOCAL-RUNBOOK.md) provides it locally. |

The current worker is also a poor fit for Neon's free plan. Compute pauses only after
5 idle minutes, and the worker polls every 5 seconds, so it would never pause while the
worker runs. At the smallest size (0.25 CU), the free 100 CU-hours last
100 / 0.25 = 400 hours, about 17 days. Neon then suspends that project's compute until
the next billing period.

## Why there is no tunnel

- A tunnel to FastAPI would put the GPU queue's control plane on the internet to solve a
  problem the MVP does not have.
- An Access-protected hostname needs an active domain on Cloudflare. Buying one breaks the
  zero-cost rule in [ADR-001](ADR-001-zero-cost.md).
- Quick tunnels (`trycloudflare.com`) need no domain, but by default anyone with the URL
  can reach the service. They are prohibited for this project.
- The API already refuses remote administration: it accepts only loopback `Host` headers,
  and login requires a loopback HTTPS origin. Do not relax either check just to make a
  tunnel work.

## Reconsider when

- a second machine must submit or run jobs;
- results must appear publicly without a reviewed deployment;
- remote administration is required and a Cloudflare domain already exists; or
- published data outgrows the 100-report limit.

The conditional Neon and tunnel procedures are in
[PRIVATE-CONNECTIVITY.md](PRIVATE-CONNECTIVITY.md). Neither has been provisioned.
