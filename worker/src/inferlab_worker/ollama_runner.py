"""Runner plugin for a local Ollama server. Setup and method: docs/BENCHMARK-RUNNER.md

INFERLAB_RUNNER_FACTORY = inferlab_worker.ollama_runner:create_runner
"""

import asyncio
import hashlib
import json
import os
import subprocess
import time
from collections.abc import Coroutine
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from inferlab_api.contracts import ExperimentConfig, Model, RunMetrics
from inferlab_core.benchmarking.runner import (
    BenchmarkPlan,
    ConditionError,
    InvalidRun,
    PerfCounter,
    RunRecord,
    RunTrace,
    SettingsError,
    run_benchmark,
)
from inferlab_core.engines.errors import EngineError, EngineTimeoutError
from inferlab_core.engines.ollama import OllamaEngine
from inferlab_core.engines.ollama_pinned import (
    OllamaSettings,
    PinnedOllamaEngine,
    installed_digests,
    loaded_models,
    unload,
)
from inferlab_core.engines.protocol import GenerationRequest

from .contracts import Cancellation, ExecutionIdentity, RunBatch, RunnerFailure, WorkerPolicy

METHODOLOGY = "ollama-stream-v1"
ENGINE_BUILD = "not reported by Ollama"
TRACE_DAYS = 7
# Public, synthetic prompts. An experiment can name one, never supply its own text.
PROMPTS = {
    "performance-list": (
        "Write the integers from 1 through 200 in ascending order, separated by a comma and one "
        "space. Do not add any explanation."
    ),
}
# Loading a model can take minutes. The worker enforces the job's own, shorter deadline.
TIMEOUT = httpx.Timeout(connect=5, read=3600, write=10, pool=5)
PROBE_TIMEOUT = httpx.Timeout(connect=1, read=2, write=1, pool=1)


def prompt_sha256(prompt_id: str) -> str:
    return hashlib.sha256(PROMPTS[prompt_id].encode()).hexdigest()


def gpu_identity() -> tuple[str, str, int] | None:
    """Name, driver version and memory (MiB) of the first NVIDIA GPU."""
    query = "--query-gpu=name,driver_version,memory.total"
    try:
        output = subprocess.run(
            ["nvidia-smi", query, "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout
        name, driver, memory = (part.strip() for part in output.splitlines()[0].split(","))
        return name, driver, int(memory)
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None


def gpu_power_limit_watts() -> float | None:
    """A laptop on battery can halve this, which changes every speed."""
    query = "--query-gpu=enforced.power.limit"
    try:
        output = subprocess.run(
            ["nvidia-smi", query, "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout
        return float(output.splitlines()[0])
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None


def _measurement(value: float | None, unit: str, missing: str = "no_samples") -> dict[str, object]:
    reason = missing if value is None else None
    return {"value": value, "unavailable_reason": reason, "unit": unit}


def to_run_metrics(record: RunRecord, config: ExperimentConfig, attempt: int) -> RunMetrics:
    return RunMetrics.model_validate(
        {
            "id": f"RUN-{record.kind}-{record.repetition}",  # The worker assigns the final ID.
            "experiment_id": config.experiment_id,
            "attempt": attempt,
            "state": "complete",
            "condition": config.condition,
            "kind": record.kind,
            "repetition": record.repetition,
            "recorded_at": datetime.now(UTC),
            "input_tokens": record.input_tokens,
            "output_tokens": record.output_tokens,
            "ttft": _measurement(record.ttft_ms, "ms"),
            "request_latency": _measurement(record.request_latency_ms, "ms"),
            "decode_throughput": _measurement(record.decode_tps, "tok/s"),
            "peak_vram": _measurement(None, "MiB", "not_measured"),
            "quality": _measurement(None, "score", "not_measured"),
            "error_code": None,
        }
    )


class OllamaRunner:
    def __init__(
        self,
        policy: WorkerPolicy,
        trace_directory: Path | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.policy = policy
        self.trace_directory = trace_directory
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        # trust_env=False: prompts never pass through a configured proxy.
        return httpx.AsyncClient(trust_env=False, transport=self.transport)

    def _model(self, config: ExperimentConfig) -> Model:
        model = next((m for m in self.policy.registry.models if m.id == config.model_id), None)
        if model is None:
            raise RunnerFailure("validation_error")
        return model

    def verify_installation(self, config: ExperimentConfig, expected: ExecutionIdentity) -> bool:
        """Compare what is installed now with what the experiment was approved for."""
        if (
            config.engine_id != "ollama"
            or config.engine_build != ENGINE_BUILD
            or expected.methodology_version != METHODOLOGY
            or config.prompt_id not in PROMPTS
            or expected.workload_sha256 != prompt_sha256(config.prompt_id)
        ):
            return False
        gpu = gpu_identity()
        if gpu is None or gpu[:2] != (expected.device_name, expected.driver_version):
            return False

        async def check() -> bool:
            async with self._client() as client:
                engine = OllamaEngine(client=client)
                version = (await engine.health_check()).version
                digests = await installed_digests(engine)
            return (
                version == config.engine_version
                and digests.get(self._model(config).name) == config.model_sha256
            )

        try:
            return asyncio.run(check())
        except EngineError:
            raise RunnerFailure("engine_unavailable") from None

    def run(self, config: ExperimentConfig, attempt: int, cancellation: Cancellation) -> RunBatch:
        settings = OllamaSettings(
            model=self._model(config).name,
            digest=config.model_sha256,
            context_tokens=config.context_tokens,
            temperature=config.sampling.temperature,
            top_p=config.sampling.top_p,
            seed=config.sampling.seed,
            gpu_layers=config.gpu_layers,
            keep_alive_seconds=config.timeout_seconds + 60,
        )
        plan = BenchmarkPlan(
            request=GenerationRequest(
                settings.model, PROMPTS[config.prompt_id], config.max_output_tokens
            ),
            condition=config.condition,
            warmups=config.warmups,
            repetitions=config.repetitions,
        )
        traces: list[RunTrace] = []
        runs: list[RunMetrics] = []
        power_limit = gpu_power_limit_watts()

        async def keep(record: RunRecord) -> None:
            runs.append(to_run_metrics(record, config, attempt))

        async def benchmark() -> None:
            async with self._client() as client:
                engine = PinnedOllamaEngine(settings, timeout=TIMEOUT, client=client)
                try:
                    await run_benchmark(
                        plan,
                        engine=engine,
                        lifecycle=engine,
                        clock=PerfCounter(),
                        traces=traces,
                        on_record=keep,
                    )
                finally:
                    self._save_trace(config, attempt, engine, traces, power_limit)

        try:
            asyncio.run(_until_cancelled(benchmark(), cancellation))
        except EngineTimeoutError:
            raise RunnerFailure("timeout") from None
        except (InvalidRun, SettingsError):
            raise RunnerFailure("validation_error") from None
        except (ConditionError, EngineError):
            raise RunnerFailure("engine_unavailable") from None
        return RunBatch(runs=runs)

    def stop_and_confirm(self) -> bool:
        """Unload every approved model and confirm that Ollama no longer lists it.

        A generation cannot outlive its loaded model, and Ollama drops a load whose client has
        gone, so absence shows that this worker's GPU work has ended. If Ollama cannot answer,
        nothing is proven and the queue pauses.
        """

        async def stop() -> bool:
            async with self._client() as client:
                engine = OllamaEngine(timeout=PROBE_TIMEOUT, client=client)
                approved = {model.name for model in self.policy.registry.models}
                for item in await loaded_models(engine):
                    if item.name in approved and not await unload(
                        engine, item.name, timeout_seconds=2.5
                    ):
                        return False
            return True

        try:
            return asyncio.run(stop())
        except EngineError:
            return False

    def _save_trace(
        self,
        config: ExperimentConfig,
        attempt: int,
        engine: PinnedOllamaEngine,
        traces: list[RunTrace],
        power_limit: float | None,
    ) -> None:
        """Keep raw timings locally for a week. Never prompts or generated text."""
        if self.trace_directory is None:
            return
        self.trace_directory.mkdir(parents=True, exist_ok=True)
        for old in self.trace_directory.glob("trace-*.json"):
            if old.stat().st_mtime < time.time() - TRACE_DAYS * 86400:
                old.unlink(missing_ok=True)
        clock = time.get_clock_info("perf_counter")
        data = {
            "experiment_id": config.experiment_id,
            "attempt": attempt,
            "methodology": METHODOLOGY,
            "clock": {"resolution_seconds": clock.resolution, "monotonic": clock.monotonic},
            "gpu_power_limit_watts": power_limit,
            "loaded_model": asdict(engine.loaded) if engine.loaded else None,
            "runs": [asdict(trace) for trace in traces],
        }
        path = self.trace_directory / f"trace-{config.experiment_id}-{attempt}.json"
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


async def _until_cancelled(work: Coroutine[Any, Any, None], cancellation: Cancellation) -> None:
    """Stop the request within a quarter second of a cancel, closing its connection."""
    task = asyncio.create_task(work)
    while not (await asyncio.wait({task}, timeout=0.25))[0]:
        if cancellation.is_set():
            task.cancel()
            await asyncio.wait({task})
            raise RunnerFailure("worker_lost")  # The worker records it as cancelled.
    task.result()


def create_runner() -> OllamaRunner:
    path = Path(os.environ["INFERLAB_WORKER_POLICY_FILE"])
    policy = WorkerPolicy.model_validate_json(path.read_bytes())
    return OllamaRunner(policy, path.resolve().parent / "traces")
