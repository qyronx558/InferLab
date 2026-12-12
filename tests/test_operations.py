"""Stop switch, heartbeat honesty, audit log, retention, error records and backups."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from threading import Event
from typing import Any

import pytest
import sqlalchemy as sa
import test_worker
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_worker import FakeBackend, Harness, job_state, supervisor

from inferlab_api import error_log, operations
from inferlab_api.database.models import AdminSession, AuditEvent, Job, RunMetric, WorkerControl
from inferlab_api.database.session import session_factory

BASE = "/api/v1"

# Shared fixtures: one migrated database used by a real API and worker store.
worker = test_worker.worker
worker_password_hash = test_worker.worker_password_hash


def post(harness: Harness, path: str) -> Any:
    return harness.client.post(BASE + path, headers=harness.headers)


def status(harness: Harness) -> dict[str, Any]:
    response = harness.client.get(BASE + "/worker")
    assert response.status_code == 200, response.text
    return dict(response.json())


def actions(harness: Harness) -> list[tuple[str, str]]:
    with Session(harness.engine) as session:
        rows = session.execute(sa.select(AuditEvent.actor, AuditEvent.action)).all()
    return [(actor, action) for actor, action in rows]


def test_stop_switch_cancels_active_work_and_resume_restarts_the_queue(worker: Harness) -> None:
    running = worker.queue()
    worker.clock.advance(1)  # Equal creation times would make the queue order random.
    waiting = worker.queue("EXP-waiting")
    backend = FakeBackend(worker, "hang")
    stop = Event()
    online_while_paused: list[str] = []

    def wait(event: Event, seconds: float) -> bool:
        worker.clock.advance(seconds)
        phase = job_state(worker, running)[0]
        if phase == "running":
            assert post(worker, "/worker/pause").json()["pause_reason"] == "operator"
        elif len(online_while_paused) < 40:
            # Longer than the heartbeat threshold: a paused worker is not an offline one.
            online_while_paused.append(status(worker)["availability"])
            assert job_state(worker, waiting)[0] == "queued"
        elif status(worker)["paused"]:
            backend.mode = "complete"
            assert post(worker, "/worker/resume").json()["paused"] is False
        else:
            stop.set()
        return event.is_set()

    supervisor(worker, backend, wait=wait).serve(stop)
    assert job_state(worker, running) == ("cancelled", "cancelled")
    assert set(online_while_paused) == {"online"}
    assert job_state(worker, waiting)[0] == "completed"
    assert ("admin", "pause") in actions(worker) and ("admin", "resume") in actions(worker)


def test_stop_switch_is_authenticated_and_idempotent(worker: Harness) -> None:
    origin = {"Origin": worker.headers["Origin"]}
    assert worker.client.post(BASE + "/worker/pause", headers=origin).status_code == 403
    assert status(worker)["paused"] is False
    assert post(worker, "/worker/pause").status_code == 200
    assert post(worker, "/worker/pause").status_code == 200
    assert actions(worker).count(("admin", "pause")) == 2  # One rejected, one effective.
    worker.client.cookies.clear()
    assert worker.client.get(BASE + "/audit").status_code == 401
    assert post(worker, "/worker/resume").status_code == 401


def test_console_cannot_clear_an_unconfirmed_stop(worker: Harness) -> None:
    assert post(worker, "/worker/pause").status_code == 200
    worker.store.pause()  # The worker then fails to confirm that the engine stopped.
    assert post(worker, "/worker/pause").json()["pause_reason"] == "stop_unconfirmed"
    refused = post(worker, "/worker/resume")
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "stop_unconfirmed"
    assert status(worker)["paused"] is True
    worker.store.resume(stopped=True)
    assert status(worker)["pause_reason"] is None


def test_worker_is_offline_when_its_lease_is_lost_or_clocks_disagree(worker: Harness) -> None:
    job_id = worker.queue()
    worker.claim()
    assert status(worker)["mode"] == "running"
    with Session(worker.engine) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.lease_expires_at = worker.clock.now()
        session.commit()
    lost = status(worker)  # The heartbeat is seconds old, but the authority is gone.
    assert (lost["availability"], lost["mode"], lost["active_job_id"]) == ("offline", None, None)
    worker.clock.advance(121)
    assert worker.store.reconcile(stopped=True) == 1

    for skew, expected in ((1, "online"), (3600, "offline")):
        with Session(worker.engine) as session:
            control = session.get(WorkerControl, 1)
            assert control is not None
            control.last_heartbeat_at = worker.clock.now() + timedelta(seconds=skew)
            session.commit()
        assert status(worker)["availability"] == expected


def test_audit_log_pages_newest_first_and_filters_failures(worker: Harness) -> None:
    worker.queue()
    lease = worker.claim()
    worker.store.abort(lease, "out_of_memory", stopped=True)
    seen: list[str] = []
    cursor = ""
    while True:
        page = worker.client.get(f"{BASE}/audit?limit=2{cursor}").json()
        seen += [item["id"] for item in page["items"]]
        if page["next_cursor"] is None:
            break
        cursor = "&cursor=" + page["next_cursor"]
    with Session(worker.engine) as session:
        assert len(seen) == len(set(seen))
        assert len(seen) == session.scalar(sa.select(sa.func.count()).select_from(AuditEvent))
    failures = worker.client.get(BASE + "/audit?outcome=failure").json()["items"]
    assert [(item["action"], item["reason_code"]) for item in failures] == [
        ("fail", "out_of_memory")
    ]
    assert worker.client.get(BASE + "/audit?cursor=AUD-gone").status_code == 404


def add_audit(harness: Harness, count: int, recorded_at: datetime, prefix: str) -> None:
    with Session(harness.engine) as session:
        session.add_all(
            AuditEvent(
                id=f"{prefix}-{index}",
                recorded_at=recorded_at,
                actor="admin",
                action="login",
                outcome="success",
                subject_type="system",
                subject_id="admin",
            )
            for index in range(count)
        )
        session.commit()


def test_retention_is_bounded_recorded_and_keeps_evidence(
    worker: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(operations, "BATCH", 3)
    job_id = worker.queue()
    now = worker.clock.now()
    add_audit(worker, 7, now - timedelta(days=90, seconds=1), "OLD")
    add_audit(worker, 2, now - timedelta(days=90), "EDGE")
    with Session(worker.engine) as session:
        session.add(
            AdminSession(
                token_sha256="a" * 64, csrf_token="b" * 64, expires_at=now - timedelta(seconds=1)
            )
        )
        session.commit()
    sessions = session_factory(worker.engine)
    expected = operations.Pruned(7, 1)
    assert operations.prune(sessions, now, dry_run=True) == expected
    assert operations.prune(sessions, now) == expected
    assert operations.prune(sessions, now) == operations.Pruned(0, 0)
    with Session(worker.engine) as session:
        kept = set(session.scalars(sa.select(AuditEvent.id)))
        assert not any(identifier.startswith("OLD") for identifier in kept)
        assert {"EDGE-0", "EDGE-1"} <= kept
        assert session.get(Job, job_id) is not None
    assert actions(worker).count(("system", "retention")) == 1
    assert status(worker)  # The live admin session survives.


def test_worker_applies_retention_daily_without_an_operator(worker: Harness) -> None:
    add_audit(worker, 1, worker.clock.now() - timedelta(days=91), "OLD")
    supervisor(worker, FakeBackend(worker)).serve(Event(), once=True)
    assert ("system", "retention") in actions(worker)


@pytest.fixture
def clean_logger() -> Iterator[None]:
    def reset() -> None:
        for handler in list(error_log.logger.handlers):
            error_log.logger.removeHandler(handler)
            handler.close()

    reset()
    yield
    reset()


def test_error_records_are_redacted_bounded_and_match_the_request_id(
    worker: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_logger: None
) -> None:
    path = tmp_path / "logs" / "errors.log"
    monkeypatch.setenv("INFERLAB_ERROR_LOG_FILE", str(path))
    monkeypatch.setattr(error_log, "MAX_BYTES", 2000)
    error_log.configure()
    canary = "postgresql://user:canary-secret@host/db"

    def fail(*args: object) -> None:
        raise RuntimeError(canary)

    monkeypatch.setattr("inferlab_api.resources.worker_status", fail)
    with TestClient(
        worker.client.app, base_url="https://127.0.0.1", raise_server_exceptions=False
    ) as client:
        client.cookies.update(worker.client.cookies)
        response = client.get(BASE + "/worker")
    assert response.status_code == 500
    text = path.read_text("utf-8")
    assert "type=RuntimeError at=test_operations.py:" in text
    assert f"ref={response.headers['x-request-id']}" in text
    assert "canary" not in text

    for _ in range(300):
        error_log.record("flood", ValueError(canary))
    files = list(path.parent.iterdir())
    assert len(files) == error_log.BACKUPS + 1
    assert sum(file.stat().st_size for file in files) <= 2000 * len(files)


def test_readiness_is_separate_from_liveness(worker: Harness) -> None:
    assert worker.client.get("/health/ready").json() == {"status": "ready"}
    with worker.engine.begin() as connection:
        connection.execute(sa.text("DROP TABLE worker_control"))
    assert worker.client.get("/health").status_code == 200
    assert worker.client.get("/health/ready").status_code == 503


def test_operator_command(
    worker: Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(
        "INFERLAB_DATABASE_URL", worker.engine.url.render_as_string(hide_password=False)
    )
    worker.queue()
    assert operations.main(["pause"]) == 0
    assert worker.store.claim("worker-a") is None
    assert operations.main(["status"]) == 0
    output = capsys.readouterr().out
    assert "Stop switch: ON, operator" in output and "Queued jobs: 1" in output
    assert operations.main(["resume"]) == 0
    assert worker.store.claim("worker-a") is not None
    worker.store.pause()
    assert operations.main(["resume"]) == 1
    assert "--resume" in capsys.readouterr().err
    assert operations.main(["prune", "--dry-run"]) == 0


def test_backup_is_consistent_while_the_database_is_open_and_restores(
    worker: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "INFERLAB_DATABASE_URL", worker.engine.url.render_as_string(hide_password=False)
    )
    job_id = worker.queue()
    target = tmp_path / "backups" / "inferlab.db"
    assert operations.main(["backup", str(target)]) == 0
    worker.queue("EXP-after-backup")
    with closing(sqlite3.connect(target)) as copy:
        assert copy.execute("SELECT id FROM jobs").fetchall() == [(job_id,)]
    before = target.read_bytes()
    assert operations.main(["backup", str(target)]) == 1  # Never overwrites an older backup.
    assert target.read_bytes() == before


def test_results_command_shows_measured_medians(
    worker: Harness, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    worker.queue()
    supervisor(worker, FakeBackend(worker, "complete")).serve(Event(), once=True)
    with Session(worker.engine) as session:
        runs = session.scalars(sa.select(RunMetric).order_by(RunMetric.repetition)).all()
        assert runs
        for run in runs:
            run.request_latency_ms, run.request_latency_ms_reason = 9000.0, None
            if run.kind == "measured":
                run.request_latency_ms = 100.0 + run.repetition
        experiment = runs[0].experiment_id
        measured = [run.request_latency_ms or 0 for run in runs if run.kind == "measured"]
        session.commit()
    monkeypatch.setattr(operations, "create_database_engine", lambda: worker.engine)
    assert operations.main(["results", experiment]) == 0
    last = capsys.readouterr().out.splitlines()[-1].split()
    assert last[:4] == ["median", "-", f"{median(measured):.1f}", "-"]  # Missing is not zero.
    assert operations.main(["results", "EXP-unknown"]) == 1
    assert "No completed job" in capsys.readouterr().err
