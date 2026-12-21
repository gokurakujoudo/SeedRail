"""Define the settlement partitions and simulated worker."""

from datetime import UTC, datetime, timedelta

from seedrail_scheduler.domain.execution_records import (
    WorkerSnapshot,
)
from seedrail_scheduler.domain.task_definitions import (
    InstanceKey,
)

OPEN_TIME = datetime(2026, 12, 18, 9, tzinfo=UTC)
DAY = timedelta(days=1)
LOCAL_WORKER = WorkerSnapshot("sim", 8)


def make_settlement_key(index):
    """Build a settlement key.

    :param index: Settlement partition.
    :returns: Logical key for the fixture date.
    """
    return InstanceKey("settlement", f"settle_{index}", OPEN_TIME.date())
