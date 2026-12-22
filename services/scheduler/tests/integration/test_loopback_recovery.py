"""Restart an independent real Scheduler while a Worker is publishing quotes."""

import base64
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import httpx
from rpc_examples import make_configs, make_seed
from seedrail_contracts.seed_batches import encode_batch

BOOT = """import sys
sys.path.insert(0,sys.argv.pop(1))
from importlib import import_module
raise SystemExit(import_module(sys.argv.pop(1)).run_command())"""


def start_host(stack, folder, module):
    """Launch the package CLI using only the disposable module path.

    :param stack: Service shutdown scope.
    :param folder: Private inputs and runtime files.
    :param module: Dotted service entry module.
    :returns: Owned child process.
    """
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
    )
    stack.callback(child.wait, 10)
    stack.callback(child.kill)
    return child


def await_condition(probe):
    """Wait for a service operation while tolerating restarts.

    :param probe: Read-only condition.
    :returns: First matching observation.
    :raises AssertionError: Progress failed within the local test bound.
    """
    end = time.monotonic() + 35
    while time.monotonic() < end:
        try:
            if result := probe():
                return result
        except httpx.TransportError:
            pass
        time.sleep(0.1)
    raise AssertionError(f"Service did not reach {probe!r}.")


def test_restart_pricing(tmp_path):
    """Submit two days and recover results after an ungraceful Scheduler exit.

    :param tmp_path: Isolated runtime and business records.
    :returns: None.
    """
    scheduler, worker, client = make_configs(tmp_path)
    sm = "seedrail_scheduler.rpc.service_command"
    wm = "seedrail_worker.worker_commands"
    for name, settings in [(sm, scheduler), (wm, worker), ("publisher", client)]:
        (tmp_path / (name + ".json")).write_text(settings.model_dump_json(), encoding="utf8")
    command = """from pathlib import Path
import time
with open('quotes','a') as f: f.write('Q')
for i in range(300):
    if Path('release').exists(): break
    time.sleep(.1)
else: raise RuntimeError('Missing release')
print('published',flush=True)
Path('complete').touch()
"""
    with ExitStack() as stack:
        api = stack.enter_context(
            httpx.Client(
                base_url=f"http://127.0.0.1:{client.port}/v1/",
                trust_env=False,
                headers={"Authorization": "Bearer " + client.token},
            )
        )
        child = start_host(stack, tmp_path, sm)
        start_host(stack, tmp_path, wm)
        await_condition(lambda: api.get("executions/1").status_code == 404)
        for day, code in [(6, command), (9, "open('valuation','a').write('V')")]:
            batch = make_seed(tmp_path, day, code)
            (tmp_path / "seed.json").write_text(encode_batch(batch), encoding="utf8")
            subprocess.run(
                [
                    sys.executable,
                    "-IB",
                    "-c",
                    BOOT,
                    str(Path("src").absolute()),
                    "seedrail_seeder.seed_command",
                    "submit",
                    "-o",
                    "config",
                    "publisher.json",
                    "-o",
                    "file",
                    "seed.json",
                    "-o",
                    "submission",
                    f"day-{day}",
                ],
                cwd=tmp_path,
                check=True,
                timeout=20,
            )
        await_condition(lambda: (tmp_path / "quotes").exists())
        child.kill()
        child.wait(10)
        (tmp_path / "release").touch()
        await_condition(lambda: (tmp_path / "complete").exists())
        assert not (tmp_path / "valuation").exists()
        start_host(stack, tmp_path, sm)
        await_condition(lambda: api.get("executions/2").json().get("state") == "Success")
        assert api.get("executions/1").json()["state"] == "Success"
        assert api.get("seeds/day-9").json()[0]["status"] == "added"
        chunk = api.get("executions/1/logs?stream=stdout&limit=3").json()
        assert base64.b64decode(chunk["data"]) == b"pub" and chunk["next_offset"] == 3
        assert (tmp_path / "quotes").read_text() == "Q"
        assert (tmp_path / "valuation").read_text() == "V"


def test_recover_both_hosts(tmp_path):
    """Restore both databases after the Worker dies during a publication.

    :param tmp_path: Isolated service directories.
    :returns: None.
    """
    scheduler, worker, client = make_configs(tmp_path)
    sm = "seedrail_scheduler.rpc.service_command"
    wm = "seedrail_worker.worker_commands"
    for name, settings in [(sm, scheduler), (wm, worker)]:
        (tmp_path / (name + ".json")).write_text(settings.model_dump_json(), encoding="utf8")
    code = "import time;open('tickets','a').write('T');time.sleep(60)"
    with ExitStack() as stack:
        api = stack.enter_context(
            httpx.Client(
                base_url=f"http://127.0.0.1:{client.port}/v1/",
                trust_env=False,
                headers={
                    "Authorization": "Bearer " + client.token,
                    "Content-Type": "application/json",
                },
            )
        )
        scheduler_host = start_host(stack, tmp_path, sm)
        worker_host = start_host(stack, tmp_path, wm)
        await_condition(lambda: api.get("executions/1").status_code == 404)
        api.post(
            "seeds?submission_id=tickets", content=encode_batch(make_seed(tmp_path, code=code))
        ).raise_for_status()
        await_condition(
            lambda: (
                (tmp_path / "tickets").exists()
                and api.get("executions/1").json()["state"] == "Running"
            )
        )
        original = api.get("executions/1").json()["report"]
        scheduler_host.kill()
        worker_host.kill()
        scheduler_host.wait(10)
        worker_host.wait(10)
        start_host(stack, tmp_path, wm)
        start_host(stack, tmp_path, sm)
        await_condition(lambda: api.get("executions/1").json().get("state") == "Error")
        recovered = api.get("executions/1").json()["report"]
        assert recovered["reason"] == "lost" and recovered["ticket"] == original["ticket"]
        assert recovered["pid"] == original["pid"] and original["pid"]
        assert (tmp_path / "tickets").read_text() == "T"
        assert api.get("executions/2").status_code == 404
