"""Launch private Windows Scheduler and Worker processes for measured traffic."""

import secrets
import socket
import sqlite3
import subprocess
import sys
from contextlib import ExitStack, closing
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Self

import httpx
from capacity.capacity_samples import sample_resources
from rpc_examples import make_configs, make_seed
from seedrail_contracts.rpc_messages import ServiceAddress, WorkerSettings
from seedrail_contracts.seed_batches import encode_batch
from seedrail_contracts.task_definitions import InstanceKey, TaskDependency
from service_hosts import BOOT, await_condition

SCHEDULER = "seedrail_scheduler.rpc.service_command"
WORKER = "seedrail_worker.worker_commands"

BUSINESS = """import pathlib, subprocess, sys, time
name, delay, children, size, retry = sys.argv[1:]
path = pathlib.Path(name + ".starts")
with path.open("ab") as stream:
    stream.write(b"S")
sys.stdout.buffer.write(b"O" * int(size))
sys.stderr.buffer.write(b"E" * int(size))
jobs = [subprocess.Popen([sys.executable, "-IB", "-c", "import time; time.sleep(.05)"])
        for _ in range(int(children))]
time.sleep(float(delay))
hold = pathlib.Path("hold")
until = time.monotonic() + 40
while hold.exists():
    if time.monotonic() >= until:
        raise TimeoutError("Missing release at the Scheduler restart boundary.")
    time.sleep(.02)
assert all(job.wait() == 0 for job in jobs)
raise SystemExit(1 if retry and path.read_bytes() == b"S" else 0)
"""


@dataclass(frozen=True)
class CommandLoad:
    """Define one controlled command shape.

    :param nodes: Independent Worker processes.
    :param slots: Slots on each Worker.
    :param duration: Business delay in seconds.
    :param children: Extra Windows processes per command.
    :param size: Bytes per stream, excluding wrapper and protocol overhead.
    """

    nodes: int = 1
    slots: int = 1
    duration: float = 0.2
    children: int = 1
    size: int = 1024


def read_rows(database: Path, sql: str) -> list[tuple]:
    """Take a read-only snapshot of a test-owned Scheduler or Worker database.

    :param database: Existing SQLite file in the temporary directory.
    :param sql: Fixed observation statement.
    :returns: Materialized rows with no open transaction.
    """
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(sql).fetchall()


def stop_service(process: subprocess.Popen) -> None:
    """Stop and reap exactly the test child selected for fault injection.

    :param process: Live CLI process owned by the trial.
    :returns: None when the child has exited.
    """
    assert process.poll() is None
    process.kill()
    process.wait(10)


class NativeServices(ExitStack):
    """Own all local service processes, clients and configuration for one trial."""

    def __init__(self, root: Path, shape: CommandLoad) -> None:
        """Allocate distinct loopback endpoints and fresh random test credentials.

        :param root: Fresh private directory.
        :param shape: Node capacity and command dimensions.
        :returns: None.
        """
        super().__init__()
        self.root = root
        self.shape = shape
        root.mkdir()
        scheduler, worker, _ = make_configs(root)
        with ExitStack() as ports:
            endpoints = []
            for _ in range(shape.nodes + 1):
                bound = ports.enter_context(socket.socket())
                bound.bind(("127.0.0.1", 0))
                endpoints.append(
                    ServiceAddress(port=bound.getsockname()[1], token=secrets.token_hex(24))
                )
        self.operator = endpoints.pop()
        peers = {f"node{i}": peer for i, peer in enumerate(endpoints)}
        self.config = scheduler.model_copy(
            update={
                **self.operator.model_dump(),
                "workers": peers,
                "management_token": secrets.token_hex(24),
                "silence": 1.0,
            }
        )
        self.workers = {}
        for name, peer in peers.items():
            folder = root / name
            folder.mkdir()
            settings = WorkerSettings(
                name=name,
                root=folder,
                scheduler_port=self.operator.port,
                capacity=shape.slots,
                interval=worker.interval,
                **peer.model_dump(),
            )
            (folder / f"{WORKER}.json").write_text(settings.model_dump_json(), encoding="utf8")
        (root / f"{SCHEDULER}.json").write_text(self.config.model_dump_json(), encoding="utf8")
        self.database = self.config.database
        self.expected: dict[str, int] = {}

    def __enter__(self) -> Self:
        """Launch CLI modules from the disposable application snapshot.

        :returns: Ready-to-seed service set.
        """
        try:
            sample_resources()
            self.api = self.enter_context(
                httpx.Client(
                    base_url=f"http://127.0.0.1:{self.operator.port}/v1/",
                    headers={
                        "Authorization": f"Bearer {self.operator.token}",
                        "Content-Type": "application/json",
                    },
                    trust_env=False,
                    timeout=10,
                )
            )
            self.scheduler = self.start_service(self.root, SCHEDULER)
            for name in self.config.workers:
                self.workers[name] = self.start_service(self.root / name, WORKER)
            await_condition(lambda: self.api.get("executions/1").status_code == 404)
            await_condition(
                lambda: (
                    read_rows(self.database, "SELECT COUNT(*) FROM worker_stores")[0][0]
                    == self.shape.nodes
                )
            )
            self.source = read_rows(self.database, "SELECT source FROM service_identity")[0][0]
            return self
        except BaseException:
            self.close()
            raise

    def start_service(self, folder: Path, module: str) -> subprocess.Popen:
        """Keep CLI traffic logs away from measured standard output.

        :param folder: Service-specific settings and logs.
        :param module: Service CLI module inside the isolated source tree.
        :returns: Owned service process, reaped at the end of the trial.
        """
        output = self.enter_context((folder / "traffic.log").open("ab"))
        child = subprocess.Popen(
            [
                sys.executable,
                "-IB",
                "-c",
                BOOT,
                str(Path("src").absolute()),
                module,
                "serve",
                "-o",
                "config",
                module + ".json",
            ],
            cwd=folder,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        self.callback(child.wait, 10)
        self.callback(child.kill)
        return child

    def submit_orders(self, names: list[str], *, retry: bool = False, repeat: bool = False) -> None:
        """Seed a new group and optionally replay its original submission identifier.

        :param names: Unique instance identifiers, with quote reserved for the warm-up.
        :param retry: Fail the first command on its first attempt.
        :param repeat: Send the original Seed a second time.
        :returns: None after checking each import decision.
        """
        sample_resources()
        base = make_seed(self.root, 6 if names == ["quote"] else 9, BUSINESS)
        spec = base.tasks[0]
        shape = self.shape
        tasks = []
        for i, name in enumerate(names):
            again = retry and i == 0
            self.expected[name] = 2 if again else 1
            tasks.append(
                replace(
                    spec,
                    task_id=name,
                    key=InstanceKey(name, base.as_of_date),
                    argv=(
                        *spec.argv,
                        name,
                        str(shape.duration),
                        str(shape.children),
                        str(shape.size),
                        "retry" if again else "",
                    ),
                    depends=TaskDependency(InstanceKey("quote", date(2026, 2, 6)))
                    if name != "quote"
                    else None,
                    retries=int(again),
                )
            )
        body = encode_batch(replace(base, tasks=tuple(tasks)))
        for _ in range(2 if repeat else 1):
            response = self.api.post(f"seeds?submission_id={names[0]}", content=body)
            receipts = response.raise_for_status().json()
            assert [r["status"] for r in receipts] == ["added"] * len(names)

    def is_drained(self) -> bool:
        """Check all expected terminal states and acknowledgements across Worker stores.

        :returns: Whether every expected attempt has a confirmed terminal report.
        """
        count = sum(self.expected.values())
        ready = read_rows(self.database, "SELECT COUNT(*) FROM task_versions WHERE state='Success'")
        if ready[0][0] != len(self.expected):
            return False
        sql = "SELECT COUNT(*) FROM executions WHERE done=1 AND confirmed=revision"
        return count == sum(
            read_rows(self.root / name / "worker.sqlite", sql)[0][0] for name in self.workers
        )

    def warm_up(self) -> None:
        """Complete an upstream quote and a dependent valuation before measurement.

        :returns: None after both service journals agree.
        """
        self.submit_orders(["quote"])
        self.submit_orders(["valuation"])
        await_condition(self.is_drained)
        for process in self.workers.values():
            assert process.poll() is None
