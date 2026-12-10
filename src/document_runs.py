from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from time import perf_counter_ns
from typing import Any

from fastapi import HTTPException

from src.document_pipeline import Outputs, Pipeline, RunRequest, execute_step

LOGGER = logging.getLogger(__name__)
ConnectionFactory = Callable[[], sqlite3.Connection]


def init_tables(conn: sqlite3.Connection) -> None:
    conn.execute("""
        create table if not exists document_runs (
            id integer primary key,
            pipeline text not null,
            fail_once_at text,
            created_at text not null
        )
    """)
    conn.execute("""
        create table if not exists document_attempts (
            id integer primary key,
            run_id integer not null references document_runs(id),
            step text not null,
            tool text not null,
            attempt integer not null,
            status text not null,
            started_at text not null,
            duration_ms real not null,
            result text,
            error text,
            unique (run_id, step, attempt)
        )
    """)
    conn.execute("""
        create index if not exists document_attempts_by_run
        on document_attempts (run_id, id)
    """)


def _get_run(conn: sqlite3.Connection, run_id: int) -> sqlite3.Row:
    run = conn.execute("select * from document_runs where id = ?", (run_id,)).fetchone()
    if run is None:
        raise HTTPException(status_code=404, detail="Document run not found.")
    return run


def _attempts(conn: sqlite3.Connection, run_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "select step, tool, attempt, status, started_at, duration_ms, result, error "
        "from document_attempts where run_id = ? order by id",
        (run_id,),
    ).fetchall()
    return [
        dict(row)
        | {"result": json.loads(row["result"]) if row["result"] is not None else None}
        for row in rows
    ]


def _successful_outputs(attempts: list[dict[str, Any]]) -> dict[str, Outputs]:
    return {
        attempt["step"]: attempt["result"]
        for attempt in attempts
        if attempt["status"] == "succeeded"
    }


def get_run(connect: ConnectionFactory, run_id: int) -> dict[str, Any]:
    with closing(connect()) as conn, conn:
        conn.execute("begin")
        run = _get_run(conn, run_id)
        attempts = _attempts(conn, run_id)
    pipeline = Pipeline.model_validate_json(run["pipeline"])
    outputs = _successful_outputs(attempts)
    status = "running"
    if len(outputs) == len(pipeline.steps):
        status = "succeeded"
    elif attempts and attempts[-1]["status"] == "failed":
        status = "failed"
    return {
        "id": run_id,
        "name": pipeline.name,
        "created_at": run["created_at"],
        "status": status,
        "steps": [step.id for step in pipeline.ordered_steps()],
        "attempts": attempts,
        "artifacts": {
            step.id: outputs[step.id]["markdown"]
            for step in pipeline.steps
            if step.tool == "render_markdown" and step.id in outputs
        },
    }


def start_run(connect: ConnectionFactory, request: RunRequest) -> dict[str, Any]:
    with closing(connect()) as conn, conn:
        cursor = conn.execute(
            "insert into document_runs (pipeline, fail_once_at, created_at) values (?, ?, ?)",
            (
                request.pipeline.model_dump_json(),
                request.fail_once_at,
                datetime.now(UTC).isoformat(),
            ),
        )
        run_id = int(cursor.lastrowid)
    return advance_run(connect, run_id, retry_failed=False)


def advance_run(
    connect: ConnectionFactory, run_id: int, *, retry_failed: bool = True
) -> dict[str, Any]:
    while _advance_step(connect, run_id, retry_failed):
        retry_failed = False
    return get_run(connect, run_id)


def _advance_step(connect: ConnectionFactory, run_id: int, retry_failed: bool) -> bool:
    # A single short writer transaction claims and records one bounded local operation.
    # A process interruption rolls that attempt back while preserving earlier commits.
    with closing(connect()) as conn, conn:
        conn.execute("begin immediate")
        run = _get_run(conn, run_id)
        attempts = _attempts(conn, run_id)
        if attempts and attempts[-1]["status"] == "failed" and not retry_failed:
            return False
        outputs = _successful_outputs(attempts)
        pipeline = Pipeline.model_validate_json(run["pipeline"])
        step = next(
            (item for item in pipeline.ordered_steps() if item.id not in outputs), None
        )
        if step is None:
            return False
        number = 1 + sum(attempt["step"] == step.id for attempt in attempts)
        started_at = datetime.now(UTC).isoformat()
        start = perf_counter_ns()
        result, error = None, None
        if step.id == run["fail_once_at"] and number == 1:
            error = "Simulated failure recorded for this step."
        else:
            try:
                result = execute_step(step, outputs)
            except (OSError, UnicodeError):
                LOGGER.exception("Document run %s failed at step %s", run_id, step.id)
                error = "The sample document could not be read."
        duration_ms = (perf_counter_ns() - start) / 1_000_000
        conn.execute(
            "insert into document_attempts "
            "(run_id, step, tool, attempt, status, started_at, duration_ms, result, error) "
            "values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                step.id,
                step.tool,
                number,
                "succeeded" if error is None else "failed",
                started_at,
                duration_ms,
                json.dumps(result) if result is not None else None,
                error,
            ),
        )
        return error is None
