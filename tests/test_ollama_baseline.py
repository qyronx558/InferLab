"""The example baseline: pinned inputs, honest arithmetic and the committed evidence."""

import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "ollama_baseline", ROOT / "examples/ollama_baseline.py"
)
assert spec is not None and spec.loader is not None
baseline: Any = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)


def fake_ollama(digest: str, requests: list[dict[str, Any]], done: bool = True) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": baseline.MODEL, "digest": digest}]}
            )
        if path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        if path == "/api/version":
            return httpx.Response(200, json={"version": "test"})
        requests.append(json.loads(request.content))
        # The first request is a slow outlier, as a real model load is.
        duration = 64_000_000_000 if len(requests) == 1 else 2_000_000_000
        counters = {"total_duration": duration, "eval_count": 256, "eval_duration": duration}
        return httpx.Response(200, json={"done": done, "response": "1, 2", **counters})

    return httpx.Client(base_url=baseline.BASE_URL, transport=httpx.MockTransport(handle))


def test_warmups_are_kept_but_excluded_from_the_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(baseline, "gpu", lambda: None)
    requests: list[dict[str, Any]] = []
    with fake_ollama(baseline.DIGEST, requests) as client:
        result = baseline.run_baseline(client, "test")
    assert [run["kind"] for run in result["runs"]] == ["warmup"] * 2 + ["measured"] * 10
    assert result["summary"]["decode_tokens_per_second"] == {
        "median": 128.0,
        "min": 128.0,
        "max": 128.0,
    }
    assert all(request == requests[0] for request in requests)


def test_refuses_another_model_build_or_an_incomplete_run() -> None:
    requests: list[dict[str, Any]] = []
    with fake_ollama("0" * 64, requests) as client, pytest.raises(baseline.BaselineError):
        baseline.run_baseline(client, "")
    assert requests == []
    with fake_ollama(baseline.DIGEST, requests, done=False) as client:
        with pytest.raises(baseline.BaselineError):
            baseline.run_baseline(client, "")


def test_prompt_is_the_registered_public_prompt() -> None:
    plan = yaml.safe_load((ROOT / "experiments/plans/rtx4060/prompts.yaml").read_text("utf-8"))
    prompt = next(item for item in plan["prompts"] if item["id"] == "performance-list")
    assert baseline.PROMPT == prompt["text"]
    assert hashlib.sha256(baseline.PROMPT.encode()).hexdigest() == prompt["sha256"]


def test_committed_summaries_match_their_raw_runs() -> None:
    files = sorted((ROOT / "experiments/baselines").glob("*.json"))
    assert files
    for path in files:
        result = json.loads(path.read_text("utf-8"))
        assert result["model"] == {"name": baseline.MODEL, "digest": baseline.DIGEST}
        assert result["options"] == baseline.OPTIONS
        assert result["summary"] == baseline.summarize(result["runs"]), path.name
