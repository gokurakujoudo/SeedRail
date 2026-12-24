"""Review a ten-day journal from the installed monitor after Scheduler recovery."""

import socket
import subprocess
from contextlib import ExitStack
from pathlib import Path

import httpx
from rpc_examples import make_configs
from scenarios.historical_close import replay_close
from seedrail_management.identity.access_store import AccessStore, DeskIdentity, ManagementSettings
from seedrail_management.identity.account_records import AccountRecords
from service_hosts import await_condition, start_host


def test_browse_history(tmp_path):
    """Open actual persisted cross-day dispatches in both Grid modes.

    :param tmp_path: Test-owned Windows workspace with an isolated runtime.
    :returns: None.
    :raises AssertionError: Either local endpoint failed to start.
    :raises subprocess.CalledProcessError: Browser observations differ from the replay.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        scheduler, _, client = make_configs(tmp_path)
    replay_close(scheduler.database)
    desk = ManagementSettings(
        port=port,
        database=tmp_path / "audit.sqlite",
        scheduler=client.model_copy(update={"token": scheduler.management_token}),
    )
    with AccessStore(desk.database) as store:
        accounts = AccountRecords(store, desk)
        accounts.set_password("observer", "ReviewSettlement29", reset=False)
        accounts.replace_grants(DeskIdentity(principal="observer", rights=["audit"]))
    with ExitStack() as stack:
        for name, config in [
            ("seedrail_scheduler.rpc.service_command", scheduler),
            ("seedrail_management.management_command", desk),
        ]:
            (tmp_path / (name + ".json")).write_text(config.model_dump_json(), encoding="utf8")
            start_host(stack, tmp_path, name)
        url = f"http://127.0.0.1:{port}/"
        with httpx.Client(trust_env=False) as http:
            await_condition(lambda: http.get(url).is_success)
            await_condition(
                lambda: (
                    http.get(
                        f"http://127.0.0.1:{scheduler.port}/v1/executions/1",
                        headers={"Authorization": "Bearer " + scheduler.token},
                    ).is_success
                )
            )
        subprocess.run(
            ["node", str(Path("browser/tests/browser_grid.mjs").resolve()), url],
            cwd=tmp_path,
            check=True,
            timeout=80,
        )
