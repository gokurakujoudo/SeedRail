"""Publish a one-off holdings check through independent Windows services."""

import base64
import socket
import sqlite3
import sys
from contextlib import ExitStack, closing

import httpx
from management_examples import issue_header
from rpc_examples import make_configs
from seedrail_management.identity.access_store import AccessStore, ManagementSettings
from service_hosts import await_condition, start_host


def read_stream(client, eid, stream):
    """Reassemble raw bytes across a Chinese character boundary.

    :param client: Signed-in operator.
    :param eid: Execution number.
    :param stream: Output channel name.
    :returns: Final UTF-8 text.
    :raises AssertionError: Stream does not finish as expected.
    """
    data = bytearray()
    for _ in range(50):
        chunk = (
            client.get(
                f"executions/{eid}/logs", params=dict(stream=stream, limit=2, offset=len(data))
            )
            .raise_for_status()
            .json()
        )
        data.extend(base64.b64decode(chunk["data"]))
        assert len(data) == chunk["next_offset"]
        if chunk["ended"]:
            assert chunk["complete"]
            return data.decode()
    raise AssertionError(f"Missing end of {stream} for execution {eid}.")


def test_operate_holdings(tmp_path):
    """Rotate tokens and restart Management between two intentional business runs.

    :param tmp_path: Disposable service settings, journals and output.
    :returns: None.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        scheduler, worker, client = make_configs(tmp_path)
    sm = "seedrail_scheduler.rpc.service_command"
    wm = "seedrail_worker.worker_commands"
    mm = "seedrail_management.management_command"
    config = ManagementSettings(
        port=port,
        database=tmp_path / "desk.sqlite",
        scheduler=client.model_copy(update={"token": scheduler.management_token}),
    )
    for module, settings in [(sm, scheduler), (wm, worker), (mm, config)]:
        (tmp_path / (module + ".json")).write_text(settings.model_dump_json(), encoding="utf8")
    rights = ["view", "logs", "temporary", "operate", "rerun", "audit"]
    with AccessStore(config.database) as store:
        headers = issue_header(store, "operator", rights)
    with ExitStack() as stack:
        scheduler_host = start_host(stack, tmp_path, sm)
        start_host(stack, tmp_path, wm)
        service = start_host(stack, tmp_path, mm)
        api = stack.enter_context(
            httpx.Client(
                base_url=f"http://127.0.0.1:{port}/v1/", headers=headers, timeout=8, trust_env=False
            )
        )
        await_condition(lambda: api.get("workers").is_success)
        code = """import sys
open('holdings','a').write('A')
sys.stdout.buffer.write('组合核对'.encode())
sys.stderr.buffer.write('差异'.encode())"""
        task = dict(
            as_of_date="2026-02-06",
            argv=[sys.executable, "-IB", "-c", code],
            cwd=str(tmp_path),
            initial_state="Paused",
            expected_exit_codes=[0],
        )
        preview = api.post("temporary-tasks/preview", json=task).raise_for_status().json()
        assert api.get("instances").json()["total"] == 0
        confirm = dict(request_id="friday", preview_id=preview["preview_id"])
        row = api.post("temporary-tasks", json=confirm).raise_for_status().json()
        assert row["state"] == "Paused" and not (tmp_path / "holdings").exists()
        action = dict(key=row["key"], expected_version=0, action="resume", request_id="release")
        assert api.post("operations", json=action).json()["execution_id"] == 1
        await_condition(lambda: api.get("executions/1").json().get("state") == "Success")
        assert read_stream(api, 1, "stdout") == "组合核对"
        assert read_stream(api, 1, "stderr") == "差异"
        service.kill()
        service.wait(10)
        with AccessStore(config.database) as store:
            api.headers.update(issue_header(store, "operator", rights))
        start_host(stack, tmp_path, mm)
        await_condition(lambda: api.get("operations/release").is_success)
        assert api.post("temporary-tasks", json=confirm).json()["execution_id"] == 1
        action.update(action="force_rerun", request_id="correction")
        assert api.post("operations", json=action).json()["execution_id"] == 2
        await_condition(lambda: api.get("executions/2").json()["state"] == "Success")
        with closing(sqlite3.connect(scheduler.database)) as witness:
            query = "SELECT count(*) FROM hook_events"
            events = witness.execute(query).fetchone()[0]
            assert events > 0
            scheduler_host.kill()
            scheduler_host.wait(10)
            start_host(stack, tmp_path, sm)
            await_condition(lambda: api.get("operations/correction").is_success)
            receipt = api.get("operations/correction").json()
            assert receipt["execution_id"] == 2 and receipt["execution"]["state"] == "Success"
            assert api.get("instances/detail", params=row["key"]).json()["owner"] == "operator"
            assert api.post("operations", json=action).json()["execution_id"] == 2
            assert witness.execute(query).fetchone()[0] == events
        assert (tmp_path / "holdings").read_text() == "AA"
        assert len(api.get("executions", params=row["key"]).json()["items"]) == 2
        audit = api.get("audit?execution_id=2")
        assert "correction" in audit.text and "组合核对" not in audit.text
