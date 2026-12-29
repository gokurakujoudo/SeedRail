"""Start three detached services and allow only a verified maintenance shutdown."""

import json
import msvcrt
import os
import socket
import sys
import time
from contextlib import ExitStack, contextmanager
from functools import partial
from pathlib import Path
from uuid import uuid4

from rpc_examples import make_seed
from scenarios.incident_hosts import PRICE_WRITER, SCHEDULER, WORKER, prepare_hosts
from seedrail_contracts.seed_batches import encode_batch
from seedrail_management.config.config_models import ManagementSettings
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from seedrail_worker.windows_jobs import ProcessJob
from service_hosts import await_condition

BOOT = """
import runpy,sys
sys.path.insert(0,sys.argv.pop(1))
script=sys.argv.pop(1)
sys.argv[0]=script
runpy.run_path(script,run_name="__main__")
"""


def invoke_local(job, root, action, *arguments, success=True):
    """Invoke the installed command framework against one isolated deployment.

    :param job: Windows Job containing only the test-owned process tree.
    :param root: Service configuration and ownership directory.
    :param action: Requested lifecycle operation.
    :param arguments: Guard or preview arguments.
    :param success: Expected exit status.
    :returns: None.
    """
    out, err = root / "command.out", root / "command.err"
    with open(os.devnull, "rb") as source, out.open("wb") as stdout, err.open("wb") as stderr:
        handles = tuple(msvcrt.get_osfhandle(f.fileno()) for f in (source, stdout, stderr))
        for handle in handles:
            os.set_handle_inheritable(handle, True)
        process = job.start_process(
            (
                sys.executable,
                "-IB",
                "-c",
                BOOT,
                str(Path("src").absolute()),
                str(Path("tools/local_services.py").absolute()),
                action,
                "-o",
                "root",
                str(root),
                *arguments,
            ),
            Path.cwd(),
            dict(os.environ),
            handles,
        )
    try:
        deadline = time.monotonic() + 180
        while (code := process.read_exit()) is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert code is not None and (code == 0) == success, (
            action,
            code,
            out.read_bytes(),
            err.read_bytes(),
        )
    finally:
        process.close_handle()


def request_shutdown(root, role):
    """Simulate interruption after a controller has created one stop marker.

    :param root: Test deployment.
    :param role: Service to notify.
    :returns: The shutdown marker.
    """
    nonce = json.loads((root / (role + ".owner")).read_bytes())["nonce"]
    marker = root / (role + ".stop." + nonce)
    marker.touch()
    return marker


@contextmanager
def open_deployment(tmp_path):
    """Prepare one isolated deployment and contain all of its child processes.

    :param tmp_path: Unshared test service root.
    :yields: Job handle, command runner, settings and clients.
    """
    with ExitStack() as stack:
        job = ProcessJob("test-services-" + uuid4().hex)
        stack.callback(job.close_handle)
        run_local = partial(invoke_local, job)
        settings, api, control = prepare_hosts(stack, tmp_path)
        for name, role in ((SCHEDULER, "scheduler"), (WORKER, "worker")):
            (tmp_path / (name + ".json")).rename(tmp_path / (role + ".json"))
        with socket.socket() as monitor:
            monitor.bind(("127.0.0.1", 0))
            port = monitor.getsockname()[1]
            assert port not in (settings.port, settings.workers["market"].port)
        management = ManagementSettings(
            port=port,
            database=tmp_path / "monitor.sqlite",
            scheduler={"port": settings.port, "token": settings.management_token},
        )
        (tmp_path / "management.json").write_text(management.model_dump_json())
        yield job, run_local, settings, api, control, management


def test_local_services(tmp_path):
    """Reject duplicate hosts, stale windows and a shutdown while work is active.

    :param tmp_path: Unshared test service root.
    :returns: None.
    """
    with open_deployment(tmp_path) as (job, run_local, settings, api, control, management):
        port = management.port
        run_local(tmp_path, "start", "--dryrun")
        assert not management.database.exists() and not settings.database.exists()
        with socket.socket() as other:
            other.bind(("127.0.0.1", port))
            other.listen()
            run_local(tmp_path, "start", success=False)
            assert not list(tmp_path.glob("*.owner"))
        run_local(tmp_path, "start")
        assert management.database.exists() and len(list(tmp_path.glob("*.owner"))) == 3
        await_condition(lambda: control.get("maintenance").json()["workers"]["market"]["clear"])
        source = control.get("maintenance").json()["source"]
        assert (tmp_path / "scheduler.source").read_text() == source
        order = make_seed(tmp_path, code=PRICE_WRITER)
        api.post("seeds?submission_id=prices", content=encode_batch(order)).raise_for_status()
        await_condition(
            lambda: (
                (tmp_path / "starts").exists()
                and api.get("executions/1").json()["state"] == "Running"
            )
        )
        request = {"action": "pause", "source": source}
        pause = control.post("maintenance", json=request).raise_for_status().json()
        guard = ["-o", "source", source, "-o", "frame", str(pause["frame"])]
        run_local(tmp_path, "stop", *guard, success=False)
        assert api.get("executions/1").json()["state"] == "Running"
        marker = request_shutdown(tmp_path, "worker")
        await_condition(lambda: not marker.exists())
        assert (tmp_path / "worker.owner").exists()
        (tmp_path / "publish").touch()
        await_condition(lambda: control.get("maintenance").json()["drained"])
        assert api.get("executions/1").json()["state"] == "Success"
        run_local(tmp_path, "start", success=False)
        run_local(tmp_path, "stop", *guard[:-1], "1", success=False)
        config = tmp_path / "management.json"
        original = config.read_bytes()
        config.write_text(
            management.model_copy(update={"database": tmp_path / "new.sqlite"}).model_dump_json()
        )
        run_local(tmp_path, "stop", *guard, success=False)
        assert not list(tmp_path.glob("*.stop.*"))
        config.write_bytes(original)
        record = tmp_path / "worker.owner"
        metadata = record.read_bytes()
        worker = json.loads(metadata)
        worker["pid"] += 1
        record.write_text(json.dumps(worker))
        run_local(tmp_path, "stop", *guard, success=False)
        assert not list(tmp_path.glob("*.stop.*"))
        record.write_bytes(metadata)
        assert len(list(tmp_path.glob("*.owner"))) == 3
        run_local(tmp_path, "stop", *guard)
        assert not list(tmp_path.glob("*.owner"))
        run_local(tmp_path, "start")
        await_condition(lambda: control.get("maintenance").json()["drained"])
        assert control.get("maintenance").json()["frame"] == pause["frame"]
        assert (tmp_path / "starts").read_text() == "Q"
        run_local(tmp_path, "stop", *guard)
        assert not list(tmp_path.glob("*.owner"))
        await_condition(lambda: job.count_processes() == 0)


def test_local_services_replaced(tmp_path):
    """Reject new databases and ports while the original Worker is running a command.

    :param tmp_path: Two private test configurations.
    :returns: None.
    """
    other = tmp_path / "second"
    other.mkdir()
    with open_deployment(tmp_path) as (_, run_local, settings, api, control, _):
        run_local(tmp_path, "start")
        await_condition(lambda: control.get("maintenance").json()["workers"]["market"]["clear"])
        order = make_seed(tmp_path, code=PRICE_WRITER.replace("90", "240"))
        api.post("seeds?submission_id=prices", content=encode_batch(order)).raise_for_status()
        await_condition(lambda: (tmp_path / "starts").exists())
        identities = (tmp_path / "worker.owner").read_bytes()
        request_shutdown(tmp_path, "scheduler")
        await_condition(lambda: not (tmp_path / "scheduler.owner").exists())
        # An unchanged configuration does not prove the journal still belongs to this Worker.
        journal = settings.database
        archive = tmp_path / "friday.archive"
        pin = tmp_path / "scheduler.source"
        saved = pin.rename(tmp_path / "friday.source")
        run_local(tmp_path, "start", success=False)
        saved.rename(pin)
        journal.rename(archive)
        run_local(tmp_path, "start", success=False)
        assert not journal.exists() and not (tmp_path / "scheduler.owner").exists()
        with ServiceRuntime(journal):
            pass
        run_local(tmp_path, "start", success=False)
        assert not (tmp_path / "scheduler.owner").exists()
        archive.replace(journal)
        with open_deployment(other) as (_, _, replacement, *_):
            original = {path: path.read_bytes() for path in tmp_path.glob("*.json")}
            for path in other.glob("*.json"):
                (tmp_path / path.name).write_bytes(path.read_bytes())
            run_local(tmp_path, "start", success=False)
            assert not replacement.database.exists()
            assert not (tmp_path / "scheduler.owner").exists()
            assert (tmp_path / "worker.owner").read_bytes() == identities
            assert not list(tmp_path.glob("*.stop.*"))
            for path, content in original.items():
                path.write_bytes(content)
        run_local(tmp_path, "start")
        await_condition(lambda: api.get("executions/1").json()["state"] == "Running")
        (tmp_path / "publish").touch()
        await_condition(lambda: api.get("executions/1").json()["state"] == "Success")
        assert (tmp_path / "starts").read_text() == "Q"


DELAY = """
import _thread,sys,time
from pathlib import Path
sys.path[:0] = sys.argv[1:3]
from host_ownership import load_deployment, run_host
signal = _thread.interrupt_main
def delay_signal():
    Path('pending').touch()
    while not Path('release').exists():
        time.sleep(.05)
    signal()
_thread.interrupt_main = delay_signal
raise SystemExit(run_host('worker', load_deployment(Path.cwd()).digest))
"""


def test_local_services_pending(tmp_path):
    """Block every restart until the notified Worker has really exited.

    :param tmp_path: Unshared test service root.
    :returns: None.
    """
    with open_deployment(tmp_path) as (job, run_local, settings, _, _, _):
        command = (
            sys.executable,
            "-IB",
            "-c",
            DELAY,
            str(Path("tools").absolute()),
            str(Path("src").absolute()),
        )
        with (
            open(os.devnull, "rb") as source,
            (tmp_path / "delay.log").open("wb") as log,
            (tmp_path / "delay.err").open("wb") as err,
        ):
            handles = tuple(msvcrt.get_osfhandle(f.fileno()) for f in (source, log, err))
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            child = job.start_process(command, tmp_path, dict(os.environ), handles)
        try:

            def check_listener():
                """Wait for the server to finish opening its journal.

                :returns: Whether this test's Worker accepted a connection.
                """
                with socket.socket() as sock:
                    sock.settimeout(0.2)
                    return sock.connect_ex(("127.0.0.1", settings.workers["market"].port)) == 0

            await_condition(check_listener)
            marker = request_shutdown(tmp_path, "worker")
            await_condition(lambda: (tmp_path / "pending").exists())
            run_local(tmp_path, "start", success=False)
            assert not settings.database.exists() and marker.exists()
            (tmp_path / "release").touch()
            await_condition(lambda: child.read_exit() is not None)
            assert not marker.exists()
            run_local(tmp_path, "start")
            assert settings.database.exists()
        finally:
            child.close_handle()
