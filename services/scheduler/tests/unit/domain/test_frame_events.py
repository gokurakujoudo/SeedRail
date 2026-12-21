"""Check the isolation of audit data across settlement frames."""

from datetime import timedelta

from scenarios.cash_scenario import BALANCE, CUTOFF
from seedrail_scheduler.domain.frame_events import SchedulerFrame, StateChange, TaskWakeup
from seedrail_scheduler.domain.task_definitions import TaskState


def test_separate_cutoff_frames():
    """Keep the original settlement frame intact after the cutoff passes.

    :returns: None.
    :raises AssertionError: A later frame modifies an earlier decision or reservation.
    """
    original = SchedulerFrame(CUTOFF, ())
    wakeup = TaskWakeup(BALANCE, "deadline")
    later = SchedulerFrame(CUTOFF + timedelta.resolution, (wakeup,))
    later.changes.append(
        StateChange(BALANCE, TaskState.READY, TaskState.OVERDUE, "The settlement window closed.")
    )
    later.occupied["cash-desk"] = 0
    assert original.changes == [] and original.occupied == {}
    assert later.events == (wakeup,) and later.changes[0].key == BALANCE
