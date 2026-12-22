"""Check the SQL evidence read by a historical pricing dashboard."""

import json
import sqlite3
from contextlib import closing
from dataclasses import replace

from scenarios.pricing_scenario import EXCHANGE, LOCAL_WORKER, OPEN_TIME, SNAPSHOT, send_events
from seedrail_contracts.task_definitions import TaskDependency, TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ExecutionAccepted,
    ExecutionFinished,
    ExecutionStarted,
    ExecutionSuperseded,
)
from seedrail_scheduler.store.sqlite_scheduler import SQLiteScheduler


def test_archive_version_evidence(tmp_path):
    """Keep the release bound to the original price even after a later source change.

    :param tmp_path: Test-owned trading database directory.
    :returns: None.
    :raises AssertionError: A revision drops prior evidence, acceptance time or execution history.
    """
    path = tmp_path / "prices.db"
    primary = TaskSpec(EXCHANGE, argv=("prices", "main"))
    backup = replace(primary, argv=("prices", "backup"))
    child = TaskSpec(SNAPSHOT, TaskDependency(EXCHANGE))
    with SQLiteScheduler(path) as host, closing(sqlite3.connect(path)) as db:
        send_events(host, OPEN_TIME, LOCAL_WORKER, primary, child)
        send_events(host, OPEN_TIME, ExecutionAccepted(1))
        payload = db.execute("SELECT payload FROM task_executions WHERE execution_id=1").fetchone()[
            0
        ]
        assert json.loads(payload)["accepted_at"]
        send_events(host, OPEN_TIME, ExecutionStarted(1), ExecutionFinished(1, 0))
        send_events(host, OPEN_TIME, backup)
        assert db.execute(
            """SELECT task_instance_version,state FROM task_versions
               WHERE task_instance_id=? AND as_of_date=? ORDER BY task_instance_version""",
            (EXCHANGE.task_instance_id, EXCHANGE.as_of_date.isoformat()),
        ).fetchall() == [(0, "Success"), (1, "Ready")]
        payload = db.execute("SELECT payload FROM task_executions WHERE execution_id=2").fetchone()[
            0
        ]
        evidence = json.loads(payload)["inputs"]
        assert evidence[0]["execution_id"] == 1 and evidence[0]["task_instance_version"] == 0
        assert db.execute("SELECT count(*) FROM scheduler_frames").fetchone() == (4,)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_exclude_stop_from_alerts(tmp_path):
    """Keep a superseded execution in history without reporting a failed business run.

    :param tmp_path: Private storage for a revision awaiting worker confirmation.
    :returns: None.
    :raises AssertionError: A stop triggers an outage alarm or the new version starts twice.
    """
    path = tmp_path / "replacement.db"
    with SQLiteScheduler(path) as host:
        send_events(host, OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE))
        send_events(host, OPEN_TIME, TaskSpec(EXCHANGE, argv=("prices", "backup")))
    with SQLiteScheduler(path) as host:
        switch = send_events(host, OPEN_TIME, ExecutionSuperseded(1))
        assert switch.completed[0].outcome == TaskState.ERROR
        assert not any(item.action == "run_failed" for item in switch.notifications)
        assert [e.execution_id for e in host.list_pending_dispatches()] == [2]
