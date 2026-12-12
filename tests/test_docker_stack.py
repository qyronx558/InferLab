"""Static safety checks for the container stack. No Docker daemon is needed."""

import re
from pathlib import Path
from typing import Any, cast

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = cast(dict[str, Any], yaml.safe_load((ROOT / "compose.yaml").read_text("utf-8")))
SERVICES = cast(dict[str, dict[str, Any]], COMPOSE["services"])
DOCKERFILES = [ROOT / "docker/python.Dockerfile", ROOT / "docker/web.Dockerfile"]


def test_ports_are_published_on_loopback_only() -> None:
    ports = [port for service in SERVICES.values() for port in service.get("ports", [])]
    assert len(ports) == 3
    assert all(port.startswith("127.0.0.1:") for port in ports)


def test_no_service_gets_host_privileges_or_a_gpu() -> None:
    for name, service in SERVICES.items():
        assert not {"privileged", "devices", "gpus", "deploy", "pid", "ipc"} & service.keys()
        assert service.get("network_mode") in {None, "none"}
        assert "no-new-privileges:true" in service["security_opt"]
        if name != "db":  # The official PostgreSQL entrypoint starts as root.
            assert service["cap_drop"] == ["ALL"] and service["read_only"] is True


def test_secrets_are_files_and_never_plain_environment_values() -> None:
    for service in SERVICES.values():
        environment = service.get("environment", {})
        assert not {"INFERLAB_ADMIN_PASSWORD_HASH", "POSTGRES_PASSWORD"} & environment.keys()
        assert "INFERLAB_DATABASE_URL" not in environment
    assert all(set(secret) == {"file"} for secret in COMPOSE["secrets"].values())


def test_public_web_does_not_depend_on_the_api_or_database() -> None:
    assert "depends_on" not in SERVICES["web"]
    assert set(SERVICES["web"]["secrets"]) == {"tls-cert", "tls-key"}


def test_worker_is_opt_in() -> None:
    assert SERVICES["worker"]["profiles"] == ["worker"]


def test_base_images_are_pinned_by_digest() -> None:
    images = [SERVICES["db"]["image"]]
    for path in DOCKERFILES:
        text = path.read_text("utf-8")
        stages = set(re.findall(r"^FROM \S+ AS (\S+)", text, re.MULTILINE))
        sources = re.findall(r"^FROM (\S+)", text, re.MULTILINE)
        sources += re.findall(r"^COPY --from=(\S+)", text, re.MULTILINE)
        images += [source for source in sources if source not in stages]
    assert len(images) == 5
    assert all(re.search(r"@sha256:[a-f0-9]{64}$", image) for image in images)


def test_build_context_is_an_allowlist_that_excludes_private_files() -> None:
    lines = (ROOT / ".dockerignore").read_text("utf-8").splitlines()
    rules = [line for line in lines if line and not line.startswith("#")]
    assert rules[0] == "**"
    last_allow = max(index for index, rule in enumerate(rules) if rule.startswith("!"))
    # Later rules win, so every private pattern must follow the final allow rule.
    private = {"**/.env", "**/.env.*", "**/*.pem", "**/*.key", "**/*.gguf", "**/*.safetensors"}
    assert private <= set(rules[last_allow + 1 :])
    assert not any(".local" in rule or "models" in rule for rule in rules)
