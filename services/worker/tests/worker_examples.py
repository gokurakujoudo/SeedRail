"""Build disposable exchange commands for Worker tests."""

import sys
import time
from datetime import date

from seedrail_contracts.task_definitions import InstanceKey
from seedrail_contracts.worker_dispatch import DispatchRequest
from seedrail_worker.execution_store import prepare_store, read_report, write_store
from seedrail_worker.wrapper_pool import reserve_ticket


def build_request(code="print('quote')", **options):
    """Build a pricing dispatch with explicit test-owned inputs.

    :param code: Body of the market data command.
    :param options: Overrides for the dispatch.
    :returns: A frozen command for this execution.
    """
    fields = dict(
        source="daily",
        execution_id=1,
        key=InstanceKey("price", date(2026, 2, 9)),
        version=0,
        attempt=1,
        worker="pricing",
        argv=(sys.executable, "-IB", "-c", code),
    )
    return DispatchRequest(**(fields | options))


def wait_until(probe):
    """Wait for a bounded observable process transition.

    :param probe: Function that returns a truthy result when ready.
    :returns: The first matching observation.
    :raises AssertionError: The process failed to reach the requested state.
    """
    end = time.monotonic() + 15
    while time.monotonic() < end:
        if result := probe():
            return result
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for {probe!r}.")


def save_order(root, request, stop=None):
    """Prepare a local reservation before starting the job.

    :param root: Private journal.
    :param request: Frozen pricing command.
    :param stop: Stop already committed by the operator.
    :returns: Ticket for this order.
    """
    prepare_store(root, "pricing")
    with write_store(root) as db:
        ticket = reserve_ticket(db, request, root / "logs").ticket
        db.execute("UPDATE executions SET stop=?", (stop,))
    return ticket


def read_order(root):
    """Read an order while the Wrapper is running or after exit.

    :param root: Directory containing exactly one order.
    :returns: Last recorded facts.
    """
    with write_store(root) as db:
        return read_report(db.execute("SELECT * FROM executions").fetchone())
