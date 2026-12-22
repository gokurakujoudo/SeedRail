"""Define the overnight settlement desk and cutoff."""

from datetime import UTC, datetime, timedelta

from seedrail_contracts.task_definitions import (
    InstanceKey,
)
from seedrail_scheduler.domain.execution_records import (
    WorkerSnapshot,
)

CUTOFF = datetime(2026, 12, 21, 21, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
BALANCE = InstanceKey("settlement.roll_balance.FX", CUTOFF.date())
CASH_WORKER = WorkerSnapshot("cash-desk", 1)
