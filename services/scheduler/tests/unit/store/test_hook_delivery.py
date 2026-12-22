"""Confirm independent subscriptions during a price-source outage."""

import sqlite3
from contextlib import closing

import pytest
from scenarios.pricing_scenario import EXCHANGE, LOCAL_WORKER, OPEN_TIME, send_events
from seedrail_contracts.task_definitions import TaskSpec, TaskState
from seedrail_scheduler.domain.execution_records import ExecutionFinished, ExecutionStarted
from seedrail_scheduler.domain.status_events import HookTopic
from seedrail_scheduler.store.hook_delivery import HookSubscription
from seedrail_scheduler.store.sqlite_scheduler import SQLiteScheduler


def send_alert(sent, message):
    """Fail on the second visible transition after accepting the first one.

    :param sent: Simulated delivery log.
    :param message: Ordered price event.
    :returns: None.
    :raises OSError: The simulated alert relay is unavailable.
    """
    sent.append(message)
    if len(sent) == 2:
        raise OSError("Price alert service unavailable")


def test_resume_independent_alerts(tmp_path):
    """Retry the first failed notice without repeating the monitoring stream.

    :param tmp_path: Temporary notification database.
    :returns: None.
    :raises AssertionError: One consumer loses, skips or blocks another consumer's events.
    """
    path = tmp_path / "alerts.db"
    sent, audit = [], []

    desk = HookSubscription(
        "alerts", lambda message: send_alert(sent, message), frozenset({HookTopic.INSTANCE_CHANGED})
    )
    ledger = HookSubscription("ledger", audit.append)
    with SQLiteScheduler(path) as scheduler:
        scheduler.post_events(OPEN_TIME, LOCAL_WORKER, TaskSpec(EXCHANGE, expected_exit_codes=[0]))
        assert scheduler.hooks.deliver_pending(ledger)["ledger"].acknowledged == 0
        scheduler.step_frame()
        send_events(scheduler, OPEN_TIME, ExecutionStarted(1), ExecutionFinished(1, 9))
        result = scheduler.hooks.deliver_pending(desk, ledger)
        assert result["alerts"].acknowledged == 1
        assert result["alerts"].failed_event_id == sent[1].event_id
        assert "Price alert" in result["alerts"].error
        assert result["ledger"].acknowledged == len(audit) == 9
        assert audit[-1].event.after == TaskState.FAILURE
        assert sent[1].event.after == TaskState.RUNNING
        assert sent[1].frame_id == audit[-1].frame_id and sent[1].at == OPEN_TIME
    with SQLiteScheduler(path) as scheduler:
        resumed = scheduler.hooks.deliver_pending(desk, ledger, limit=1)
        assert sent[2] == sent[1]
        assert resumed["alerts"].acknowledged == 1 and not resumed["ledger"].acknowledged
        assert scheduler.hooks.deliver_pending(desk)["alerts"].acknowledged == 1
        assert sent[-1].event.after == TaskState.FAILURE


def test_protect_consumer_identity(tmp_path):
    """Reject recursive delivery and incompatible filter edits without advancing the cursor.

    :param tmp_path: Temporary runtime database.
    :returns: None.
    :raises AssertionError: Invalid consumer configuration changes confirmation state.
    """
    with SQLiteScheduler(tmp_path / "risk.db") as scheduler:
        poll = scheduler.hooks.deliver_pending
        send_events(scheduler, OPEN_TIME, TaskSpec(EXCHANGE))
        bad = HookSubscription("risk", lambda _: poll())
        assert "poll" in poll(bad)["risk"].error
        with pytest.raises(ValueError, match="new name"):
            poll(HookSubscription("risk", print, frozenset({HookTopic.INSTANCE_CHANGED})))
        with pytest.raises(ValueError, match="name"):
            poll(HookSubscription(" ", print))
        with pytest.raises(ValueError, match="distinct"):
            poll(bad, bad)
        with pytest.raises(ValueError, match="positive"):
            poll(bad, limit=0)
        log = []
        assert poll(HookSubscription("risk", log.append))["risk"].acknowledged == 4


def test_redeliver_unconfirmed_hook(tmp_path):
    """Simulate a durable callback whose acknowledgement write failed.

    :param tmp_path: Temporary runtime database.
    :returns: None.
    :raises AssertionError: A restart assigns a different event ID or skips the message.
    """
    db = tmp_path / "journal.db"
    sent = []
    sub = HookSubscription("accounting", sent.append)
    with SQLiteScheduler(db) as scheduler, closing(sqlite3.connect(db)) as audit:
        send_events(scheduler, OPEN_TIME, TaskSpec(EXCHANGE))
        audit.execute("""CREATE TRIGGER outage BEFORE UPDATE ON hook_offsets
                         BEGIN SELECT RAISE(ABORT,'power loss'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="power loss"):
            scheduler.hooks.deliver_pending(sub)
        audit.execute("DROP TRIGGER outage")
    with SQLiteScheduler(db) as scheduler:
        scheduler.hooks.deliver_pending(sub, limit=1)
        assert len(sent) == 2 and sent[0] == sent[1]
