# Reproduce the published baseline

One pinned request, repeated, using the counters Ollama reports about itself. It takes a few
minutes. It answers one question: how fast does this model generate text on this machine once it
is loaded?

## What is fixed

| Item | Value |
| --- | --- |
| Model | `stable-code:3b-code-q4_0`, digest `e6b8d206c668…`; the script refuses any other build |
| Prompt | `performance-list` in `experiments/plans/rtx4060/prompts.yaml`, 27 tokens, public and synthetic |
| Settings | Context 4096, at most 256 output tokens, temperature 0, seed 42 |
| Condition | Warm: 2 warmups are recorded but excluded |
| Samples | 10 measured requests, one at a time |

The model's bundled licence allows research and non-commercial use only. Read it with
`ollama show stable-code:3b-code-q4_0 --license`.

## Steps

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and
   [Ollama](https://ollama.com/download), and start Ollama. The baseline used Ollama 0.40.22.
2. Get the code and the model (1.6 GB):

   ```powershell
   git clone https://github.com/qyronx558/InferLab.git; cd InferLab
   ollama pull stable-code:3b-code-q4_0
   ```

3. Plug in the laptop, and close games and other GPU programs.
4. Run it, and describe your conditions:

   ```powershell
   uv run --locked python examples/ollama_baseline.py --output my-result.json --note "mains power, idle desktop"
   ```

5. Compare `my-result.json` with the files in [experiments/baselines](../experiments/baselines).

## What counts as reproduced

- The run finishes with 10 samples of 256 output tokens each.
- `distinct_outputs` is 1: every request did the same work.
- `model_bytes_on_gpu` equals `model_bytes`. If it is lower, part of the model ran on the CPU.
- On the same GPU, engine version and power settings, the median should be close to 120 tokens/s.
  On other hardware it will differ, and that is a result, not a failure.

The output text can differ between engine versions or GPUs, so a different hash alone is not a
problem.

## How the number is calculated

`decode tokens/s = eval_count / (eval_duration_ns / 1,000,000,000)`, per request, then the median.
Both inputs come from [Ollama's API](https://docs.ollama.com/api/generate). Minimum and maximum are
reported beside it. Every raw run is in the JSON file, so you can check the arithmetic.

## What it does not measure

Time to first token as a user sees it, cold starts, several users at once, long prompts, output
quality, power draw or cost. Prompt-processing speed is deliberately not reported: the prompt is
tiny and repeated, so the engine may reuse earlier work. The [benchmark runner](BENCHMARK-RUNNER.md)
measures time to first token and cold starts.

The script never saves the generated text, contacts only `127.0.0.1` and never overwrites a file.
