"""Recover a committed Friday order and its Monday continuation under maintenance."""

import base64
import shutil
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

import pytest
from rpc_examples import make_seed
from scenarios.incident_hosts import (
    PRICE_WRITER,
    WORKER,
    prepare_hosts,
    run_maintenance,
    start_scheduler,
    stop_host,
)
from seedrail_contracts.seed_batches import encode_batch
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from service_hosts import await_condition, start_host

CRASH = """
import os,sys
from datetime import UTC,datetime
from pathlib import Path
sys.path[:0]=sys.argv[1:3]
from rpc_examples import make_seed
from scenarios.incident_hosts import PRICE_WRITER
from seedrail_scheduler.domain.worker_events import WorkerSnapshot
from seedrail_scheduler.store.service_runtime import ServiceRuntime
engine=ServiceRuntime(Path("scheduler.sqlite"))
engine.commit_inputs(datetime.now(UTC),WorkerSnapshot("market",1,managed=True))
if sys.argv[3]=="before":
    engine._db.create_function("crash",0,lambda:os._exit(61))
    engine._db.execute("CREATE TEMP TRIGGER fail_send AFTER INSERT ON assignments BEGIN SELECT crash(); END")
engine.submit_batch("friday",make_seed(Path.cwd(),code=PRICE_WRITER))
os._exit(62)
"""


@pytest.mark.parametrize("boundary", ["before", "after"])
def test_interrupt_dispatch(tmp_path, boundary):
    """Interrupt the service transaction before publication or before delivery.

    :param tmp_path: Test-only same-path runtime and offline snapshot.
    :param boundary: Crash immediately before or after the service commit.
    :returns: None.
    """
    root = tmp_path / "deployment"
    root.mkdir()
    with ExitStack() as stack:
        config, api, control = prepare_hosts(stack, root)
        crash = subprocess.run(
            [
                sys.executable,
                "-IB",
                "-c",
                CRASH,
                str(Path("src").absolute()),
                str(Path("tests").absolute()),
                boundary,
            ],
            cwd=root,
            timeout=25,
        )
        committed = boundary == "after"
        assert crash.returncode == (62 if committed else 61)
        with ServiceRuntime(config.database) as engine:
            assert len(engine.executions) == len(engine.list_pending_dispatches()) == int(committed)
            if committed:
                assert engine.read_receipts("friday")[0]["status"] == "added"
                assert engine.list_bindings("market")[0].dispatch_seq == 1
                assert engine.make_order(engine.executions[1]).argv[-1] == PRICE_WRITER
            else:
                assert not engine.overview.history.dispatches and not engine.tasks
        assert not (root / "starts").exists()
        scheduler, status = start_scheduler(stack, root, control)
        source = status["source"]
        if not committed:
            assert api.get("seeds/friday").status_code == 404
            worker = start_host(stack, root, WORKER)
            await_condition(lambda: control.get("maintenance").json()["workers"]["market"]["clear"])
            assert api.get("executions/1").status_code == 404 and not (root / "starts").exists()
            response = api.post(
                "seeds?submission_id=friday",
                content=encode_batch(make_seed(root, code=PRICE_WRITER)),
            )
            assert response.raise_for_status().json()[0]["status"] == "added"
            (root / "publish").touch()
            await_condition(lambda: api.get("executions/1").json().get("state") == "Success")
            assert (root / "starts").read_text() == "Q"
            return
        guard = ["-o", "source", source]
        pause = run_maintenance(root, "pause", *guard)
        assert pause["paused"] and not pause["drained"]
        assert pause["bindings"][0]["execution_id"] == pause["bindings"][0]["dispatch_seq"] == 1
        guard += ["-o", "frame", str(pause["frame"])]
        monday = make_seed(root, 9, "open('starts','a').write('V')")
        request = "seeds?submission_id=monday"
        receipt = api.post(request, content=encode_batch(monday)).raise_for_status().json()
        assert receipt[0]["status"] == "added"
        worker = start_host(stack, root, WORKER)
        await_condition(
            lambda: (
                api.get("executions/1").json().get("state") == "Running"
                and (root / "starts").exists()
            )
        )
        blocked = run_maintenance(root, "wait", *guard, "-o", "timeout", "0", success=False)
        assert blocked["bindings"][0]["state"] == "Running" and not blocked["drained"]
        assert api.get("executions/2").json()["dispatch_seq"] == 0
        stop_host(scheduler)
        scheduler, status = start_scheduler(stack, root, control)
        assert status["paused"] and status["frame"] == pause["frame"]
        (root / "publish").touch()
        drained = run_maintenance(root, "wait", *guard)
        assert drained["drained"] and not drained["bindings"]
        assert (root / "starts").read_text() == "Q"
        assert api.get("executions/2").json()["state"] == "Ready"
        stop_host(worker)
        stop_host(scheduler)
        # Restore an offline copy to the same paths with the original hosts gone.
        backup = shutil.copytree(root, tmp_path / "backup")
        root.rename(tmp_path / "offline")
        shutil.copytree(backup, root)
        scheduler, status = start_scheduler(stack, root, control)
        assert status["source"] == source and status["paused"]
        assert (
            control.post(
                "maintenance", json={"source": source, "action": "resume", "frame": pause["frame"]}
            ).status_code
            == 409
        )
        worker = start_host(stack, root, WORKER)
        recovered = run_maintenance(root, "wait", *guard)
        assert (
            recovered["workers"]["market"]["store_id"] == drained["workers"]["market"]["store_id"]
        )
        assert recovered["workers"]["market"]["boot"] > drained["workers"]["market"]["boot"]
        logs = api.get("executions/1/logs?stream=stdout").raise_for_status().json()
        assert base64.b64decode(logs["data"]).strip() == b"published"
        assert api.post(request, content=encode_batch(monday)).json() == receipt
        assert api.get("executions/2").json()["dispatch_seq"] == 0
        assert not run_maintenance(root, "resume", *guard)["paused"]
        await_condition(lambda: api.get("executions/2").json()["state"] == "Success")
        assert (root / "starts").read_text() == "QV" and api.get("executions/3").status_code == 404
        stop_host(worker)
        stop_host(scheduler)
    with ServiceRuntime(config.database) as engine:
        assert [r.dispatch_seq for r in engine.executions.values()] == [1, 1]
        assert engine.executions[2].inputs[0].execution_id == 1
        assert set(engine.overview.history.dispatches) == {1, 2}
        assert (
            engine.overview.history.dispatches[1].frame
            < pause["frame"]
            < engine.overview.history.dispatches[2].frame
        )
