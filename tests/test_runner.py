"""Benchmark runner: scripted clock, fake engine and fake Ollama. No GPU, model or sleeping."""

import asyncio
import json
import os
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import httpx
import pytest

from inferlab_api.admission import FileRunner, runner_from_environment
from inferlab_api.contracts import ExperimentConfig
from inferlab_core.benchmarking.metrics import engine_decode_tps
from inferlab_core.benchmarking.runner import (
    BenchmarkPlan,
    ConditionError,
    InvalidRun,
    RunRecord,
    RunTrace,
    finalize_run,
    observe_streamed_request,
    run_benchmark,
    summarize_runs,
)
from inferlab_core.engines.protocol import GenerationMetadata, GenerationRequest, GenerationResult
from inferlab_worker import ollama_runner, ollama_setup
from inferlab_worker.contracts import ExecutionIdentity, RunnerFailure, WorkerPolicy
from inferlab_worker.ollama_runner import OllamaRunner, prompt_sha256

MS = 1_000_000
REQUEST = GenerationRequest("m", "p", 8)
FINAL = GenerationMetadata(eval_duration_ns=50 * MS, prompt_eval_count=5, eval_count=8)


class Clock:
    def __init__(self) -> None:
        self.now = 1_000 * MS

    def now_ns(self) -> int:
        return self.now


def event(text: str = "", *, thinking: str = "", final: bool = False) -> GenerationResult:
    metadata = FINAL if final else GenerationMetadata()
    return GenerationResult(
        model="m",
        text=text,
        thinking=thinking,
        done=final,
        done_reason="stop" if final else None,
        metadata=metadata,
    )


class FakeEngine:
    """Plays (milliseconds to wait, event or error) steps; only iteration advances time."""

    def __init__(self, clock: Clock, steps: list[tuple[int, GenerationResult | Exception]]) -> None:
        self.clock, self.steps, self.calls, self.closed = clock, steps, 0, 0

    async def stream_generate(
        self, request: GenerationRequest
    ) -> AsyncGenerator[GenerationResult, None]:
        self.calls += 1
        try:
            for wait, step in self.steps:
                self.clock.now += wait * MS
                if isinstance(step, Exception):
                    raise step
                yield step
        finally:
            self.closed += 1


class FakeLifecycle:
    """Every preparation costs 5 seconds, which must never appear in a measurement."""

    def __init__(self, clock: Clock, log: list[str], lose_after: int = 99) -> None:
        self.clock, self.log, self.lose_after = clock, log, lose_after

    async def _do(self, name: str) -> None:
        self.clock.now += 5_000 * MS
        self.log.append(name)

    async def unload_and_verify(self) -> None:
        await self._do("unload")

    async def preload_and_verify(self) -> None:
        await self._do("preload")

    async def verify_resident(self) -> None:
        await self._do("resident")
        if self.log.count("resident") > self.lose_after:
            raise ConditionError("gone")


NORMAL: list[tuple[int, GenerationResult | Exception]] = [
    (120, event("a")),
    (80, event(final=True)),
]


async def observe(steps: list[tuple[int, GenerationResult | Exception]]) -> RunTrace:
    clock, trace = Clock(), RunTrace("measured", 0)
    engine: Any = FakeEngine(clock, steps)
    try:
        await observe_streamed_request(engine, REQUEST, trace, clock)
    finally:
        assert engine.closed == 1
    return trace


@pytest.mark.anyio
async def test_known_timeline() -> None:
    record = finalize_run(await observe(NORMAL))
    assert (record.ttft_ms, record.request_latency_ms) == (120, 200)
    assert record.decode_tps == 160  # 8 tokens in 50 ms, from the engine.
    assert (record.input_tokens, record.output_tokens) == (5, 8)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("steps", "ttft", "chunks"),
    [
        (
            [(10, event()), (10, event(thinking="hm")), (5, event("a")), (5, event(final=True))],
            25,
            1,
        ),
        ([(7, event(" ")), (5, event("a")), (5, event(final=True))], 7, 2),
        ([(30, event("a", final=True))], 30, 1),
        ([(30, event(final=True))], None, 0),
    ],
    ids=["metadata-and-thinking-ignored", "whitespace-counts", "content-in-final", "empty-answer"],
)
async def test_first_content(
    steps: list[tuple[int, GenerationResult | Exception]], ttft: float | None, chunks: int
) -> None:
    trace = await observe(steps)
    assert finalize_run(trace).ttft_ms == ttft
    assert trace.content_chunks == chunks


def test_incomplete_or_contradictory_evidence_is_rejected() -> None:
    complete: dict[str, Any] = {
        "start_ns": 10,
        "first_content_ns": 20,
        "done_ns": 30,
        "metadata": FINAL,
    }
    finalize_run(RunTrace("measured", 0, **complete))
    for change in (
        {"done_ns": None},
        {"metadata": None},
        {"metadata": GenerationMetadata(prompt_eval_count=5)},
        {"first_content_ns": 40},
        {"start_ns": 25},
    ):
        with pytest.raises(InvalidRun):
            finalize_run(RunTrace("measured", 0, **{**complete, **change}))


@pytest.mark.anyio
async def test_warm_and_cold_preparation_stay_outside_the_measurement() -> None:
    expected = {
        ("warm", 2): ["preload"] + ["resident"] * 5,
        ("cold", 0): ["unload", "resident"] * 3,
    }
    for (condition, warmups), steps in expected.items():
        clock, log = Clock(), list[str]()
        engine: Any = FakeEngine(clock, NORMAL)
        plan = BenchmarkPlan(REQUEST, condition, warmups, 3)  # type: ignore[arg-type]
        records = await run_benchmark(
            plan, engine=engine, lifecycle=FakeLifecycle(clock, log), clock=clock, traces=[]
        )
        assert log == steps
        assert [(r.kind, r.repetition) for r in records] == [
            *(("warmup", i) for i in range(warmups)),
            *(("measured", i) for i in range(3)),
        ]
        assert {r.request_latency_ms for r in records} == {200}


@pytest.mark.anyio
async def test_failure_stops_the_series_without_a_replacement() -> None:
    clock, traces = Clock(), list[RunTrace]()
    broken: list[tuple[int, GenerationResult | Exception]] = [(9, event("a")), (1, OSError())]
    engine: Any = FakeEngine(clock, broken)
    plan = BenchmarkPlan(REQUEST, "warm", 0, 3)
    with pytest.raises(OSError):
        await run_benchmark(
            plan, engine=engine, lifecycle=FakeLifecycle(clock, []), clock=clock, traces=traces
        )
    assert engine.calls == 1
    assert traces[0].first_content_ns is not None  # Evidence of the failed run is kept.
    assert traces[0].done_ns is None

    engine = FakeEngine(clock, NORMAL)
    with pytest.raises(ConditionError):
        await run_benchmark(
            plan, engine=engine, lifecycle=FakeLifecycle(clock, [], 1), clock=clock, traces=[]
        )
    assert engine.calls == 1  # The second run lost residency, so it was never sent.


def test_plan_bounds() -> None:
    for condition, warmups, repetitions in (("cold", 1, 3), ("warm", 6, 3), ("warm", 0, 0)):
        with pytest.raises(ValueError):
            BenchmarkPlan(REQUEST, condition, warmups, repetitions)  # type: ignore[arg-type]


def test_summary_uses_measured_runs_and_never_invents_a_value() -> None:
    def record(kind: Any, ttft: float | None, latency: float, output: int = 8) -> RunRecord:
        return RunRecord(kind, 0, ttft, latency, 100.0, 5, output)

    summary = summarize_runs(
        [record("warmup", 999, 999), *(record("measured", n, n * 2) for n in (10, 30, 20))]
    )
    assert (summary.samples, summary.ttft_ms_median, summary.request_latency_ms_median) == (
        3,
        20,
        40,
    )
    mixed = summarize_runs([record("measured", 10, 20), record("measured", None, 20, 9)])
    assert mixed.ttft_ms_median is None and not mixed.same_output_length
    empty = summarize_runs([])
    assert (empty.samples, empty.decode_tps_median) == (0, None)


def test_engine_decode_rate() -> None:
    assert engine_decode_tps(100, 2_000 * MS) == 50
    for missing in ((None, 1), (1, None), (0, 5), (5, 0)):
        assert engine_decode_tps(*missing) is None
    with pytest.raises(ValueError):
        engine_decode_tps(-1, 5)


# --- Worker plugin against a fake Ollama ---

TAG, DIGEST = "toy:1b", "a" * 64
GPU = ("Test GPU", "1.2", 8192)


class FakeOllama:
    def __init__(self) -> None:
        self.version, self.digest, self.quantization = "9.9", DIGEST, "Q4_K_M"
        self.context_override: int | None = None
        self.loaded: dict[str, dict[str, Any]] = {}
        self.stuck = False
        self.requests: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/version":
            return httpx.Response(200, json={"version": self.version})
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": TAG, "digest": self.digest}]})
        if path == "/api/ps":
            return httpx.Response(200, json={"models": list(self.loaded.values())})
        body = json.loads(request.content)
        if path == "/api/show":
            details = {"parameter_size": "1B", "quantization_level": self.quantization}
            info = {"general.architecture": "toy", "toy.context_length": 4096}
            return httpx.Response(
                200, json={"details": details, "model_info": info, "license": "\n MIT \nmore"}
            )
        self.requests.append(body)
        if body["keep_alive"] == 0:
            if not self.stuck:
                self.loaded.pop(body["model"], None)
            return httpx.Response(200, json={"done": True})
        self.loaded[body["model"]] = {
            "name": body["model"],
            "digest": self.digest,
            "size": 10,
            "size_vram": 10,
            "context_length": self.context_override or body["options"]["num_ctx"],
        }
        if "prompt" not in body:
            return httpx.Response(200, json={"done": True})
        lines = [
            {"model": TAG, "response": "1, ", "done": False},
            {
                "model": TAG,
                "response": "",
                "done": True,
                "done_reason": "length",
                "prompt_eval_count": 29,
                "eval_count": 16,
                "eval_duration": 100 * MS,
            },
        ]
        return httpx.Response(200, text="\n".join(json.dumps(line) for line in lines))


class Flag:
    def __init__(self) -> None:
        self.value = False

    def is_set(self) -> bool:
        return self.value


@pytest.fixture
def ollama(monkeypatch: pytest.MonkeyPatch) -> FakeOllama:
    monkeypatch.setattr(ollama_runner, "gpu_identity", lambda: GPU)
    monkeypatch.setattr(ollama_setup, "gpu_identity", lambda: GPU)
    monkeypatch.setattr(ollama_runner, "gpu_power_limit_watts", lambda: 40.0)
    return FakeOllama()


def approve(ollama: FakeOllama, tag: str = TAG) -> tuple[WorkerPolicy, FileRunner]:
    async def build() -> tuple[WorkerPolicy, FileRunner]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(ollama)) as client:
            policy, admission = await ollama_setup.build([tag], client)
        return policy, FileRunner(admission)

    return asyncio.run(build())


@pytest.fixture
def approved(ollama: FakeOllama) -> tuple[WorkerPolicy, FileRunner]:
    return approve(ollama)


def config_for(policy: WorkerPolicy, **changes: Any) -> ExperimentConfig:
    engine, model = policy.registry.engines[0], policy.registry.models[0]
    return ExperimentConfig.model_validate(
        {
            "experiment_id": "exp-1",
            "engine_id": engine.id,
            "engine_version": engine.version,
            "engine_build": engine.build,
            "seed_supported": True,
            "model_id": model.id,
            "model_revision": model.revision,
            "model_sha256": model.sha256,
            "quantization": model.quantization,
            "workload_id": "performance-list-v1",
            "prompt_id": "performance-list",
            "condition": "warm",
            "context_tokens": 1024,
            "input_token_budget": 64,
            "max_output_tokens": 16,
            "sampling": {"temperature": 0.0, "top_p": 1.0, "seed": 42},
            "warmups": 1,
            "repetitions": 2,
            "concurrency": 1,
            "timeout_seconds": 300,
            "gpu_device_id": "gpu-0",
            "gpu_layers": None,
            **changes,
        }
    )


def identity(admission: FileRunner, config: ExperimentConfig) -> ExecutionIdentity:
    found = admission.resolve(config)
    return ExecutionIdentity(
        device_name=found.hardware.device_name,
        driver_version=found.hardware.driver_version,
        workload_sha256=found.workload.sha256,
        methodology_version=found.methodology_version,
    )


def plugin(policy: WorkerPolicy, ollama: FakeOllama, traces: Path | None = None) -> OllamaRunner:
    return OllamaRunner(policy, traces, httpx.MockTransport(ollama))


def test_setup_describes_the_installed_model(
    approved: tuple[WorkerPolicy, FileRunner], ollama: FakeOllama
) -> None:
    model = approved[0].registry.models[0]
    assert (model.name, model.sha256, model.license_name) == (TAG, DIGEST, "MIT more")
    assert (model.id, model.max_context_tokens) == ("toy-1b-aaaaaaaa", 4096)
    assert ollama.requests == []  # Approval loads and generates nothing.
    with pytest.raises(ValueError, match="not installed"):
        approve(ollama, "other:1b")
    ollama.quantization = "Q4_0"
    with pytest.raises(ValueError, match="Q4_0"):
        approve(ollama)


def test_verification_detects_every_changed_pin(
    approved: tuple[WorkerPolicy, FileRunner], ollama: FakeOllama, monkeypatch: pytest.MonkeyPatch
) -> None:
    policy, admission = approved
    config = config_for(policy)
    expected, runner = identity(admission, config), plugin(policy, ollama)
    assert runner.verify_installation(config, expected)
    changed = expected.model_copy(
        update={"workload_sha256": prompt_sha256("performance-list")[::-1]}
    )
    assert not runner.verify_installation(config, changed)
    ollama.version = "10"
    assert not runner.verify_installation(config, expected)
    ollama.version, ollama.digest = "9.9", "b" * 64
    assert not runner.verify_installation(config, expected)
    ollama.digest = DIGEST
    monkeypatch.setattr(ollama_runner, "gpu_identity", lambda: ("Test GPU", "new driver", 8192))
    assert not runner.verify_installation(config, expected)


def test_warm_run_pins_settings_and_keeps_only_timings(
    approved: tuple[WorkerPolicy, FileRunner], ollama: FakeOllama, tmp_path: Path
) -> None:
    policy, _ = approved
    batch = plugin(policy, ollama, tmp_path).run(config_for(policy), 1, Flag())
    assert [(run.kind, run.repetition) for run in batch.runs] == [
        ("warmup", 0),
        ("measured", 0),
        ("measured", 1),
    ]
    assert batch.runs[1].decode_throughput.value == 160
    assert batch.runs[1].peak_vram.unavailable_reason == "not_measured"
    unloading, loading, *generations = ollama.requests
    assert unloading["keep_alive"] == 0 and "prompt" not in loading
    assert len(generations) == 3
    for sent in generations:
        assert sent["raw"] is True and sent["keep_alive"] == 360
        assert sent["options"] == {**loading["options"], "num_predict": 16}
        assert sent["options"]["num_ctx"] == 1024 and sent["options"]["presence_penalty"] == 0
    saved = (tmp_path / "trace-exp-1-1.json").read_text(encoding="utf-8")
    assert len(json.loads(saved)["runs"]) == 3
    assert json.loads(saved)["gpu_power_limit_watts"] == 40
    assert "integers" not in saved and "1, " not in saved


def test_cold_run_unloads_before_every_request(
    approved: tuple[WorkerPolicy, FileRunner], ollama: FakeOllama
) -> None:
    policy, _ = approved
    plugin(policy, ollama).run(config_for(policy, condition="cold", warmups=0), 1, Flag())
    assert ["prompt" in sent for sent in ollama.requests] == [False, True] * 2


def test_wrong_condition_is_never_measured(
    approved: tuple[WorkerPolicy, FileRunner], ollama: FakeOllama
) -> None:
    policy, _ = approved
    ollama.context_override = 2048
    with pytest.raises(RunnerFailure, match="validation_error"):
        plugin(policy, ollama).run(config_for(policy), 1, Flag())
    assert not any("prompt" in sent for sent in ollama.requests)
    cold = config_for(policy, condition="cold", warmups=0)
    with pytest.raises(RunnerFailure, match="validation_error"):
        plugin(policy, ollama).run(cold, 1, Flag())
    ollama.requests.clear()
    ollama.loaded.clear()
    ollama.context_override = None
    ollama.loaded = {"other": {"name": "other", "digest": "c" * 64}}
    with pytest.raises(RunnerFailure, match="engine_unavailable"):
        plugin(policy, ollama).run(config_for(policy), 1, Flag())
    assert not any("prompt" in sent for sent in ollama.requests)


def test_cancellation_stops_before_the_next_request(
    approved: tuple[WorkerPolicy, FileRunner], ollama: FakeOllama, tmp_path: Path
) -> None:
    policy, _ = approved
    flag = Flag()

    async def slow(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/generate" and b'"prompt"' in request.content:
            flag.value = True
            await asyncio.Event().wait()  # Never answers.
        return ollama(request)

    runner = OllamaRunner(policy, tmp_path, httpx.MockTransport(slow))
    with pytest.raises(RunnerFailure):
        runner.run(config_for(policy), 1, flag)
    assert len(json.loads((tmp_path / "trace-exp-1-1.json").read_text())["runs"]) == 1


def test_stop_requires_proof(approved: tuple[WorkerPolicy, FileRunner], ollama: FakeOllama) -> None:
    policy, _ = approved
    runner = plugin(policy, ollama)
    assert runner.stop_and_confirm()  # Nothing loaded.
    ollama.loaded = {
        name: {"name": name, "digest": DIGEST} for name in (TAG, "someone-elses:model")
    }
    assert runner.stop_and_confirm()
    assert list(ollama.loaded) == ["someone-elses:model"]  # Never unload unapproved models.
    ollama.loaded, ollama.stuck = {TAG: {"name": TAG, "digest": DIGEST}}, True
    assert not runner.stop_and_confirm()

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    assert not OllamaRunner(policy, None, httpx.MockTransport(refuse)).stop_and_confirm()


def test_admission_file(
    approved: tuple[WorkerPolicy, FileRunner], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    policy, admission = approved
    monkeypatch.delenv("INFERLAB_ADMISSION_FILE", raising=False)
    assert runner_from_environment() is None
    path = tmp_path / "admission.json"
    path.write_text(admission.admission.model_dump_json(), encoding="utf-8")
    monkeypatch.setitem(os.environ, "INFERLAB_ADMISSION_FILE", str(path))
    loaded = runner_from_environment()
    assert loaded is not None and loaded.registry() == policy.registry
    assert loaded.resolve(config_for(policy, gpu_layers=12)).hardware.gpu_layers == 12
    with pytest.raises(ValueError):
        loaded.resolve(config_for(policy, workload_id="unknown"))
