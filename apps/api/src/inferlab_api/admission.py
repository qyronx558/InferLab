"""Admission from an operator-owned file. Reading it starts no engine and no job."""

import os
from pathlib import Path

from .contracts import Contract, ExperimentConfig, Hardware, Identifier, Provenance, Registry

MAX_BYTES = 262_144


class LocalAdmission(Contract):
    registry: Registry
    hardware: Hardware
    methodology_version: Identifier


class FileRunner:
    """RunnerPort over one approved snapshot. Restart the API after changing the file."""

    def __init__(self, admission: LocalAdmission) -> None:
        self.admission = admission

    def registry(self) -> Registry:
        return self.admission.registry

    def resolve(self, config: ExperimentConfig) -> Provenance:
        registry = self.admission.registry
        engine = next((item for item in registry.engines if item.id == config.engine_id), None)
        model = next((item for item in registry.models if item.id == config.model_id), None)
        workload = next(
            (item for item in registry.workloads if item.id == config.workload_id), None
        )
        if engine is None or model is None or workload is None:
            raise ValueError("Not an approved combination")
        return Provenance(
            engine=engine,
            model=model,
            workload=workload,
            hardware=self.admission.hardware.model_copy(update={"gpu_layers": config.gpu_layers}),
            methodology_version=self.admission.methodology_version,
        )


def runner_from_environment() -> FileRunner | None:
    value = os.getenv("INFERLAB_ADMISSION_FILE")
    if not value:
        return None
    path = Path(value)
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("Oversized admission file")
    return FileRunner(LocalAdmission.model_validate_json(path.read_bytes()))
