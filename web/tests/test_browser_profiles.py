"""Exercise account boundaries in real tabs and independent browser profiles."""

import base64
import os
import socket
import subprocess
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

import httpx
from config_examples import make_change
from rpc_examples import make_configs, make_seed
from seedrail_management.config.config_models import ConfigRequest
from seedrail_management.config.template_store import TemplateStore
from seedrail_management.identity.access_store import AccessStore, DeskIdentity, ManagementSettings
from seedrail_management.identity.account_records import AccountRecords
from seedrail_scheduler.domain.execution_records import (
    ExecutionFinished,
    ExecutionStarted,
    WorkerSnapshot,
)
from seedrail_scheduler.store.service_runtime import ServiceRuntime
from service_hosts import await_condition, start_host


def grant_portfolios(store, accounts):
    """Give the settlement desk inherited execution and one direct viewing grant.

    :param store: Empty private Management database.
    :param accounts: Test-owned account records.
    :returns: None.
    """
    library = TemplateStore(store)

    def add_folder(name, parent=""):
        """Create a real directory with an opaque identifier.

        :param name: Display name.
        :param parent: Current parent folder.
        :returns: Identifier assigned by Management.
        """
        request = ConfigRequest(**make_change("", name=name, parent_id=parent))
        return library.apply_change("editor", "create_folder", request)["folder_id"]

    funds = add_folder("基金")
    uk = add_folder("UK", funds)
    add_folder("US", funds)
    accounts.set_password("admin", "ReconcileDaily28admin")
    accounts.set_password("settlement", "DailySettlement28")
    accounts.replace_grants(
        DeskIdentity(
            principal="settlement", rights=[], folders={funds: ["task_execute"], uk: ["task_view"]}
        )
    )


def test_browser_profiles(tmp_path, capsys):
    """Isolate a pricing operator, a reviewer and another browser's login.

    :param tmp_path: Test-owned server configs, journals and browser storage.
    :param capsys: Export only the cropped grant review for this test.
    :returns: None.
    :raises subprocess.CalledProcessError: A tab displayed stale or unauthorized data.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        scheduler, _, client = make_configs(tmp_path)
        settings = ManagementSettings(
            port=probe.getsockname()[1],
            database=tmp_path / "audit.sqlite",
            scheduler=client.model_copy(update={"token": scheduler.management_token}),
        )
    with ServiceRuntime(scheduler.database) as engine:
        engine.commit_inputs(datetime.now(UTC), WorkerSnapshot("market", 1))
        engine.submit_batch("quotes", make_seed(tmp_path))
        engine.commit_inputs(
            datetime.now(UTC), ExecutionStarted(1), ExecutionFinished(1, exit_code=2)
        )
    with AccessStore(settings.database) as store:
        accounts = AccountRecords(store, settings)
        grant_portfolios(store, accounts)
        for name in ("alice", "bob"):
            accounts.set_password(name, "ReconcileDaily28" + name, reset=False)
            accounts.replace_grants(
                DeskIdentity(principal=name, rights=["one_off_task_execute", "task_execute"])
            )
    with ExitStack() as stack:
        for module, config in [
            ("seedrail_scheduler.rpc.service_command", scheduler),
            ("seedrail_management.management_command", settings),
        ]:
            (tmp_path / (module + ".json")).write_text(config.model_dump_json(), encoding="utf8")
            start_host(stack, tmp_path, module)
        url = f"http://127.0.0.1:{settings.port}/"
        with httpx.Client(trust_env=False) as client:
            await_condition(lambda: client.get(url).is_success)
        subprocess.run(
            ["node", str(Path("browser/tests/browser_profiles.mjs").resolve()), url],
            cwd=tmp_path,
            check=True,
            timeout=90,
        )
    if os.environ.get("SEEDRAIL_GRID_SCREENSHOTS") == "1":
        with capsys.disabled():
            for name in ("grants", "narrow"):
                data = (tmp_path / f"{name}.png").read_bytes()
                print("Account PNG", name, base64.b64encode(data).decode("ascii"), flush=True)
