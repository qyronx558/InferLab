"""Operator controls shared by the API, the worker and the `inferlab-ops` command."""

import argparse
import secrets
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from .database.coordination import database_now, lock_admission
from .database.models import AdminSession, AuditEvent, Job, RunMetric, WorkerControl
from .database.session import create_database_engine, database_url, session_factory
from .http_contracts import WorkerStatus

ONLINE_SECONDS = 90
AUDIT_DAYS = 90
BATCH = 500
OPERATOR = "operator"
STOP_UNCONFIRMED = "stop_unconfirmed"
PauseReason = Literal["operator", "stop_unconfirmed"]


class ResumeRefused(Exception):
    """GPU work may still be running; only the worker can verify that it stopped."""


def system_audit(
    session: Session, action: str, now: datetime, actor: str, subject: str = "worker"
) -> None:
    session.add(
        AuditEvent(
            id="AUD-" + secrets.token_hex(16),
            recorded_at=now,
            actor=actor,
            action=action,
            outcome="success",
            subject_type="system",
            subject_id=subject,
        )
    )


def _control(session: Session) -> WorkerControl:
    lock_admission(session)
    control = session.get(WorkerControl, 1, populate_existing=True)
    if control is None:
        raise RuntimeError("Apply worker migrations first")
    return control


def pause(session: Session) -> bool:
    """Stop new claims; a live worker stops its active job within seconds.

    Returns whether anything changed. The caller audits and commits.
    """
    control = _control(session)
    if control.paused:
        return False  # Never downgrade an unconfirmed engine stop to an operator pause.
    control.paused, control.pause_reason = True, OPERATOR
    return True


def resume(session: Session) -> bool:
    control = _control(session)
    if not control.paused:
        return False
    if control.pause_reason != OPERATOR:
        raise ResumeRefused
    control.paused, control.pause_reason = False, None
    return True


def worker_status(session: Session, now: datetime) -> WorkerStatus:
    """Report the last durable heartbeat without claiming a live execution."""
    control = session.get(WorkerControl, 1)
    active = session.scalars(sa.select(Job).where(Job.active_slot == 1).limit(1)).first()
    last_seen = control.last_heartbeat_at if control is not None else None
    paused = control is not None and control.paused
    reason: PauseReason | None = None
    if paused:
        reason = "operator" if control and control.pause_reason == OPERATOR else "stop_unconfirmed"
    worker_id = (control.worker_id if control is not None else None) or "unknown"
    if last_seen is None:
        return WorkerStatus(
            availability="unknown",
            worker_id=worker_id,
            observed_at=now,
            last_seen_at=None,
            mode=None,
            active_job_id=None,
            paused=paused,
            pause_reason=reason,
        )
    # A worker whose lease expired has lost its authority to run, even if it was seen
    # recently. A heartbeat far in the future means a clock is wrong: trust neither.
    lost_lease = active is not None and (
        active.lease_expires_at is None or active.lease_expires_at <= now
    )
    online = abs((now - last_seen).total_seconds()) <= ONLINE_SECONDS and not lost_lease
    running = online and active is not None
    return WorkerStatus(
        availability="online" if online else "offline",
        worker_id=worker_id,
        observed_at=now,
        last_seen_at=min(last_seen, now),
        mode=("running" if running else "idle") if online else None,
        active_job_id=active.id if running and active is not None else None,
        paused=paused,
        pause_reason=reason,
    )


@dataclass(frozen=True)
class Pruned:
    audit_events: int
    sessions: int


def prune(
    sessions: sessionmaker[Session], now: datetime | None = None, *, dry_run: bool = False
) -> Pruned:
    """Delete audit events older than 90 days and expired sessions, in bounded batches.

    Experiments, jobs, attempts, runs, reports and idempotency records are evidence and
    are never touched here.
    """
    with sessions() as session:
        moment = now or database_now(session)
        old_audit = AuditEvent.recorded_at < moment - timedelta(days=AUDIT_DAYS)
        expired = AdminSession.expires_at <= moment
        counts = Pruned(
            session.scalar(sa.select(sa.func.count()).select_from(AuditEvent).where(old_audit))
            or 0,
            session.scalar(sa.select(sa.func.count()).select_from(AdminSession).where(expired))
            or 0,
        )
    if dry_run or counts == Pruned(0, 0):
        return counts
    removed = 0
    while True:
        with sessions() as session:
            lock_admission(session)
            identifiers = session.scalars(
                sa.select(AuditEvent.id)
                .where(old_audit)
                .order_by(AuditEvent.recorded_at)
                .limit(BATCH)
            ).all()
            session.execute(sa.delete(AuditEvent).where(AuditEvent.id.in_(identifiers)))
            removed += len(identifiers)
            if len(identifiers) == BATCH:
                session.commit()
                continue
            session.execute(sa.delete(AdminSession).where(expired))
            system_audit(session, "retention", moment, "system", "audit_events")
            session.commit()
            return Pruned(removed, counts.sessions)


def backup_sqlite(destination: Path) -> None:
    """Take a consistent online copy, including while the API or worker is running."""
    url = database_url()
    if url.get_backend_name() != "sqlite" or not url.database:
        raise ValueError("This command backs up SQLite. Use pg_dump for PostgreSQL.")
    source = Path(url.database)
    if not source.is_file():
        raise ValueError("The configured SQLite database does not exist.")
    if destination.exists():
        raise ValueError("The destination already exists; backups are never overwritten.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source)) as live, closing(sqlite3.connect(destination)) as copy:
        live.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("The backup failed its integrity check; do not rely on it.")


def _print_status(sessions: sessionmaker[Session]) -> None:
    with sessions() as session:
        now = database_now(session)
        status = worker_status(session, now)
        queued = session.scalar(
            sa.select(sa.func.count()).select_from(Job).where(Job.phase == "queued")
        )
        failures = session.execute(
            sa.select(AuditEvent.action, AuditEvent.reason_code, sa.func.count())
            .where(
                AuditEvent.outcome == "failure", AuditEvent.recorded_at >= now - timedelta(days=1)
            )
            .group_by(AuditEvent.action, AuditEvent.reason_code)
            .order_by(AuditEvent.action, AuditEvent.reason_code)
        ).all()
    print(f"Worker:      {status.availability}" + (f" ({status.mode})" if status.mode else ""))
    print(f"Last seen:   {status.last_seen_at or 'never'}")
    print(f"Stop switch: {'ON, ' + str(status.pause_reason) if status.paused else 'off'}")
    print(f"Active job:  {status.active_job_id or 'none'}")
    print(f"Queued jobs: {queued or 0}")
    print("Failures in the last 24 hours:" + ("" if failures else " none"))
    for action, reason, count in failures:
        print(f"  {count} x {action}: {reason}")


def _print_results(sessions: sessionmaker[Session], experiment_id: str) -> None:
    """Every run of the newest completed job, and the median of the measured ones."""
    with sessions() as session:
        job = session.scalars(
            sa.select(Job)
            .where(Job.experiment_id == experiment_id, Job.phase == "completed")
            .order_by(Job.created_at.desc(), Job.id.desc())
            .limit(1)
        ).first()
        if job is None:
            raise ValueError("No completed job with that experiment ID.")
        runs = session.scalars(
            sa.select(RunMetric)
            .where(RunMetric.job_id == job.id, RunMetric.attempt == job.attempt)
            .order_by(RunMetric.kind.desc(), RunMetric.repetition)  # Warmups first.
        ).all()

    def cell(value: float | None) -> str:
        return f"{value:>12.1f}" if value is not None else f"{'-':>12}"

    print(f"{experiment_id}, {runs[0].condition}, attempt {job.attempt}")
    print(f"{'run':<12}{'TTFT ms':>12}{'latency ms':>12}{'tokens/s':>12}{'tokens out':>12}")
    for run in runs:
        values = (run.ttft_ms, run.request_latency_ms, run.decode_tokens_per_second)
        print(f"{run.kind} {run.repetition:<3}".ljust(12), end="")
        print("".join(map(cell, values)) + f"{run.output_tokens or 0:>12}")
    measured = [run for run in runs if run.kind == "measured"]
    columns = zip(
        *((run.ttft_ms, run.request_latency_ms, run.decode_tokens_per_second) for run in measured),
        strict=True,
    )
    medians = [
        # A median over only some runs would hide that the others have no value.
        median([value for value in column if value is not None]) if None not in column else None
        for column in columns
    ]
    print(f"{'median':<12}" + "".join(map(cell, medians)) + f"   ({len(measured)} measured runs)")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="InferLab local operator commands")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="show worker, queue and recent failures")
    results = commands.add_parser("results", help="show the measurements of a finished job")
    results.add_argument("experiment_id", help="shown under the title in the admin console")
    commands.add_parser("pause", help="stop switch: no new jobs, stop the active one")
    commands.add_parser("resume", help="turn the stop switch off")
    retention = commands.add_parser("prune", help="apply the 90-day audit retention now")
    retention.add_argument("--dry-run", action="store_true", help="count without deleting")
    export = commands.add_parser("backup", help="write a verified SQLite backup")
    export.add_argument("destination", type=Path)
    args = parser.parse_args(argv)
    engine = None
    try:
        if args.command == "backup":
            backup_sqlite(args.destination)
            print(f"Backup verified: {args.destination}")
            return 0
        engine = create_database_engine()
        sessions = session_factory(engine)
        if args.command == "status":
            _print_status(sessions)
        elif args.command == "results":
            _print_results(sessions, args.experiment_id)
        elif args.command == "prune":
            result = prune(sessions, dry_run=args.dry_run)
            verb = "Would delete" if args.dry_run else "Deleted"
            print(f"{verb} {result.audit_events} audit events, {result.sessions} expired sessions.")
        else:
            with sessions() as session:
                changed = (pause if args.command == "pause" else resume)(session)
                if changed:
                    system_audit(session, args.command, database_now(session), "system")
                session.commit()
            state = "ON" if args.command == "pause" else "off"
            print(f"Stop switch is {state}" + ("." if changed else " (it already was)."))
        return 0
    except ResumeRefused:
        print(
            "Refused: the engine stop was never confirmed. Stop the engine, then start the "
            "worker with --resume.",
            file=sys.stderr,
        )
    except ValueError as error:
        print(f"Failed: {error}", file=sys.stderr)
    except (SQLAlchemyError, RuntimeError, OSError, sqlite3.Error):
        print("Failed: the database is unavailable or not migrated.", file=sys.stderr)
    finally:
        if engine is not None:
            engine.dispose()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
