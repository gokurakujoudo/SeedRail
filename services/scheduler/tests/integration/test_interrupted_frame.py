"""Interrupt a real scheduler process at SQLite and callback boundaries."""

import subprocess
import sys

import pytest
from scenarios.pricing_scenario import (
    EXCHANGE,
    LOCAL_WORKER,
    OPEN_TIME,
    build_feed_timeline,
    send_events,
)
from seedrail_scheduler.runtime.scheduler_core import StepScheduler
from seedrail_scheduler.store.hook_delivery import HookSubscription
from seedrail_scheduler.store.sqlite_scheduler import SQLiteScheduler

# The child exits without finally blocks, context manager cleanup or connection close.
CHILD_SCRIPT = """
import os, sys
from pathlib import Path
sys.path[:0] = [str(Path.cwd()/'src'),str(Path.cwd()/'tests')]
from scenarios.pricing_scenario import OPEN_TIME, LOCAL_WORKER, build_feed_timeline
from seedrail_scheduler.store.hook_delivery import HookSubscription
from seedrail_scheduler.store.sqlite_scheduler import SQLiteScheduler

boundary = sys.argv[1]
host = SQLiteScheduler(Path(sys.argv[2]))
host.post_events(OPEN_TIME,LOCAL_WORKER,*build_feed_timeline())
if boundary == "before":
    host._db.create_function("lose_power",0,lambda:os._exit(71))
    host._db.execute("CREATE TEMP TRIGGER lose_frame BEFORE INSERT ON hook_events BEGIN SELECT lose_power(); END")
host.step_frame()
if boundary == "callback":
    def record_notice(message):
        Path(sys.argv[2]).with_suffix(".seen").write_text(str(message.event_id))
        os._exit(73)
    host.hooks.deliver_pending(HookSubscription("alerts",record_notice))
os._exit(72)
"""


@pytest.mark.parametrize("boundary,code", [("before", 71), ("after", 72), ("callback", 73)])
def test_interrupt_price_batch(tmp_path, boundary, code):
    """Reopen the WAL after an abrupt exit and inspect the first unconfirmed event.

    :param tmp_path: Temporary trading database.
    :param boundary: Before commit, after commit or inside a subscriber.
    :param code: Expected child exit code identifying the interruption point.
    :returns: None.
    :raises AssertionError: Partial registrations, lost events or duplicate dispatches survive.
    :raises subprocess.TimeoutExpired: The test process did not reach the interruption point.
    """
    db = tmp_path / "trading.db"
    result = subprocess.run(
        [sys.executable, "-IB", "-c", CHILD_SCRIPT, boundary, str(db)], timeout=25
    )
    assert result.returncode == code
    messages = []
    with SQLiteScheduler(db) as host:
        if boundary == "before":
            assert not host.tasks and not host.list_pending_dispatches()
            assert host.get_next_time() == OPEN_TIME
            assert len(host.step_frame().dispatches) == 2
        assert not host.run_timeline() and len(host.tasks) == 4
        reference = send_events(StepScheduler(), OPEN_TIME, LOCAL_WORKER, *build_feed_timeline())
        assert host.list_pending_dispatches() == reference.dispatches
        assert host.tasks[EXCHANGE].attempts == [1]
        host.hooks.deliver_pending(HookSubscription("alerts", messages.append), limit=1)
        assert messages[0].event_id == 1
        if boundary == "callback":
            assert int(db.with_suffix(".seen").read_text()) == messages[0].event_id
            replayed = []
            host.hooks.deliver_pending(HookSubscription("alerts", replayed.append), limit=1)
            assert replayed[0].event_id == 2
