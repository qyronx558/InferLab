"""Engine-neutral benchmark algorithm: prepare, observe one stream, validate, repeat.

AI-written at the owner's explicit request; see docs/BENCHMARK-RUNNER.md for the method.
No HTTP, files, database or wall clock here: every dependency is passed in, so the whole
algorithm is testable with a scripted clock and no model.
"""

import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from statistics import median
from typing import Literal, Protocol

from inferlab_core.engines.protocol import EngineProtocol, GenerationMetadata, GenerationRequest

from .metrics import elapsed_ms, engine_decode_tps, ttft_ms

Condition = Literal["warm", "cold"]
Kind = Literal["warmup", "measured"]


class ConditionError(Exception):
    """The requested warm or cold condition could not be proven, so the run is not accepted."""


class SettingsError(ConditionError):
    """The engine did not apply the requested settings. Trying again cannot help."""


class InvalidRun(ValueError):
    """The engine finished, but its evidence is incomplete or contradictory."""


class MonotonicClock(Protocol):
    def now_ns(self) -> int: ...


class PerfCounter:
    def now_ns(self) -> int:
        return time.perf_counter_ns()


class ModelLifecycle(Protocol):
    """Each call must verify the resulting state, and raise ConditionError otherwise."""

    async def unload_and_verify(self) -> None: ...

    async def preload_and_verify(self) -> None: ...

    async def verify_resident(self) -> None: ...


@dataclass(frozen=True)
class BenchmarkPlan:
    request: GenerationRequest
    condition: Condition
    warmups: int
    repetitions: int

    def __post_init__(self) -> None:
        if not 0 <= self.warmups <= 5 or not 1 <= self.repetitions <= 20:
            raise ValueError("Use 0-5 warmups and 1-20 repetitions")
        if self.condition == "cold" and self.warmups:
            raise ValueError("A cold benchmark cannot have warmups")


@dataclass
class RunTrace:
    """Raw observations, filled in as they happen so a failed run still leaves evidence."""

    kind: Kind
    repetition: int
    start_ns: int | None = None
    first_content_ns: int | None = None
    done_ns: int | None = None
    content_chunks: int = 0  # Chunks are not guaranteed to be single tokens.
    stop_reason: str | None = None
    metadata: GenerationMetadata | None = None


@dataclass(frozen=True)
class RunRecord:
    kind: Kind
    repetition: int
    ttft_ms: float | None
    request_latency_ms: float
    decode_tps: float | None
    input_tokens: int
    output_tokens: int


async def observe_streamed_request(
    engine: EngineProtocol, request: GenerationRequest, trace: RunTrace, clock: MonotonicClock
) -> None:
    """Time one request from just before it is sent until its completion event."""
    async with aclosing(engine.stream_generate(request)) as events:
        # Creating the generator sends nothing; the first iteration does.
        trace.start_ns = clock.now_ns()
        async for event in events:
            arrived = clock.now_ns()  # Before any other work, so ours is not measured.
            if event.text:  # Whitespace counts. Thinking-only and empty events do not.
                trace.content_chunks += 1
                if trace.first_content_ns is None:
                    trace.first_content_ns = arrived
            if event.done:
                trace.done_ns = arrived
                trace.stop_reason = event.done_reason
                trace.metadata = event.metadata


def finalize_run(trace: RunTrace) -> RunRecord:
    """Turn complete observations into metrics. Missing evidence is never guessed."""
    metadata = trace.metadata
    if trace.start_ns is None or trace.done_ns is None or metadata is None:
        raise InvalidRun("The stream did not complete")
    if metadata.prompt_eval_count is None or metadata.eval_count is None:
        raise InvalidRun("The engine did not report token counts")
    if trace.first_content_ns is not None and trace.first_content_ns > trace.done_ns:
        raise InvalidRun("First content arrived after completion")
    try:
        return RunRecord(
            kind=trace.kind,
            repetition=trace.repetition,
            ttft_ms=ttft_ms(trace.start_ns, trace.first_content_ns),
            request_latency_ms=elapsed_ms(trace.start_ns, trace.done_ns),
            decode_tps=engine_decode_tps(metadata.eval_count, metadata.eval_duration_ns),
            input_tokens=metadata.prompt_eval_count,
            output_tokens=metadata.eval_count,
        )
    except ValueError:
        raise InvalidRun("Clock readings or engine counters are contradictory") from None


async def run_benchmark(
    plan: BenchmarkPlan,
    *,
    engine: EngineProtocol,
    lifecycle: ModelLifecycle,
    clock: MonotonicClock,
    traces: list[RunTrace],
    on_record: Callable[[RunRecord], Awaitable[None]] | None = None,
) -> tuple[RunRecord, ...]:
    """Run a fixed number of requests, one after another. Any failure stops the series.

    Warm: load the model, run the warmups, then measure, checking before every request that
    the model is still loaded. Cold: unload and verify before every measured request, so each
    one includes loading, then check what was loaded. Preparation is never inside a measured
    interval.
    """
    if plan.condition == "warm":
        await lifecycle.preload_and_verify()
    slots: list[tuple[Kind, int]] = [("warmup", index) for index in range(plan.warmups)]
    slots += [("measured", index) for index in range(plan.repetitions)]
    records: list[RunRecord] = []
    for kind, repetition in slots:
        if plan.condition == "cold":
            await lifecycle.unload_and_verify()
        else:
            await lifecycle.verify_resident()
        trace = RunTrace(kind, repetition)
        traces.append(trace)
        await observe_streamed_request(engine, plan.request, trace, clock)
        if plan.condition == "cold":
            # Loading happened inside the request, so its settings can only be checked now.
            await lifecycle.verify_resident()
        record = finalize_run(trace)
        records.append(record)
        if on_record is not None:
            await on_record(record)
    return tuple(records)


@dataclass(frozen=True)
class RunSummary:
    samples: int
    ttft_ms_median: float | None
    request_latency_ms_median: float | None
    decode_tps_median: float | None
    same_output_length: bool


def summarize_runs(records: Sequence[RunRecord]) -> RunSummary:
    """Medians of measured runs only. No samples means no value, never zero."""
    measured = [record for record in records if record.kind == "measured"]

    def middle(values: Sequence[float | None]) -> float | None:
        known = [value for value in values if value is not None]
        # A median over part of the runs would hide that some had no value.
        return median(known) if known and len(known) == len(values) else None

    return RunSummary(
        samples=len(measured),
        ttft_ms_median=middle([record.ttft_ms for record in measured]),
        request_latency_ms_median=middle([record.request_latency_ms for record in measured]),
        decode_tps_median=middle([record.decode_tps for record in measured]),
        same_output_length=len({record.output_tokens for record in measured}) <= 1,
    )
