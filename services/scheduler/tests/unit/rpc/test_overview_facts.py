"""Prove that the shift desk counts actual executions independently of business outcomes."""

import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency, TaskSpec, TaskState
from seedrail_contracts.worker_dispatch import ExecutionReport
from seedrail_scheduler.domain.execution_records import (
    ExecutionAccepted,
    TaskControl,
    WorkerSnapshot,
    WorkerUpdate,
)
from seedrail_scheduler.rpc.overview_health import find_reason
from seedrail_scheduler.rpc.overview_queries import OverviewQuery, observe_runtime
from seedrail_scheduler.rpc.runtime_access import RuntimeAccess
from seedrail_scheduler.rpc.runtime_views import RuntimeViews
from seedrail_scheduler.rpc.worker_sessions import WorkerSessions
from seedrail_scheduler.store.service_runtime import ServiceRuntime

OPEN = datetime(2026, 12, 14, 9, tzinfo=UTC)
KEY = InstanceKey("lse.quotes", OPEN.date())
HOST = WorkerSnapshot("market", 1, managed=True)
RIGHTS = json.dumps(dict(task_view=[""], read_formal=[""], read_temporary=[]))


def read_shift(engine, at=OPEN, **filters):
    """Sample a single day without running a frame or touching a hook subscription.

    :param engine: Recovered or live price journal.
    :param at: Observation clock.
    :param filters: Additional desk filters.
    :returns: Desk counters and rows.
    """
    view = RuntimeViews(WorkerSessions(engine), [HOST.name])
    query = OverviewQuery(RIGHTS, KEY.as_of_date, KEY.as_of_date, **filters)
    return observe_runtime(view, query, at)


def report_close(eid, start, end, code=0, reason="exit"):
    """Build cumulative tree evidence with independent start and completion times.

    :param eid: Execution booked on the market host.
    :param start: Launch instant, absent if launch never occurred.
    :param end: Process tree completion.
    :param code: Main command result.
    :param reason: Confirmed wrapper verdict.
    :returns: Worker fact for the first assignment.
    """
    return WorkerUpdate(
        eid,
        HOST.name,
        1,
        ExecutionReport(
            revision=2,
            source="market",
            execution_id=eid,
            ticket="close",
            accepted_at=start or OPEN,
            started_at=start,
            finished_at=end,
            reason=reason,
            exit_code=code,
        ),
    )


def test_retry_and_manual_recovery(tmp_path):
    """Keep the first incident through retry and separate withdrawal from throughput.

    :param tmp_path: Isolated exchange database.
    :returns: None.
    """
    with ServiceRuntime(tmp_path / "market.sqlite") as engine:
        start = OPEN - timedelta(minutes=1)
        engine.commit_inputs(
            start,
            HOST,
            TaskSpec(KEY, retries=1, retry_delay=timedelta(minutes=4), expected_exit_codes=(0,)),
        )
        engine.commit_inputs(OPEN, report_close(1, start, OPEN, 7))
        initial = read_shift(engine)
        assert initial["states"]["Failure"] == 0 and initial["states"]["WaitTime"] == 1
        assert initial["pending"] == initial["items"][0]["occurrences"] == 1
        assert initial["items"][0]["reason"] == "retry" and initial["flow"]["finished"] == 1
        retry = OPEN + timedelta(minutes=4)
        engine.advance_clock(retry)
        second = report_close(2, retry, retry + timedelta(minutes=1))
        engine.commit_inputs(
            retry,
            replace(
                second,
                report=second.report.model_copy(
                    update=dict(reason=None, exit_code=None, finished_at=None, revision=1)
                ),
            ),
        )
        running = read_shift(engine, retry)
        assert running["states"]["Running"] == running["pending"] == 1
        assert running["items"][0]["state_changed_at"] == retry > running["items"][0]["first"]
        engine.commit_inputs(second.report.finished_at, second)
        assert read_shift(engine)["pending"] == 0
        withdraw = OPEN + timedelta(minutes=8)
        engine.commit_inputs(withdraw, TaskControl(KEY, "abolish"))
        row = read_shift(engine, withdraw)["items"][0]
        assert row["first"] == withdraw and row["incident"] == "Abolished"
        fixed = OPEN + timedelta(minutes=12)
        engine.commit_inputs(fixed, TaskControl(KEY, "mark_as_success", reason="Repriced offline."))
        actual = read_shift(engine, fixed)
        assert actual["states"]["ManuallySucceeded"] == 1 and actual["pending"] == 0
        assert actual["flow"]["started"] == actual["flow"]["finished"] == 2


def test_delayed_terminal_receipt(tmp_path):
    """Backfill the correct minute exactly once across duplicate delivery and recovery.

    :param tmp_path: Isolated exchange database.
    :returns: None.
    """
    path = tmp_path / "reconcile.sqlite"
    observed = OPEN + timedelta(minutes=10)
    with ServiceRuntime(path) as engine:
        engine.commit_inputs(OPEN, HOST, TaskSpec(KEY, expected_exit_codes=(0,)))
        end = report_close(1, OPEN, OPEN, 7)
        engine.commit_inputs(observed, replace(end, dispatch_seq=2))
        assert read_shift(engine)["flow"]["finished"] == 0
        engine.commit_inputs(observed, end)
        engine.commit_inputs(observed + timedelta(minutes=1), end)
    with ServiceRuntime(path) as engine:
        actual = read_shift(engine, observed)
        flow = actual["flow"]
        assert actual["pending"] == flow["finished"] == 1
        assert flow["minutes"][-11]["finished"] == 1 and not flow["minutes"][-1]["finished"]
        assert flow["delay_seconds"] == 600
        assert actual["scheduler"]["frames"] == 5
        assert actual["scheduler"]["samples"] == 1


def test_wait_and_roll_back(tmp_path):
    """Ignore uncommitted outcomes, protect independent deadlines and leave timers untouched.

    :param tmp_path: Isolated exchange database.
    :returns: None.
    :raises sqlite3.Error: Test journal setup failed.
    """
    child = InstanceKey("lse.nav", KEY.as_of_date)
    with ServiceRuntime(tmp_path / "london.sqlite") as engine:
        engine.commit_inputs(
            OPEN,
            HOST,
            TaskSpec(KEY, expected_exit_codes=(0,)),
            TaskSpec(child, TaskDependency(KEY), deadline=OPEN + timedelta(minutes=5)),
        )
        db = engine.operations.db
        failed = report_close(engine.tasks[KEY].active_id, OPEN, OPEN, 7)
        db.execute(
            "CREATE TRIGGER block_event BEFORE INSERT ON hook_events BEGIN SELECT RAISE(ABORT,'full'); END;"
        )
        with pytest.raises(sqlite3.Error, match="full"):
            engine.commit_inputs(OPEN, failed)
        db.execute("DROP TRIGGER block_event")
        assert not read_shift(engine)["pending"]
        engine.commit_inputs(OPEN, failed)
        before = (engine.read_revision(), db.total_changes, repr(engine._events))
        snapshot = read_shift(engine)
        assert snapshot["reasons"]["impossible"] == 1
        assert snapshot["scheduler"]["future"] >= 1
        assert before == (engine.read_revision(), db.total_changes, repr(engine._events))
        engine.advance_clock(OPEN + timedelta(minutes=6))
        actual = read_shift(engine)
        assert actual["pending"] == 2 and actual["states"]["Overdue"] == 1
        assert actual["flow"]["finished"] == 1


@pytest.mark.parametrize("action", ["skip", "cancel"])
def test_pause_and_replace(tmp_path, action):
    """Keep an alert through retry and replacement until the operator closes it.

    :param tmp_path: Private exchange database.
    :param action: Voluntary cancellation or skip.
    :returns: None.
    """
    with ServiceRuntime(tmp_path / "replace.sqlite") as engine:
        quote = TaskSpec(KEY, retries=2, expected_exit_codes=[0], retry_delay=timedelta(minutes=1))
        engine.commit_inputs(OPEN, HOST, quote)
        engine.commit_inputs(OPEN, report_close(1, OPEN, OPEN, 9))
        engine.commit_inputs(OPEN, TaskControl(KEY, "pause"))
        assert read_shift(engine)["items"][0]["state"] == "Paused"
        replaced = replace(quote, argv=("new-prices",), initial_state=TaskState.PAUSED)
        engine.commit_inputs(OPEN, replaced)
        data = read_shift(engine)
        assert data["items"][0]["occurrences"] == data["flow"]["replaced"] == 1
        assert data["items"][0]["incident"] == "Failure"
        engine.commit_inputs(OPEN, TaskControl(KEY, action))
        assert not read_shift(engine)["pending"]


def test_interrupt_and_loss(tmp_path):
    """Distinguish a stopped process tree, an uncertain clock and a missing start.

    :param tmp_path: Temporary worker journal.
    :returns: None.
    """
    with ServiceRuntime(tmp_path / "lost.sqlite") as engine:
        engine.commit_inputs(OPEN, HOST, TaskSpec(KEY))
        assert read_shift(engine)["reasons"] == {"dispatch": 1}
        engine.commit_inputs(OPEN, ExecutionAccepted(1))
        assert read_shift(engine)["reasons"] == {"accepted": 1}
        engine.commit_inputs(OPEN, report_close(1, OPEN, OPEN, None, "interrupt"))
        actual = read_shift(engine)
        assert actual["pending"] == 0 and actual["flow"]["interrupted"] == 1
        engine.commit_inputs(OPEN, TaskControl(KEY, "force_rerun"))
        driver = WorkerSessions(engine)
        driver.invalid_times.add(2)
        result = observe_runtime(
            RuntimeViews(driver, []), OverviewQuery(RIGHTS, OPEN.date(), OPEN.date()), OPEN
        )
        assert result["flow"]["unknown"] == 1
        engine.commit_inputs(OPEN, report_close(2, None, OPEN, None, "lost"))
        flow = read_shift(engine)["flow"]
        assert flow["unknown"] == flow["started"] == flow["finished"] == 1
        engine.commit_inputs(OPEN, TaskControl(KEY, "force_rerun"))
        engine.commit_inputs(OPEN, report_close(3, OPEN, OPEN, None, "lost"))
        flow = read_shift(engine)["flow"]
        assert flow["unknown"] == flow["started"] == 2 and flow["finished"] == 1


def test_pending_replacement(tmp_path):
    """Report pending stops separately from natural failures and blocked downstream tasks.

    :param tmp_path: Private market database.
    :returns: None.
    """
    child = InstanceKey("nav", KEY.as_of_date)
    with ServiceRuntime(tmp_path / "replacement.sqlite") as engine:
        engine.commit_inputs(OPEN, HOST, TaskSpec(KEY), TaskSpec(child, TaskDependency(KEY)))
        assert read_shift(engine)["reasons"]["dependency"] == 1
        engine.commit_inputs(OPEN, TaskSpec(KEY, argv=("new",)))
        data = read_shift(engine, mode="reason", value="stopping")
        assert data["reasons"] == {"stopping": 1, "switching": 1}
        assert data["scheduler"]["stopping"] == data["total"] == 1
        restricted = RuntimeAccess(
            RuntimeViews(WorkerSessions(engine), []),
            json.dumps(dict(task_view=["new"], read_formal=["new"], read_temporary=[])),
        )
        assert find_reason(restricted, engine.tasks[child]) == "unknown"
        before = engine.tasks[KEY]
        eid = engine.tasks[KEY].active_id
        engine.commit_inputs(OPEN, report_close(eid, OPEN, OPEN, None, "supersede"))
        engine.commit_inputs(OPEN, TaskSpec(KEY, argv=("delayed",)))
        assert find_reason(restricted, before) == "switching"
        assert not read_shift(engine)["pending"]


def test_check_waiting_reasons(tmp_path):
    """Separate missing exchanges, offline hosts, mismatched tags, timers and hook lag.

    :param tmp_path: Temporary two-market desk.
    :returns: None.
    """

    def make_key(name):
        """Assign the current market date.

        :param name: Local task name.
        :returns: A dated key.
        """
        return InstanceKey(name, KEY.as_of_date)

    with ServiceRuntime(tmp_path / "reasons.sqlite") as engine:
        engine.commit_inputs(
            OPEN,
            TaskSpec(KEY),
            TaskSpec(make_key("reconcile"), TaskDependency(make_key("absent"))),
            TaskSpec(make_key("late"), not_before=OPEN + timedelta(hours=1)),
            TaskSpec(make_key("z.extra")),
            TaskSpec(make_key("fx"), tags=frozenset({"fx"})),
        )
        assert read_shift(engine)["reasons"] == {"missing": 1, "unknown": 3, "earliest": 1}
        engine.commit_inputs(OPEN, HOST)
        engine.operations.db.execute(
            "INSERT INTO hook_offsets VALUES('desk','execution.created',NULL)"
        )
        data = read_shift(engine, OPEN + timedelta(hours=2), mode="state", value="Ready")
        assert data["reasons"]["tags"] == data["reasons"]["offline"] == 1
        assert data["scheduler"]["hooks"] == {"desk": 5}
        assert data["scheduler"]["due"] == 1 and data["total"] == 3
        with pytest.raises(ProtocolError, match="invalid_overview_range"):
            read_shift(engine, offset=-1)
        denied = json.dumps(dict(task_view=[], read_temporary=[]))
        with pytest.raises(ProtocolError, match="access_denied"):
            observe_runtime(
                RuntimeViews(WorkerSessions(engine), []),
                OverviewQuery(denied, OPEN.date(), OPEN.date()),
                OPEN,
            )
