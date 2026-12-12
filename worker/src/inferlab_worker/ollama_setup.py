"""Write the approval files for models that are already installed in Ollama.

Run it again after updating Ollama, the GPU driver or a model: old pins then stop matching on
purpose. It downloads nothing and starts no model.
"""

import argparse
import asyncio
import re
import sys
from collections.abc import Sequence
from pathlib import Path

import httpx

from inferlab_api.admission import LocalAdmission
from inferlab_api.contracts import Engine, Hardware, Model, Registry, Workload
from inferlab_core.engines.errors import EngineError
from inferlab_core.engines.ollama import OllamaEngine
from inferlab_core.engines.ollama_pinned import installed_digests, show_model

from .contracts import WorkerPolicy
from .ollama_runner import ENGINE_BUILD, METHODOLOGY, PROMPTS, gpu_identity, prompt_sha256

GPU_ID = "gpu-0"
QUANTIZATIONS = {"Q4_K_M": "Q4_K_M", "Q5_K_M": "Q5_K_M", "Q8_0": "Q8_0", "F16": "FP16"}


async def describe_model(engine: OllamaEngine, tag: str, digests: dict[str, str]) -> Model:
    digest = digests.get(tag)
    if digest is None:
        raise ValueError(f"{tag} is not installed. Installed: {', '.join(sorted(digests))}")
    data = await show_model(engine, tag)
    details, info = data.get("details"), data.get("model_info")
    if not isinstance(details, dict) or not isinstance(info, dict):
        raise ValueError(f"{tag} does not report its details")
    quantization = QUANTIZATIONS.get(str(details.get("quantization_level")))
    if quantization is None:
        raise ValueError(
            f"{tag} is {details.get('quantization_level')}; "
            f"InferLab supports {', '.join(QUANTIZATIONS)}"
        )
    context = info.get(f"{info.get('general.architecture')}.context_length")
    if not isinstance(context, int):
        raise ValueError(f"{tag} does not report its context length")
    license_lines = [line.strip() for line in str(data.get("license") or "").splitlines()]
    return Model.model_validate(
        {
            # The digest is part of the ID, so an updated tag is a new model, not a conflict.
            "id": f"{re.sub(r'[^A-Za-z0-9._-]+', '-', tag)[:54].strip('-._')}-{digest[:8]}",
            "name": tag,
            "parameter_size": details.get("parameter_size"),
            "revision": digest[:12],
            "sha256": digest,
            "quantization": quantization,
            "engine_ids": ["ollama"],
            "max_context_tokens": min(context, 8192),
            "license_name": " ".join([line for line in license_lines if line][:2])[:160]
            or "not stated",
        }
    )


async def build(
    tags: Sequence[str], client: httpx.AsyncClient
) -> tuple[WorkerPolicy, LocalAdmission]:
    gpu = gpu_identity()
    if gpu is None:
        raise ValueError("nvidia-smi did not report an NVIDIA GPU")
    engine = OllamaEngine(client=client)
    version = (await engine.health_check()).version
    if version is None:
        raise ValueError("Ollama did not report its version")
    digests = await installed_digests(engine)
    registry = Registry(
        engines=[
            Engine(
                id="ollama",
                name="Ollama",
                version=version,
                build=ENGINE_BUILD,
                availability="available",
                seed_supported=True,
            )
        ],
        models=[await describe_model(engine, tag, digests) for tag in tags],
        workloads=[
            Workload(
                id=f"{prompt_id}-v1",
                prompt_id=prompt_id,
                sha256=prompt_sha256(prompt_id),
                data_policy="synthetic",
                license_name="InferLab synthetic prompt",
            )
            for prompt_id in PROMPTS
        ],
    )
    name, driver, memory = gpu
    return WorkerPolicy(registry=registry, gpu_device_id=GPU_ID), LocalAdmission(
        registry=registry,
        hardware=Hardware(
            gpu_device_id=GPU_ID,
            gpu_layers=None,
            device_name=name,
            device_memory_mib=memory,
            driver_version=driver,
            gpu_settings="Ollama default placement; driver default clocks",
        ),
        methodology_version=METHODOLOGY,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Approve installed Ollama models for InferLab")
    parser.add_argument("--model", action="append", required=True, help="e.g. qwen3.5:9b")
    parser.add_argument("--output", type=Path, default=Path(".local/runner"))
    args = parser.parse_args(argv)

    async def collect() -> tuple[WorkerPolicy, LocalAdmission]:
        async with httpx.AsyncClient(trust_env=False) as client:
            return await build(args.model, client)

    try:
        policy, admission = asyncio.run(collect())
    except EngineError:
        print("Failed: Ollama did not answer on 127.0.0.1:11434. Start it first.", file=sys.stderr)
        return 1
    except ValueError as error:
        print(f"Failed: {error}", file=sys.stderr)
        return 1
    args.output.mkdir(parents=True, exist_ok=True)
    for name, document in (("policy.json", policy), ("admission.json", admission)):
        (args.output / name).write_text(document.model_dump_json(indent=2) + "\n", encoding="utf-8")
    for model in policy.registry.models:
        print(f"Approved {model.name} ({model.quantization}, {model.license_name}) as {model.id}")
    print(f"Wrote policy.json and admission.json to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
