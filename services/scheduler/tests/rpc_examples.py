"""Generate local service settings and a Friday-to-Monday pricing case."""

import socket
import sys
from datetime import date

from seedrail_contracts.rpc_messages import SchedulerSettings, ServiceAddress, WorkerSettings
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency, TaskSpec


def make_configs(root):
    """Choose distinct loopback ports and private credentials.

    :param root: Test-owned temporary directory.
    :returns: Settings for the Scheduler, Worker and seed publisher.
    """
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        first, second = a.getsockname()[1], b.getsockname()[1]
    client = ServiceAddress(port=first, token="test-publisher-credential")
    peer = ServiceAddress(port=second, token="test-worker-credential")
    worker = WorkerSettings(
        **peer.model_dump(),
        root=root / "worker",
        name="market",
        scheduler_port=first,
        interval=0.2,
        capacity=1,
    )
    scheduler = SchedulerSettings(
        **client.model_dump(),
        workers={"market": peer},
        database=root / "scheduler.sqlite",
        silence=4,
        management_token="test-management-credential",
    )
    return scheduler, worker, client


def make_seed(root, day=6, code="print(42)"):
    """Require Friday quotes for Monday valuation.

    :param root: Business files directory.
    :param day: Calendar day in February 2026.
    :param code: Independent business command body.
    :returns: One resolved business definition.
    """
    friday = InstanceKey("quotes", date(2026, 2, 6))
    key = friday if day == 6 else InstanceKey("valuation", date(2026, 2, day))
    task = TaskSpec(
        key,
        TaskDependency(friday) if day != 6 else None,
        task_id=key.task_instance_id,
        business_calendar="ALL_WEEKDAYS",
        argv=(sys.executable, "-IB", "-c", code),
        cwd=str(root),
        expected_exit_codes=[0],
    )
    return SeedBatch(1, "pricing", key.as_of_date, "prices", "prices.A", "test.lclcfg", (), (task,))
