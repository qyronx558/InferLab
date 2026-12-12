"""Exercise the Compose stack end to end in a disposable, isolated project.

Uses its own project name, ports, volumes and throwaway secrets, so a running or
stopped `inferlab` stack and its database are never touched. Needs only Docker.
"""

import http.client
import json
import os
import secrets
import ssl
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "inferlab-verify"
WEB, API, DB = 45173, 48000, 45432
ORIGIN = f"https://127.0.0.1:{WEB}"


class Stack:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        # Empty worker settings override any the operator keeps in .env.
        self.environment = os.environ | {
            "COMPOSE_PROJECT_NAME": PROJECT,
            "INFERLAB_WEB_PORT": str(WEB),
            "INFERLAB_API_PORT": str(API),
            "INFERLAB_DB_PORT": str(DB),
            "INFERLAB_STACK_DIR": directory.as_posix(),
            "INFERLAB_WORKER_POLICY_FILE": "",
            "INFERLAB_RUNNER_FACTORY": "",
        }

    def compose(self, *arguments: str, stdin: str | None = None, fails: bool = False) -> str:
        result = subprocess.run(
            ["docker", "compose", "--project-name", PROJECT, *arguments],
            cwd=ROOT,
            env=self.environment,
            input=stdin,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
        if fails and result.returncode == 0:
            raise SystemExit(f"docker compose {' '.join(arguments)} unexpectedly succeeded")
        if result.returncode != 0 and not fails:
            if arguments[0] == "up":
                print(self.compose("logs", "--no-color", "--tail", "20"))
            raise SystemExit(
                f"docker compose {' '.join(arguments)} failed:\n{result.stdout}{result.stderr}"
            )
        return result.stdout

    def containers(self) -> dict[str, dict[str, Any]]:
        lines = self.compose("ps", "--all", "--format", "json").splitlines()
        return {item["Service"]: item for item in map(json.loads, lines)}

    def request(
        self,
        port: int,
        path: str,
        *,
        method: str = "GET",
        body: object = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, http.client.HTTPMessage, str]:
        # Verifies the generated certificate and its SAN rather than skipping TLS checks.
        context = ssl.create_default_context(cafile=str(self.directory / "tls" / "cert.pem"))
        connection = http.client.HTTPSConnection("127.0.0.1", port, timeout=15, context=context)
        try:
            payload = None if body is None else json.dumps(body)
            extra = {} if body is None else {"Content-Type": "application/json"}
            connection.request(method, path, body=payload, headers=extra | (headers or {}))
            response = connection.getresponse()
            return response.status, response.headers, response.read().decode()
        finally:
            connection.close()


def check(name: str, passed: bool, detail: object = "") -> None:
    print(f"{'PASS' if passed else 'FAIL'}  {name}" + ("" if passed else f": {detail}"), flush=True)
    if not passed:
        raise SystemExit(1)


def verify(stack: Stack) -> None:
    password = secrets.token_urlsafe(24)
    stack.compose("--profile", "worker", "build")
    # The easy mistake: starting before setup must be recoverable by running setup.
    stack.compose("up", "--detach", "--wait", "--wait-timeout", "60", fails=True)
    stack.compose("down")
    for _ in range(2):  # The second run must keep every existing secret.
        output = stack.compose(
            "run", "--rm", "-T", "setup", "python", "docker/provision.py",
            "--admin-password-stdin", stdin=password + "\n",
        )  # fmt: skip
    check("setup is idempotent", output.count("kept") == 3 and "created" not in output, output)

    stack.compose("up", "--detach", "--wait", "--wait-timeout", "180")
    state = stack.containers()
    check(
        "db, api and web are healthy; migration exited 0",
        all(state[name]["Health"] == "healthy" for name in ("db", "api", "web"))
        and state["migrate"]["ExitCode"] == 0,
        state,
    )
    published = {
        port["URL"]
        for item in state.values()
        for port in item["Publishers"] or []
        if port["PublishedPort"]
    }
    check("ports are published on loopback only", published == {"127.0.0.1"}, published)
    stack.compose("run", "--rm", "-T", "migrate", "alembic", "check")
    check("live PostgreSQL schema matches the models", True)

    status, headers, page = stack.request(WEB, "/")
    check("web serves the dashboard", status == 200 and 'id="root"' in page, status)
    check("security headers are set", headers["X-Content-Type-Options"] == "nosniff", headers)
    check("client-side routes load", stack.request(WEB, "/admin/login")[0] == 200)
    check("missing snapshot assets are 404", stack.request(WEB, "/data/v1/none.json")[0] == 404)

    origin = {"Origin": ORIGIN}
    check("API is live over HTTPS", stack.request(API, "/health")[0] == 200)
    check("anonymous private read is 401", stack.request(API, "/api/v1/experiments")[0] == 401)
    login = "/api/v1/auth/login"
    status, _, _ = stack.request(
        API, login, method="POST", body={"password": password},
        headers={"Origin": "https://evil.example"},
    )  # fmt: skip
    check("login from a foreign origin is 403", status == 403, status)
    status, headers, text = stack.request(
        API, login, method="POST", body={"password": password}, headers=origin
    )
    check("admin login succeeds", status == 200, text)
    check("console origin passes CORS", headers["Access-Control-Allow-Origin"] == ORIGIN, headers)
    session = {"Cookie": headers["Set-Cookie"].split(";")[0]}
    status, _, text = stack.request(API, "/api/v1/experiments", headers=session)
    check("authenticated read uses PostgreSQL", status == 200, text)

    output = stack.compose("--profile", "worker", "run", "--rm", "-T", "worker")
    check("unconfigured worker claims nothing", "not configured" in output, output)

    stack.compose("stop", "db")
    check(
        "dashboard survives a database outage",
        stack.request(WEB, "/")[0] == 200 and stack.request(API, "/health")[0] == 200,
    )
    status, _, text = stack.request(API, "/api/v1/public/reports")
    check("API reports the outage as 503", status == 503, (status, text))
    stack.compose("up", "--detach", "--wait", "--wait-timeout", "180")
    status, _, text = stack.request(API, "/api/v1/experiments", headers=session)
    check("API recovers when the database returns", status == 200, text)

    started = time.monotonic()
    stack.compose("stop")
    elapsed = time.monotonic() - started
    codes = {name: item["ExitCode"] for name, item in stack.containers().items()}
    # 143 is a handled SIGTERM; 137 would mean Docker had to kill the process.
    check("every service stops without SIGKILL", set(codes.values()) <= {0, 143}, codes)
    print(f"      exit codes {codes} in {elapsed:.1f}s")
    check(
        "PostgreSQL shut down cleanly",
        "database system is shut down" in stack.compose("logs", "--no-log-prefix", "db"),
    )

    stack.compose("down")  # Removes containers but keeps the named volume.
    stack.compose("up", "--detach", "--wait", "--wait-timeout", "180")
    status, _, text = stack.request(API, "/api/v1/experiments", headers=session)
    check("data survives down/up", status == 200, text)

    password = secrets.token_urlsafe(24)
    stack.compose(
        "run", "--rm", "-T", "setup", "python", "docker/provision.py",
        "--rotate-admin", "--admin-password-stdin", stdin=password + "\n",
    )  # fmt: skip
    stack.compose("restart", "api")
    stack.compose("up", "--detach", "--wait", "--wait-timeout", "180")
    status, _, text = stack.request(API, "/api/v1/experiments", headers=session)
    check("password rotation revokes old sessions", status == 401, text)
    status, _, text = stack.request(
        API, login, method="POST", body={"password": password}, headers=origin
    )
    check("rotated password works", status == 200, text)

    stack.compose("stop", "api")
    check("dashboard works with the API stopped", stack.request(WEB, "/")[0] == 200)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="inferlab-verify-") as name:
        stack = Stack(Path(name).resolve())
        try:
            verify(stack)
        finally:
            # --volumes is safe here: it only reaches this disposable project.
            stack.compose(
                "--profile", "worker", "--profile", "setup",
                "down", "--volumes", "--rmi", "local", "--remove-orphans",
            )  # fmt: skip
    print("Docker stack verified; the disposable project was removed.")


if __name__ == "__main__":
    main()
