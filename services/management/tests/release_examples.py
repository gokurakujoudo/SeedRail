"""Record simulated Worker exits and real log files in an isolated closing session."""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from rpc_scenarios import WireFaults
from seedrail_contracts.task_definitions import InstanceKey
from seedrail_management.monitor.management_service import ManagementService
from seedrail_scheduler.domain.worker_events import WorkerUpdate
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.execution_store import save_report, write_store
from seedrail_worker.local_worker import LocalWorker
from seedrail_worker.wrapper_pool import reserve_ticket

OPEN = datetime(2026, 12, 18, 17, tzinfo=UTC)
MINUTE = timedelta(minutes=1)


def finish_task(
    engine: ServiceRuntime, host: LocalWorker, key: InstanceKey, minute: int, code: int
) -> int:
    """Write a Worker log and deliver its exit fact without launching any command.

    :param engine: The same running journal throughout the close.
    :param host: Single-slot Worker whose private journal serves the log.
    :param key: Expected holder of the only reservation.
    :param minute: Simulated completion time after 17:00 UTC.
    :param code: Normal process exit.
    :returns: The actual execution identifier assigned by Scheduler.
    :raises AssertionError: Another job occupied the slot or a dispatch was repeated.
    :raises OSError: The simulated process cannot write its private log.
    :raises sqlite3.Error: A journal could not record the handoff.
    """
    (item,) = engine.list_bindings(host.name)
    eid = item.execution_id
    assert item.key == key and engine.tasks[key].active_id == eid
    assert item.dispatch_seq == 1 and item.manual_action is None
    assert engine.workers[host.name].capacity == 1
    start = OPEN + (minute - 1) * MINUTE
    assert item.dispatched_at == engine.current_frame.at == start
    assert [order.execution_id for order in engine.current_frame.dispatches] == [eid]
    assert not engine.current_frame.stop_requests
    end = start + MINUTE
    with host.lock, write_store(host.root) as db:
        ticket = reserve_ticket(db, engine.make_order(item), host.logs)
        folder = host.logs / ticket.ticket
        folder.mkdir(parents=True)
        (folder / "stdout").write_text(f"Execution {eid} returned {code}", encoding="utf8")
        report = ticket.model_copy(
            update=dict(
                accepted_at=start,
                started_at=start,
                main_exit_at=end,
                finished_at=end,
                reason="exit",
                exit_code=code,
            )
        )
        save_report(db, report)
    engine.commit_inputs(end, WorkerUpdate(eid, host.name, 1, report))
    assert engine.tasks[key].active_id is None and engine.tasks[key].retry_at is None
    return eid


type ReleaseProbe = Callable[[WireFaults, ManagementService, int, int], Awaitable[None]]


@contextmanager
def close_times() -> Iterator[None]:
    """Use the same four clock readings for API and browser runs.

    :yields: Control of the close with one simulated time per scheduling operation.
    """
    with (
        patch("seedrail_scheduler.rpc.worker_sessions.datetime") as worker,
        patch("seedrail_scheduler.rpc.seed_routes.datetime") as seed,
        patch("seedrail_scheduler.rpc.recovery_routes.datetime") as recover,
        patch("seedrail_scheduler.rpc.history_registration.datetime") as replay,
    ):
        worker.now.return_value = OPEN - MINUTE
        seed.now.return_value = OPEN
        recover.now.return_value = OPEN + 3 * MINUTE
        replay.now.return_value = OPEN + 5 * MINUTE
        yield
