# v1.0 release checklist

Review of the project against the [PRD](PRD.md) and its
[15 release gates](DEFINITION-OF-DONE.md), 2026-12-12.

**Verdict: not ready for v1.0.** The benchmark runner works, but no measured report is published, so
gates D10 and D11 cannot pass. Until then, describe it as a pre-release.

## Must be done before v1.0

- [x] Benchmark runner with time to first token and a real check that the engine stopped. Written by
      AI at the owner's request (D07, D09, D10).
- [x] Run one real experiment through the queue: 2 warmups, 10 repetitions (D10). Done on battery.
- [ ] Owner reads the runner and can explain how it measures.
- [ ] Repeat that experiment on mains power, so it can be published (D10).
- [ ] Publish that report, so the site shows real data instead of demo data (D02, D11, D12).
- [ ] Have another person repeat a published result and record what happened (D10).
- [ ] Practise a rollback of the live site once (D12).
- [ ] Open the site on a phone with mobile data and the laptop off (D01).
- [ ] Let the laptop sleep during a job and confirm recovery (D07).
- [ ] Restore a backup together with a published release (D15).
- [ ] Record the Cloudflare plan and current usage (D14).
- [ ] Choose a licence. Without one, others have no permission to reuse the code.
- [ ] Re-run `scripts/verify_docker_stack.py` with the current code.
- [ ] Set the version to 1.0.0, tag the commit and write release notes.

## Gates

"Automated" means the CPU tests cover it with simulated runners. The owner still signs off.

| Gate | State | Evidence or gap |
| --- | --- | --- |
| D01 Public site without laptop | Partly | Live-site tests pass with the local API, web and database off. Phone check open |
| D02 Publication boundary | Partly | Export tests pass. No real report published |
| D03 Admin only | Automated | `tests/test_api.py` |
| D04 Session and origin | Automated | `tests/test_api.py` |
| D05 Bounded input | Automated | `tests/test_api.py`, `tests/test_contracts.py` |
| D06 Durable queue | Automated | `tests/test_api.py`, `tests/test_worker.py` |
| D07 Offline and recovery | Partly | Real worker killed during GPU work, recovered on attempt 2; real sleep open |
| D08 Bounded retries | Automated | `tests/test_worker.py` |
| D09 Cancel, timeout, stop switch | Partly | Real GPU job stopped and unloaded; real timeout open |
| D10 Honest measurement | **Open** | [First queue runs](CASE-STUDY.md#first-runs-through-the-queue) exist, on battery; not repeated by another person |
| D11 Every figure traceable | **Open** | No measured report on the dashboard |
| D12 Safe publishing | Partly | Rejections tested; real release and rollback open |
| D13 Usable and responsive | Automated | Browser tests at desktop and 375 px widths |
| D14 Free and CPU-only | Partly | CI is CPU-only; usage record open |
| D15 Audit and recovery | Partly | SQLite restore rehearsed; release restore open |

## Differences from the PRD

| PRD | Now |
| --- | --- |
| Empty public site before the first publication | Shows labelled demo data |
| Report detail page `/reports/:id` | Reports are listed on one page |
| Publish review screen `/admin/publish` and publication API | Command line only; nothing creates `published_reports` rows |
| Attempt history in the console | Stored, but only the latest job is shown |
| Two automatic attempts, one worker, local database, no tunnel | As specified |
| Stretch: charts, exports, llama.cpp connector, PostgreSQL | Built early |
| Stretch: GPU telemetry, quantization, concurrency, quality tests | Designed, not built |

## Every release

- [ ] CI is green, and every local check in [RELEASE-GATES.md](RELEASE-GATES.md) passes.
- [ ] No secret, private prompt or local path in the diff or the staged release.
- [ ] Every number traces to a saved run, or is marked as demo data.
- [ ] Any comparison changes one thing at a time and names both conditions.
- [ ] "Who built what" in the [case study](CASE-STUDY.md#who-built-what) is still true.
- [ ] Back up, merge, then run the live check in [DEPLOYMENT.md](DEPLOYMENT.md).
