"""Replay pricing feeds, a market snapshot and a single-source alert."""

from datetime import UTC, date, datetime, timedelta

from seedrail_scheduler.domain.execution_records import (
    WorkerSnapshot,
)
from seedrail_scheduler.domain.task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
    TaskSpec,
)

MONDAY = date(2026, 12, 21)
FRIDAY = date(2026, 12, 18)
OPEN_TIME = datetime(2026, 12, 21, 9, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
EXCHANGE, VENDOR, SNAPSHOT, ALERT = (
    InstanceKey("pricing", name, MONDAY)
    for name in ("exchange_prices", "vendor_prices", "publish_snapshot", "single_source_alert")
)
LOCAL_WORKER = WorkerSnapshot("local", 4)


def build_feed_timeline():
    """Build the fixed pricing scenario for later template comparisons.

    :returns: Two price feeds, a snapshot and a single-source alert.
    """
    leaves = (TaskDependency(EXCHANGE), TaskDependency(VENDOR))
    return (
        TaskSpec(EXCHANGE),
        TaskSpec(VENDOR, expected_exit_codes=[0]),
        TaskSpec(SNAPSHOT, DependencyGroup(DependencyRule.ANY, leaves)),
        TaskSpec(ALERT, DependencyGroup(DependencyRule.EXACTLY_N, leaves, 1)),
    )


def list_dispatches(frame):
    """Read the worker assignment order for a pricing frame.

    :param frame: Processed batch of pricing events.
    :returns: Logical keys in dispatch order.
    """
    return [execution.key for execution in frame.dispatches]


def send_events(scheduler, at, *events):
    """Process expected trading events and check all intermediate frames.

    :param scheduler: Scheduler under test.
    :param at: Delivery time.
    :param events: One or more simulated inputs.
    :returns: Last processed frame.
    :raises AssertionError: An input was rejected.
    :raises ValueError: The timestamp is invalid or in the past.
    """
    scheduler.post_events(at, *events)
    frames = scheduler.advance_clock(at)
    assert not [msg for frame in frames for msg in frame.rejected]
    return frames[-1]
