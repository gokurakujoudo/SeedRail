"""Exercise the compiled monitor against three independent local services."""

import os
import socket
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

import httpx
from browser_evidence import show_forms
from rpc_examples import make_configs, make_seed
from scenarios.template_scenario import PRICING
from seedrail_contracts.seed_batches import encode_batch
from seedrail_management.config.config_models import ConfigRequest
from seedrail_management.config.template_store import TemplateStore
from seedrail_management.identity.access_store import AccessStore, DeskIdentity, ManagementSettings
from seedrail_management.identity.account_records import AccountRecords
from service_hosts import await_condition, start_host


def test_reconcile_holdings(tmp_path, capsys):
    """Restart both writers between initial release and deliberate rerun.

    :param tmp_path: Temporary settings, browser data, and command output.
    :param capsys: Publish the browser observations after the scenario passes.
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
    with AccessStore(config.database) as store:
        source = PRICING.replace("seeder.initial_state", "tasks.prices.initial_state")
        source += 'seeder.initial_state: "Initialized" if as_of_date == parse_ymd("20260206") else "Paused"\n'
        TemplateStore(store).apply_change(
            "alice",
            "import",
            ConfigRequest(template="pricing", source=source, request_id="seed-market"),
        )
        accounts = AccountRecords(store, config)
        accounts.set_password("alice", "FirstHoldings27")
        accounts.replace_grants(
            DeskIdentity(
                principal="alice",
                rights=frozenset(
                    {"one_off_task_execute", "task_execute", "audit", "task_group_config_approval"}
                ),
            )
        )
    url = f"http://127.0.0.1:{port}/"
    base = f"http://127.0.0.1:{scheduler.port}/v1/"
    headers = {"Authorization": "Bearer " + scheduler.token}
    with ExitStack() as stack:
        start_host(stack, tmp_path, wm)
        http = stack.enter_context(httpx.Client(trust_env=False))
        for stage, expected in [("preview", "A"), ("rerun", "AA")]:
            scheduler_host = start_host(stack, tmp_path, sm)
            desk = start_host(stack, tmp_path, mm)
            await_condition(lambda: http.get(url).is_success)
            await_condition(
                lambda: http.get(base + "executions/1", headers=headers).status_code in (200, 404)
            )
            if stage == "preview":
                http.post(
                    base + "seeds?submission_id=monday",
                    headers=headers,
                    content=encode_batch(make_seed(tmp_path, 9)),
                ).raise_for_status()
            script = Path("browser/tests/browser_monitor.mjs").resolve()
            subprocess.run(
                ["node", str(script), url, sys.executable, str(tmp_path), stage],
                check=True,
                timeout=150,
                cwd=tmp_path,
                env={**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(tmp_path)},
            )
            assert (tmp_path / "holdings").read_text() == expected
            for host in (desk, scheduler_host):
                host.kill()
                host.wait(10)
    show_forms(tmp_path, capsys, "range")
