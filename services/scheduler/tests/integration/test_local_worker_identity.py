"""Check the local Worker's journal before starting a saved deployment."""

import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from shutil import copyfile

import pytest
from seedrail_contracts.rpc_messages import WorkerSettings
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.execution_store import write_store
from seedrail_worker.local_worker import LocalWorker
from seedrail_worker.rpc.delivery_store import DeliveryStore
from service_hosts import await_condition
from test_local_services import open_deployment


def test_local_worker_identity(tmp_path: Path) -> None:
    """Reject a missing, replaced or older Worker database before any service starts.

    :param tmp_path: Private host directory with test-owned journals and ports.
    :returns: None after the original Worker reconnects with its next boot number.
    """
    with open_deployment(tmp_path) as (_, run_local, settings, _, control, management):
        worker = WorkerSettings.model_validate_json((tmp_path / "worker.json").read_bytes())
        database = worker.root / "worker.sqlite"
        older = tmp_path / "older.sqlite"
        with LocalWorker(worker.root, worker.name, worker.capacity) as host:
            DeliveryStore(host, worker)
        copyfile(database, older)
        with (
            LocalWorker(worker.root, worker.name, worker.capacity) as host,
            ServiceRuntime(settings.database) as engine,
        ):
            original = DeliveryStore(host, worker)
            engine.register_store(original.read_inventory("")[0])
            (tmp_path / "scheduler.source").write_text(engine.source, encoding="ascii")

        saved = database.rename(tmp_path / "original.sqlite")
        run_local(tmp_path, "start", success=False)
        assert not database.exists() and not list(tmp_path.glob("*.owner"))
        copyfile(saved, database)
        with write_store(worker.root) as db:
            db.execute("UPDATE identity_store SET store_id=lower(hex(randomblob(16)))")
        for substitute in ("other", "older"):
            if substitute == "older":
                older.rename(database)
            before = database.read_bytes()
            run_local(tmp_path, "start", success=False)
            assert database.read_bytes() == before
            assert not management.database.exists() and not list(tmp_path.glob("*.owner"))
            database.rename(tmp_path / (substitute + ".rejected"))

        saved.rename(database)
        # Leave dirty pages on disk as a terminated Worker can do during a write.
        subprocess.run(
            [
                sys.executable,
                "-IB",
                "-c",
                """import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("PRAGMA cache_size=1")
db.execute("BEGIN IMMEDIATE")
db.execute("UPDATE identity_store SET boot = boot + 100")
db.execute("CREATE TABLE uncommitted AS SELECT randomblob(1024*1024) AS chunk")
os._exit(0)
""",
                str(database),
            ],
            check=True,
        )
        with (
            closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as probe,
            pytest.raises(sqlite3.OperationalError) as pending,
        ):
            probe.execute("SELECT boot FROM identity_store").fetchone()
        assert pending.value.sqlite_errorcode == sqlite3.SQLITE_READONLY_ROLLBACK
        run_local(tmp_path, "start")
        await_condition(lambda: control.get("maintenance").json()["workers"][worker.name]["clear"])
        live = control.get("maintenance").json()["workers"][worker.name]
        assert live["store_id"] == original.identity and live["boot"] == original.boot + 1
