"""Small AI-written example: repeat one pinned request and save Ollama's own counters.

This is not InferLab's benchmark runner. It measures no client latency or TTFT and checks
no output quality. Protocol and limits: docs/BENCHMARK-PROTOCOL.md

    uv run --locked python examples/ollama_baseline.py --output result.json
"""

import argparse
import hashlib
import json
import platform
import statistics
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

BASE_URL = "http://127.0.0.1:11434"
MODEL = "stable-code:3b-code-q4_0"
DIGEST = "e6b8d206c6681d122320b499f781a5a662b2b6eb8bf84b1dc8b60b99d1499b40"
# `performance-list` from experiments/plans/rtx4060/prompts.yaml.
PROMPT = (
    "Write the integers from 1 through 200 in ascending order, separated by a comma and one "
    "space. Do not add any explanation."
)
OPTIONS = {"num_ctx": 4096, "num_predict": 256, "temperature": 0, "seed": 42}
WARMUPS = 2
REPETITIONS = 10
COUNTERS = (
    "total_duration",
    "load_duration",
    "prompt_eval_count",
    "prompt_eval_duration",
    "eval_count",
    "eval_duration",
)


class BaselineError(Exception):
    """The run cannot be compared with the published baseline."""


def call(client: httpx.Client, method: str, path: str, body: object = None) -> dict[str, Any]:
    response = client.request(method, path, json=body)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise BaselineError("Ollama returned an unexpected response")
    return data


def one_run(client: httpx.Client, kind: str, index: int) -> dict[str, Any]:
    data = call(
        client,
        "POST",
        "/api/generate",
        {"model": MODEL, "prompt": PROMPT, "raw": True, "stream": False, "options": OPTIONS},
    )
    if data.get("done") is not True or not data.get("eval_count") or not data.get("eval_duration"):
        raise BaselineError("Ollama did not report a completed generation")
    return {
        "kind": kind,
        "index": index,
        "done_reason": data.get("done_reason"),
        **{f"{name}{'_ns' * name.endswith('duration')}": data.get(name) for name in COUNTERS},
        # The text stays local. Equal hashes show that the runs did the same work.
        "output_sha256": hashlib.sha256(str(data.get("response")).encode()).hexdigest(),
    }


def decode_rate(run: dict[str, Any]) -> float:
    """Output tokens per second of generation time, both as counted by Ollama."""
    return float(run["eval_count"] / (run["eval_duration_ns"] / 1e9))


def summarize(runs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    measured = [run for run in runs if run["kind"] == "measured"]
    rates = [decode_rate(run) for run in measured]
    return {
        "samples": len(measured),
        "decode_tokens_per_second": {
            "median": round(statistics.median(rates), 2),
            "min": round(min(rates), 2),
            "max": round(max(rates), 2),
        },
        "median_total_duration_ms": round(
            statistics.median(run["total_duration_ns"] / 1e6 for run in measured), 1
        ),
        "output_tokens": sorted({run["eval_count"] for run in measured}),
        "distinct_outputs": len({run["output_sha256"] for run in measured}),
    }


def gpu() -> dict[str, str] | None:
    try:
        line = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout.splitlines()[0]
        name, driver, memory = (part.strip() for part in line.split(","))
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None
    return {"name": name, "driver": driver, "memory": memory}


def run_baseline(client: httpx.Client, note: str) -> dict[str, Any]:
    installed = {
        item.get("name"): item.get("digest")
        for item in call(client, "GET", "/api/tags").get("models", [])
    }
    if installed.get(MODEL) != DIGEST:
        raise BaselineError(f"Install the exact pinned model first: ollama pull {MODEL}")
    started = datetime.now(UTC)
    runs = [one_run(client, "warmup", index) for index in range(WARMUPS)]
    runs += [one_run(client, "measured", index) for index in range(REPETITIONS)]
    resident = call(client, "GET", "/api/ps").get("models", [])
    loaded: dict[str, Any] = next((item for item in resident if item.get("name") == MODEL), {})
    return {
        "schema": "inferlab-example-baseline-1",
        "source": "Counters reported by Ollama. No client timing, TTFT or quality check.",
        "recorded_at": started.isoformat(timespec="seconds"),
        "note": note,
        "model": {"name": MODEL, "digest": DIGEST},
        "prompt_sha256": hashlib.sha256(PROMPT.encode()).hexdigest(),
        "options": OPTIONS,
        "environment": {
            "ollama": call(client, "GET", "/api/version").get("version"),
            "gpu": gpu(),
            "os": platform.platform(),
            "model_bytes": loaded.get("size"),
            "model_bytes_on_gpu": loaded.get("size_vram"),
        },
        "summary": summarize(runs),
        "runs": runs,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Repeat the published Ollama baseline")
    parser.add_argument("--output", type=Path, required=True, help="new JSON file to write")
    parser.add_argument("--note", default="", help="conditions, e.g. 'mains power, idle desktop'")
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error("the output file already exists; results are never overwritten")
    try:
        # trust_env=False: never send the request through a configured proxy.
        with httpx.Client(base_url=BASE_URL, timeout=300, trust_env=False) as client:
            result = run_baseline(client, args.note)
    except (httpx.HTTPError, BaselineError) as error:
        print(f"No result written: {error}", file=sys.stderr)
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(result["summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
