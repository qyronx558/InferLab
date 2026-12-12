"""Ollama with every benchmark setting pinned, and proof of what is loaded.

Ollama answers an unload request at once while a generation can keep running for many
seconds. Only its list of loaded models (`/api/ps`) is treated as evidence.
"""

import asyncio
from dataclasses import dataclass

import httpx

from inferlab_core.benchmarking.runner import ConditionError, SettingsError

from ._http import count_field, json_object, string_field
from .errors import EngineResponseError
from .ollama import OllamaEngine
from .protocol import GenerationRequest

POLL_SECONDS = 0.1


@dataclass(frozen=True)
class OllamaSettings:
    model: str
    digest: str
    context_tokens: int
    temperature: float
    top_p: float
    seed: int | None
    gpu_layers: int | None
    keep_alive_seconds: int

    def options(self) -> dict[str, object]:
        options: dict[str, object] = {
            "num_ctx": self.context_tokens,
            "temperature": self.temperature,
            "top_p": self.top_p,
            # A model can ship its own values for these. Neutral ones keep runs comparable.
            "top_k": 0,
            "min_p": 0.0,
            "repeat_penalty": 1.0,
            "presence_penalty": 0.0,
            "frequency_penalty": 0.0,
        }
        if self.seed is not None:
            options["seed"] = self.seed
        if self.gpu_layers is not None:
            options["num_gpu"] = self.gpu_layers
        return options


@dataclass(frozen=True)
class LoadedModel:
    name: str
    digest: str
    size_bytes: int | None
    gpu_bytes: int | None
    context_tokens: int | None


def _models(data: dict[str, object]) -> list[dict[str, object]]:
    models = data.get("models")
    if not isinstance(models, list):
        raise EngineResponseError("Invalid model list")
    return [json_object(item) for item in models]


async def loaded_models(engine: OllamaEngine) -> list[LoadedModel]:
    return [
        LoadedModel(
            name=string_field(item, "name"),
            digest=string_field(item, "digest"),
            size_bytes=count_field(item, "size"),
            gpu_bytes=count_field(item, "size_vram"),
            context_tokens=count_field(item, "context_length"),
        )
        for item in _models(await engine._request("GET", "/api/ps"))
    ]


async def installed_digests(engine: OllamaEngine) -> dict[str, str]:
    data = await engine._request("GET", "/api/tags")
    return {string_field(item, "name"): string_field(item, "digest") for item in _models(data)}


async def show_model(engine: OllamaEngine, model: str) -> dict[str, object]:
    return await engine._request("POST", "/api/show", {"model": model}, model_request=True)


async def unload(engine: OllamaEngine, model: str, *, timeout_seconds: float) -> bool:
    """Ask Ollama to drop a model, then wait until it is really gone."""
    # An empty prompt with keep_alive 0 does not load a model that is not loaded.
    await engine._request("POST", "/api/generate", {"model": model, "keep_alive": 0})
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    while any(item.name == model for item in await loaded_models(engine)):
        if asyncio.get_running_loop().time() >= deadline:
            return False
        await asyncio.sleep(POLL_SECONDS)
    return True


class PinnedOllamaEngine(OllamaEngine):
    """Implements both EngineProtocol and ModelLifecycle for one fixed configuration."""

    def __init__(
        self,
        settings: OllamaSettings,
        base_url: str = "http://127.0.0.1:11434",
        *,
        timeout: httpx.Timeout | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(base_url, timeout=timeout, client=client)
        self.settings = settings
        self.loaded: LoadedModel | None = None

    def _payload(self, request: GenerationRequest, *, stream: bool) -> dict[str, object]:
        if request.model != self.settings.model:
            raise ValueError("Request does not match the pinned model")
        return {
            "model": request.model,
            "prompt": request.prompt,
            "raw": True,  # The exact registered prompt: no template or system text is added.
            "stream": stream,
            "keep_alive": self.settings.keep_alive_seconds,
            "options": {**self.settings.options(), "num_predict": request.max_tokens},
        }

    async def unload_and_verify(self) -> None:
        await self._require_exclusive()
        if not await unload(self, self.settings.model, timeout_seconds=30):
            raise ConditionError("The model is still loaded, so this would not be a cold start")

    async def preload_and_verify(self) -> None:
        # Start from a known state: a model loaded earlier may have other settings.
        await self.unload_and_verify()
        await self._request(
            "POST",
            "/api/generate",
            {
                "model": self.settings.model,
                "keep_alive": self.settings.keep_alive_seconds,
                "options": self.settings.options(),
            },
            model_request=True,
        )
        await self.verify_resident()

    async def verify_resident(self) -> None:
        current = await self._require_exclusive()
        if current is None:
            raise ConditionError("The model is no longer loaded")
        if (
            current.digest != self.settings.digest
            or current.context_tokens != self.settings.context_tokens
        ):
            # Some models have a minimum context and silently get more than requested.
            raise SettingsError("The loaded model has a different build or context size")
        self.loaded = current

    async def _require_exclusive(self) -> LoadedModel | None:
        models = await loaded_models(self)
        if any(item.name != self.settings.model for item in models):
            raise ConditionError("Another model is loaded and would share the GPU")
        return models[0] if models else None
