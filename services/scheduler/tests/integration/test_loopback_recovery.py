"""Restart an independent real Scheduler while a Worker is publishing quotes."""

import base64
import subprocess
import sys
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from rpc_examples import make_configs, make_seed
from seedrail_contracts.seed_batches import encode_batch
from service_hosts import BOOT, await_condition, start_host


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


@pytest.mark.parametrize("retry", [False, True])
def test_recover_both_hosts(tmp_path, retry):
    """Recover a killed Worker with a restarted or continuously running Scheduler.

    :param tmp_path: Isolated service directories.
    :param retry: Keep the Scheduler up and allow one retry of an idempotent read.
    :returns: None.
    """
    scheduler, worker, client = make_configs(tmp_path)
    sm = "seedrail_scheduler.rpc.service_command"
    wm = "seedrail_worker.worker_commands"
    for name, settings in [(sm, scheduler), (wm, worker)]:
        (tmp_path / (name + ".json")).write_text(settings.model_dump_json(), encoding="utf8")
    code = """import time
from pathlib import Path
path = Path('tickets')
with path.open('a') as stream:
    stream.write('T')
if path.read_text() == 'T':
    time.sleep(60)
else:
    print('received the replacement quote', flush=True)
"""
    batch = make_seed(tmp_path, code=code)
    if retry:
        batch = replace(batch, tasks=(replace(batch.tasks[0], retries=1),))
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
        api.post("seeds?submission_id=tickets", content=encode_batch(batch)).raise_for_status()
        await_condition(
            lambda: (
                (tmp_path / "tickets").exists()
                and api.get("executions/1").json()["state"] == "Running"
            )
        )
        original = api.get("executions/1").json()["report"]
        if not retry:
            scheduler_host.kill()
            scheduler_host.wait(10)
        worker_host.kill()
        worker_host.wait(10)
        if retry:
            assert api.get("executions/1").json()["state"] == "Running"
            assert api.get("executions/2").status_code == 404
        start_host(stack, tmp_path, wm)
        if not retry:
            start_host(stack, tmp_path, sm)
        await_condition(lambda: api.get("executions/1").json().get("state") == "Error")
        recovered = api.get("executions/1").json()["report"]
        assert recovered["reason"] == "lost" and recovered["ticket"] == original["ticket"]
        assert recovered["pid"] == original["pid"] and original["pid"]
        if retry:
            await_condition(lambda: api.get("executions/2").json().get("state") == "Success")
            assert api.get("executions/1").json()["instance_state"] == "Success"
            assert api.get("executions/2").json()["report"]["ticket"] != original["ticket"]
            assert api.get("executions/3").status_code == 404
            assert (tmp_path / "tickets").read_text() == "TT"
            chunk = api.get("executions/2/logs?stream=stdout").json()
            assert base64.b64decode(chunk["data"]).strip() == b"received the replacement quote"
        else:
            assert (tmp_path / "tickets").read_text() == "T"
            assert api.get("executions/2").status_code == 404
