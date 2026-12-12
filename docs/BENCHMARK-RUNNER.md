# The Ollama benchmark runner

Runs an approved model through the job queue and measures it. It was written by an AI assistant at
the owner's explicit request. The plan it follows is
[BENCHMARK-RUNNER-DESIGN.md](BENCHMARK-RUNNER-DESIGN.md); how to use it is level 4 of the
[user guide](USER-GUIDE.md#4-run-benchmarks-through-the-queue).

## What happens in one job

1. **Check.** Ollama version, model digest, prompt checksum, GPU name and driver must equal what was
   approved. Any difference fails the job before a model is loaded.
2. **Prepare.** Warm: unload, load, and confirm the loaded model has the right digest and context.
   Cold: unload and confirm it is gone before every run, and check what was loaded after it.
3. **Measure.** One request at a time. The clock is read just before sending, at the first text and
   at the end. Warmups run first and are stored separately.
4. **Validate.** A run without token counts, or with contradictory times, fails the job. Nothing is
   estimated, and a failed run is never quietly replaced.

## What the numbers mean

| Column | Meaning |
| --- | --- |
| TTFT | Sending the request to receiving the first text, seen by the client. Includes loading in a cold run |
| Latency | Sending the request to the end of the answer |
| Tokens/s | Ollama's own token count divided by its own generation time. Excludes loading and prompt reading |

Peak memory and answer quality are stored as "not measured".

## Where the code is

| File | Job |
| --- | --- |
| `inferlab_core/benchmarking/runner.py` | The algorithm. No network or files, so tests use a scripted clock |
| `inferlab_core/engines/ollama_pinned.py` | Fixed settings, and proof of what is loaded |
| `inferlab_worker/ollama_runner.py` | Connects both to the worker: checks, cancel, stop |
| `inferlab_worker/ollama_setup.py` | `inferlab-runner-setup`, which writes the approval files |
| `inferlab_api/admission.py` | Lets the API offer only the approved models |
| `tests/test_runner.py` | Tests for all of the above |

## Decisions worth knowing

- **Hidden model settings are overridden.** A model can ship its own sampling penalties. For
  qwen3.5:9b they change the generated text, so the runner sets them all to neutral.
- **The prompt is sent raw**, without the model's chat template. Good for speed, useless for judging
  answers.
- **"Stopped" means Ollama no longer lists the model.** Ollama answers an unload request at once
  while generation can continue for half a minute, so that answer alone proves nothing. If Ollama
  does not confirm in time, the queue pauses.
- **Other models are not touched.** If one is loaded, the job fails instead of sharing the GPU.

## Limits

- Some models have a minimum context. qwen3.5:9b always gets at least 2048, so a smaller request
  fails with `validation_error` instead of being recorded wrongly.
- Power matters a lot and the app cannot control it. On battery the test laptop limits its GPU to
  40 W and runs about a fifth slower. Compare runs only when plugged in. The limit is saved in the
  job's trace file.
- The warm prompt repeats, so Ollama may reuse prompt work. Warm TTFT is not a prompt-speed test.
- "Cold" means the model was not in Ollama. Windows may still have the file cached in memory.
- Ollama does not report its build, so only its version is pinned.
- Only `Q4_K_M`, `Q5_K_M`, `Q8_0` and 16-bit models are accepted, with one built-in prompt. Add
  prompts in `PROMPTS` in `ollama_runner.py`, then run the setup again.
- The whole job is discarded if any run fails. A job stopped at its time limit leaves no trace file.

Trace files hold raw timings, never prompts or answers, and are deleted after 7 days by the next job.
