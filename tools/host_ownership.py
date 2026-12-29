"""Guard local host ownership, configuration and final Worker shutdown checks."""

import _thread
import importlib
import msvcrt
import os
import secrets
import sqlite3
import sys
from collections.abc import Generator
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from threading import Event, Thread

from pydantic import Field
from seedrail_contracts.rpc_messages import (
    SchedulerSettings,
    ServiceAddress,
    WireRecord,
    WorkerSettings,
)
from seedrail_management.config.config_models import ManagementSettings
from seedrail_worker.execution_store import check_admission

MODULES = {
    "scheduler": "seedrail_scheduler.rpc.service_command",
    "management": "seedrail_management.management_command",
    "worker": "seedrail_worker.worker_commands",
}


class DeploymentSettings(WireRecord):
    """Identify one validated configuration and its runtime files.

    :param root: Private deployment directory.
    :param digest: Fingerprint of the four original files and launch paths.
    :param scheduler: Scheduler endpoints and journal.
    :param worker: Worker identity and journal.
    :param peer: Local maintenance endpoint.
    :param ports: Unique loopback ports by role.
    """

    root: Path
    digest: str
    scheduler: SchedulerSettings
    worker: WorkerSettings
    peer: ServiceAddress
    ports: dict[str, int]


class HostOwner(WireRecord):
    """Identify an individual service launch.

    :param role: Configured service.
    :param pid: Host process ID recorded for diagnosis only.
    :param parent_pid: Parent process ID, including the Windows virtual environment launcher.
    :param nonce: Random stop address unique to the launch.
    :param digest: Immutable deployment fingerprint.
    """

    role: str
    pid: int = Field(gt=0)
    parent_pid: int = Field(ge=0)
    nonce: str = Field(pattern="^[0-9a-f]{32}$")
    digest: str

    def locate_lock(self, root: Path) -> Path:
        """Bind every identity field to a lock held by this process alone.

        :param root: Deployment directory.
        :returns: A lock file unique to this launch.
        """
        key = sha256(self.model_dump_json().encode()).hexdigest()
        return root / (key + ".host")

    def locate_marker(self, root: Path) -> Path:
        """Resolve a stop request for this specific launch.

        :param root: Deployment directory.
        :returns: Path of the stop request.
        """
        return root / (self.role + ".stop." + self.nonce)


@contextmanager
def hold_lock(path: Path) -> Generator[None]:
    """Claim a Windows file lock until the operation or host exits.

    :param path: Dedicated ownership file inside a private deployment.
    :yields: Exclusive ownership.
    :raises OSError: The file is inaccessible or already locked.
    """
    with path.open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        yield


def check_lock(path: Path) -> bool:
    """Check a live lock without trusting files left by a crash.

    :param path: Host or launch lock.
    :returns: Whether another process holds the lock.
    :raises OSError: The lock cannot be inspected.
    """
    if not path.exists():
        return False
    with path.open("r+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except PermissionError:
            return True
    return False


def load_deployment(root: Path) -> DeploymentSettings:
    """Validate and fingerprint the same four buffers before acting.

    :param root: Restricted Windows configuration and control directory.
    :returns: Settings, launch fingerprint and unique host ports.
    :raises ValueError: Service identity, endpoint or credentials disagree.
    :raises OSError: A configuration file is unavailable.
    """
    data = {key: (root / (key + ".json")).read_bytes() for key in (*MODULES, "maintenance")}
    digest = sha256()
    for value in (os.fsencode(root), os.fsencode(sys.executable), *data.values()):
        digest.update(sha256(value).digest())
    scheduler = SchedulerSettings.model_validate_json(data["scheduler"])
    worker = WorkerSettings.model_validate_json(data["worker"])
    desk = ManagementSettings.model_validate_json(data["management"])
    peer = ServiceAddress.model_validate_json(data["maintenance"])
    ports = dict(scheduler=scheduler.port, management=desk.port, worker=worker.port)
    if (
        len(set(ports.values())) != 3
        or scheduler.workers != {worker.name: ServiceAddress(port=worker.port, token=worker.token)}
        or not scheduler.port == worker.scheduler_port == desk.scheduler.port == peer.port
        or peer.token != scheduler.maintenance_token
        or desk.scheduler.token != scheduler.management_token
    ):
        raise ValueError(
            f"Check the three distinct ports, single Worker and service credentials in {root}."
        )
    return DeploymentSettings(
        root=root,
        digest=digest.hexdigest(),
        scheduler=scheduler,
        worker=worker,
        peer=peer,
        ports=ports,
    )


def inspect_hosts(config: DeploymentSettings) -> dict[str, HostOwner]:
    """Require every live role to match the current files and its own launch lock.

    :param config: Expected deployment.
    :returns: Verified launches without pending shutdown requests.
    :raises RuntimeError: A role, process, configuration or pending stop prevents reuse.
    :raises OSError: A configuration, ownership file or lock cannot be read.
    :raises ValueError: The deployment or ownership record is invalid.
    """
    root = config.root
    if load_deployment(root).digest != config.digest:
        raise RuntimeError(f"Deployment changed during the operation. Restore the files at {root}.")
    owners: dict[str, HostOwner] = {}
    for role in MODULES:
        if not check_lock(root / (role + ".host.lock")):
            continue
        owner = HostOwner.model_validate_json((root / (role + ".owner")).read_bytes())
        if (
            owner.role != role
            or owner.digest != config.digest
            or not check_lock(owner.locate_lock(root))
        ):
            raise RuntimeError(f"Cannot verify {role}. Restore the original deployment at {root}.")
        if owner.locate_marker(root).exists():
            raise RuntimeError(f"Shutdown pending for {role} PID {owner.pid}. Wait for exit.")
        owners[role] = owner
    return owners


@contextmanager
def hold_worker_journal(config: DeploymentSettings) -> Generator[None]:
    """Keep the registered Worker journal in place until startup completes.

    :param config: Local deployment under the controller lock.
    :yields: Permission to start services with the original or first Worker journal.
    :raises OSError: The registered Worker journal is missing or inaccessible.
    :raises sqlite3.Error: A service database cannot provide its identity.
    :raises RuntimeError: The Worker journal changed or predates the last registration.
    """
    runtime = (config.root / config.scheduler.database).resolve()
    expected = None
    if runtime.is_file() and runtime.stat().st_size:
        with closing(sqlite3.connect(runtime.as_uri() + "?mode=ro", uri=True)) as db:
            expected = db.execute(
                "SELECT store_id,boot FROM worker_stores WHERE name=?", (config.worker.name,)
            ).fetchone()
    if expected is None:
        yield
        return
    journal = (config.root / config.worker.root / "worker.sqlite").resolve()
    with journal.open("rb"):
        # Let SQLite undo a crashed write before reading the ID, but never create a store.
        with closing(sqlite3.connect(journal.as_uri() + "?mode=rw", uri=True)) as db:
            local = db.execute(
                """SELECT store_id,boot FROM identity_store,worker
                WHERE identity_store.id=1 AND worker.id=1 AND name=?""",
                (config.worker.name,),
            ).fetchone()
        # A Worker can restart while the Scheduler is down and register a later boot.
        if not local or local[0] != expected[0] or local[1] < expected[1]:
            raise RuntimeError(
                f"Worker {config.worker.name} at {journal} differs from the registration "
                f"in {runtime}. Restore the original Worker journal before restarting."
            )
        yield


def inspect_worker(config: DeploymentSettings) -> tuple[str, int]:
    """Independently confirm the original Worker has nothing left to deliver or execute.

    :param config: Launch configuration.
    :returns: Local store identity and boot number.
    :raises OSError: Worker admission cannot be checked.
    :raises sqlite3.Error: The local Worker journal cannot be read.
    :raises RuntimeError: Admission, identity, active work or pending reports block shutdown.
    """
    root = (config.root / config.worker.root).resolve()
    url = (root / "worker.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(url, uri=True)) as db:
        row = db.execute(
            """SELECT store_id,boot FROM identity_store,worker
            WHERE identity_store.id=1 AND worker.id=1 AND name=? AND fault=''
            AND NOT EXISTS(SELECT 1 FROM executions WHERE done IS NOT 1 OR revision IS NOT confirmed)""",
            (config.worker.name,),
        ).fetchone()
    if row is None or check_admission(root):
        raise RuntimeError(f"Worker at {root} is not clear. Check storage and outstanding records.")
    return row


def run_host(role: str, expected: str) -> int:
    """Run one regular service CLI and accept shutdown only for this launch.

    :param role: Known service role. The working directory holds private configuration.
    :param expected: Deployment fingerprint seen by the controller.
    :returns: Native service exit status.
    :raises OSError: Role ownership or startup failed.
    :raises RuntimeError: The launch files changed before startup.
    """
    root = Path.cwd().resolve()
    with hold_lock(root / (role + ".host.lock")):
        module = importlib.import_module(MODULES[role])
        config = load_deployment(root)
        if config.digest != expected:
            raise RuntimeError(f"Configuration changed while starting {role} in {root}.")
        owner = HostOwner(
            role=role,
            nonce=secrets.token_hex(16),
            pid=os.getpid(),
            parent_pid=os.getppid(),
            digest=config.digest,
        )
        record = root / (role + ".owner")
        marker = owner.locate_marker(root)
        lease = owner.locate_lock(root)
        finished = Event()

        def watch_request() -> None:
            """Signal this host only after a final check of its own Worker journal.

            :returns: None on shutdown or a matching stop request.
            """
            while not finished.wait(0.1):
                if marker.exists():
                    if role == "worker":
                        try:
                            inspect_worker(config)
                        except OSError, sqlite3.Error, RuntimeError:
                            marker.unlink(missing_ok=True)
                            continue
                    _thread.interrupt_main()
                    return

        try:
            with hold_lock(lease):
                record.write_text(owner.model_dump_json(), encoding="utf8")
                Thread(target=watch_request, daemon=True).start()
                return module.run_command(["serve", "-o", "config", role + ".json"])
        finally:
            finished.set()
            record.unlink(missing_ok=True)
            marker.unlink(missing_ok=True)
            lease.unlink(missing_ok=True)
