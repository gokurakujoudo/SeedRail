"""Compare registration, mixed-depth counts, terminal bursts and full journal replay."""

import asyncio
import json
from collections import defaultdict, deque
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from time import perf_counter

import httpx
from capacity.capacity_samples import elapsed_ms, print_environment, print_results, sample_resources
from capacity.simulated_worker import SimulatedWorker
from rpc_examples import make_configs, make_seed
from seedrail_contracts.rpc_messages import SeedDocument, WorkerPulse
from seedrail_contracts.rpc_transport import send_message
from seedrail_contracts.task_definitions import (
    DependencyGroup,
    DependencyRule,
    InstanceKey,
    TaskDependency,
    TaskState,
)
from seedrail_scheduler.rpc.scheduler_service import SchedulerService
from seedrail_scheduler.store.service_runtime import ServiceRuntime


@dataclass(frozen=True)
class BurstShape:
    """Size the quote and valuation books independently from the report window.

    :param days: Business dates per trial.
    :param tasks: Daily task count, including eight quote sources.
    :param fan: Sources required per valuation.
    :param depth: Number of nested exact-count groups.
    :param slots: Simultaneous Worker slots.
    :param reports: Maximum simultaneous finishes.
    """

    days: int = 1
    tasks: int = 24
    fan: int = 4
    depth: int = 2
    slots: int = 8
    reports: int = 4


class TimedRuntime(ServiceRuntime):
    """Observe the existing write transaction without changing its SQLite settings."""

    @contextmanager
    def _write_revision(self) -> Generator[int]:
        """Measure write lock acquisition plus the revision check and total transaction.

        :yields: Revision allocated by the production writer.
        """
        start = perf_counter()
        with super()._write_revision() as revision:
            self.metrics["acquire_ms"].append(elapsed_ms(start))
            yield revision
        self.metrics["write_ms"].append(elapsed_ms(start))


async def send_books(peer: SimulatedWorker, root: Path, shape: BurstShape) -> None:
    """Seed each business day with quotes and exact-count valuation dependencies.

    :param peer: Registered peer linked to the test Scheduler.
    :param root: Isolated command folder.
    :param shape: Number of definitions, groups and required inputs.
    :returns: None after checking every receipt.
    """
    base = make_seed(root)
    service = peer.scheduler
    runtime = service.driver.engine
    for day in range(shape.days):
        sample_resources()
        date = base.as_of_date + timedelta(days=day)
        keys = [InstanceKey(f"book{i:03d}", date) for i in range(shape.tasks)]
        leaves = tuple(TaskDependency(key) for key in keys[: shape.fan])
        group = DependencyGroup(DependencyRule.EXACTLY_N, leaves, shape.fan)
        for _ in range(shape.depth - 1):
            group = DependencyGroup(DependencyRule.EXACTLY_N, (group,), 1)
        tasks = tuple(
            replace(
                base.tasks[0],
                key=key,
                task_id=key.task_instance_id,
                depends=None if i < 8 else group,
            )
            for i, key in enumerate(keys)
        )
        document = SeedDocument(replace(base, as_of_date=date, tasks=tasks))
        start = perf_counter()
        response = await send_message(
            service.client, service.config, f"seeds?submission_id=d{day}", document
        )
        runtime.metrics["seed_ms"].append(elapsed_ms(start))
        assert [r["status"] for r in response.json()] == ["added"] * shape.tasks


def verify_burst(engine: ServiceRuntime, shape: BurstShape) -> None:
    """Check all successful results, released slots and the actual evidence graph.

    :param engine: Completed or recovered Scheduler.
    :param shape: Independently expected quote and valuation counts.
    :returns: None.
    """
    total = shape.days * shape.tasks
    assert len(engine.tasks) == len(engine.executions) == total
    assert not engine.list_bindings("market")
    for eid, record in engine.executions.items():
        assert record.dispatch_seq == 1 and record.state == TaskState.SUCCESS
        assert engine.tasks[record.key].result_id == eid
        assert record.observation.ticket == f"test-{eid}" and record.observation.revision == 2
        day = record.key.as_of_date
        count = shape.fan if int(record.key.task_instance_id[-3:]) >= 8 else 0
        expected = [InstanceKey(f"book{i:03d}", day) for i in range(count)]
        assert [item.key for item in record.inputs] == expected
        if WorkerPulse.model_fields["release"].default != "0.0.13":
            dispatch = engine.overview.history.dispatches[eid]
            assert dispatch.at == record.dispatched_at
            assert [c.execution_id for c in dispatch.candidates] == [
                i.execution_id for i in record.inputs
            ]
            assert all(c.state == TaskState.SUCCESS and c.version == 0 for c in dispatch.candidates)
        for item in record.inputs:
            assert item.state == TaskState.SUCCESS
            assert item.execution_id == engine.tasks[item.key].result_id
            assert engine.overview.receipts[item.execution_id] <= record.dispatched_at


async def measure_burst(root: Path, shape: BurstShape, metrics: dict[str, list[float]]) -> None:
    """Time a full burst and recover the same database once without Worker calls.

    :param root: Fresh SQLite and business directory.
    :param shape: One controlled load level.
    :param metrics: Accumulated samples from independent trials of this level.
    :returns: None after a replay comparison and database close.
    """
    root.mkdir()
    config, _, _ = make_configs(root)
    config = config.model_copy(update={"silence": 60})
    peer = SimulatedWorker(shape.slots)
    with TimedRuntime(config.database) as runtime:
        runtime.metrics = metrics
        runtime.overview.samples = deque()
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(peer.route_request), trust_env=False
        ) as client:
            peer.scheduler = SchedulerService(runtime, config, client)
            await peer.register_worker()
            start = perf_counter()
            await send_books(peer, root, shape)
            remaining = shape.days * shape.tasks
            while remaining:
                sample_resources()
                await peer.scheduler.run_cycle()
                remaining -= await peer.finish_batch(shape.reports)
            metrics["burst_ms"].append(elapsed_ms(start))
        verify_burst(runtime, shape)
        assert peer.started == set(runtime.executions)
        assert runtime.overview.frames == len(runtime.overview.samples)
        for _, decision, commit in runtime.overview.samples:
            metrics["decision_ms"].append(decision)
            metrics["commit_ms"].append(commit)
        for record in runtime.executions.values():
            metrics["dispatch_ms"].append(
                (record.dispatched_at - record.queued_at).total_seconds() * 1000
            )
        metrics["frames"].append(runtime.overview.frames)
        metrics["journal_B"].append(
            runtime._db.execute(
                "SELECT SUM(length(CAST(payload AS BLOB))) FROM runtime_log"
            ).fetchone()[0]
        )
        seen = set()
        for (payload,) in runtime._db.execute("SELECT payload FROM scheduler_frames"):
            for key, snapshot in json.loads(payload).get("observations", {}).items():
                assert int(key) not in seen
                seen.add(int(key))
                metrics["snapshot_B"].append(len(json.dumps(snapshot, sort_keys=True).encode()))
        assert seen == (
            set() if WorkerPulse.model_fields["release"].default == "0.0.13" else peer.started
        )
    start = perf_counter()
    with ServiceRuntime(config.database) as restored:
        metrics["replay_ms"].append(elapsed_ms(start))
        assert restored.executions == runtime.executions
        verify_burst(restored, shape)


def test_protocol_bursts(tmp_path: Path) -> None:
    """Change one factor at a time, running three clean journals at every level.

    :param tmp_path: Private test folder.
    :returns: None. All printed summaries follow evidence verification.
    """
    print_environment()
    release = WorkerPulse.model_fields["release"].default
    assert release == ("0.0.13" if Path.cwd().name == "baseline" else "0.0.15")
    cases = {
        "base": BurstShape(),
        "days": BurstShape(days=2),
        "tasks": BurstShape(tasks=48),
        "fan": BurstShape(fan=8),
        "depth": BurstShape(depth=4),
        "slots": BurstShape(slots=16),
        "reports": BurstShape(reports=8),
    }
    for name, shape in cases.items():
        metrics = defaultdict(list)
        for repetition in range(3):
            asyncio.run(measure_burst(tmp_path / f"{name}-{repetition}", shape, metrics))
        print_results(f"C1 {name}", **metrics)
