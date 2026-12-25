"""Exercise a trading desk restart with in-flight commands and unconsumed inputs."""

import sqlite3
from contextlib import closing

import pytest
from scenarios.pricing_scenario import (
    EXCHANGE,
    LOCAL_WORKER,
    MINUTE,
    OPEN_TIME,
    SNAPSHOT,
    build_feed_timeline,
    send_events,
)
from seedrail_contracts.task_definitions import TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import (
    ExecutionAccepted,
    ExecutionFinished,
    ExecutionStarted,
)
from seedrail_scheduler.store.sqlite_scheduler import SQLiteScheduler


def test_restart_trading_session(tmp_path):
    """Recover the exact dispatch and wakeup state across multiple openings.

    :param tmp_path: Isolated trading database directory.
    :returns: None.
    :raises AssertionError: Reservations are lost or a duplicate release reaches the desk.
    """
    db = tmp_path / "opening.db"
    with SQLiteScheduler(db) as desk:
        desk.post_events(OPEN_TIME, LOCAL_WORKER, *build_feed_timeline())
    with SQLiteScheduler(db) as desk:
        assert desk.get_next_time() == OPEN_TIME and not desk.tasks
        first = desk.step_frame()
        assert len(first.dispatches) == 2
        quote, backup = first.dispatches
    with SQLiteScheduler(db) as desk:
        assert desk.list_pending_dispatches() == first.dispatches
        assert not desk.run_timeline()
        with pytest.raises(StopIteration):
            desk.step_frame()
        send_events(desk, OPEN_TIME, ExecutionAccepted(quote.execution_id))
        assert desk.list_pending_dispatches() == [backup]
        desk.post_events(OPEN_TIME, ExecutionStarted(quote.execution_id))
        desk.post_events(OPEN_TIME + MINUTE, ExecutionFinished(quote.execution_id, 0))
    with SQLiteScheduler(db) as desk:
        assert desk.step_frame().occupied == {"local": 2}
        assert desk.get_next_time() == OPEN_TIME + MINUTE
        assert desk.step_frame().dispatches[0].key == SNAPSHOT
        assert desk.tasks[EXCHANGE].state == TaskState.SUCCESS
        desk.advance_clock(OPEN_TIME + 3 * MINUTE)
    with SQLiteScheduler(db) as desk:
        assert desk.now == OPEN_TIME + 3 * MINUTE and desk.get_next_time() is None
        assert len(desk.list_pending_dispatches()) == 2
        with pytest.raises(ValueError, match="already reached"):
            desk.post_events(OPEN_TIME, LOCAL_WORKER)
    with closing(sqlite3.connect(db)) as reader:
        assert reader.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert reader.execute("SELECT count(*) FROM dependency_edges").fetchone() == (4,)
        assert reader.execute("SELECT count(*) FROM task_versions").fetchone() == (4,)


def test_rollback_market_open(tmp_path):
    """Abort the first dispatch after provisional writes and retry the whole frame.

    :param tmp_path: Private SQLite file.
    :returns: None.
    :raises AssertionError: The failed write publishes a partial batch or consumes IDs.
    """
    db = tmp_path / "settlement.db"
    with SQLiteScheduler(db) as desk, closing(sqlite3.connect(db)) as audit:
        desk.post_events(OPEN_TIME, LOCAL_WORKER, *build_feed_timeline())
        audit.execute("""CREATE TRIGGER refuse_delivery BEFORE INSERT ON hook_events
                         BEGIN SELECT RAISE(ABORT,'closing auction'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="closing auction"):
            desk.step_frame()
        assert not desk.tasks and not desk.executions and desk.now is None
        assert desk.get_next_time() == OPEN_TIME
        for table in ("task_versions", "task_executions", "dependency_edges", "hook_events"):
            assert audit.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
        audit.execute("DROP TRIGGER refuse_delivery")
        assert desk.step_frame().dispatches[0].execution_id == 1


def test_reject_stale_writer(tmp_path):
    """Prevent a stale process from overwriting another desk's advanced clock.

    :param tmp_path: Temporary WAL database.
    :returns: None.
    :raises AssertionError: A second writer can commit using stale reservations.
    """
    db = tmp_path / "concurrent.db"
    with SQLiteScheduler(db) as first, SQLiteScheduler(db) as stale:
        first.advance_clock(OPEN_TIME)
        with pytest.raises(RuntimeError, match="another scheduler"):
            stale.post_events(OPEN_TIME, TaskSpec(EXCHANGE))
        assert not stale.tasks


def test_preserve_priority_order(tmp_path):
    """Keep the high-priority release first even though it has the larger execution ID.

    :param tmp_path: Private priority recovery file.
    :returns: None.
    :raises AssertionError: Recovery sorts by execution ID rather than decision order.
    """
    db = tmp_path / "priority.db"
    with SQLiteScheduler(db) as desk:
        first = send_events(
            desk, OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE), TaskSpec(SNAPSHOT, priority=5000)
        )
        assert first.dispatches[0].key == SNAPSHOT
    with SQLiteScheduler(db) as desk:
        assert desk.list_pending_dispatches() == first.dispatches


def test_refuse_unreadable_report(tmp_path):
    """Reject a malformed execution ID before it can poison a later restart.

    :param tmp_path: Temporary exchange journal.
    :returns: None.
    :raises AssertionError: A malformed report enters the replay log.
    """
    db = tmp_path / "reports.db"
    with SQLiteScheduler(db) as desk:
        send_events(desk, OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE))
        with pytest.raises(ValueError, match="execution_id"):
            desk.post_events(OPEN_TIME, ExecutionAccepted("market-1"))
    with SQLiteScheduler(db) as desk:
        assert desk.get_next_time() is None and desk.list_pending_dispatches()[0].execution_id == 1
