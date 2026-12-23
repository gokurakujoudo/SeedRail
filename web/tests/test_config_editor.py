"""Exercise the offline editor against a real Management process and Git."""

import socket
import subprocess
from contextlib import ExitStack
from pathlib import Path

import httpx
from config_examples import create_market, run_local
from rpc_examples import make_configs
from seedrail_management.identity.access_store import AccessStore, DeskIdentity, ManagementSettings
from seedrail_management.identity.account_records import AccountRecords
from service_hosts import await_condition, start_host


def test_research_portfolios(tmp_path):
    """Edit and fork as researchers without connecting to a production runtime.

    :param tmp_path: Test-owned repository and credentials.
    :returns: None.
    :raises subprocess.CalledProcessError: The real browser scenario failed.
    """
    settings = create_market(tmp_path)
    head = run_local(settings.config_repo, "rev-parse", "main")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config = ManagementSettings(
        port=port,
        database=tmp_path / "research.db",
        scheduler=make_configs(tmp_path)[2],
        git=settings,
    )
    module = "seedrail_management.management_command"
    (tmp_path / (module + ".json")).write_text(config.model_dump_json(), encoding="utf8")
    with AccessStore(config.database) as store:
        accounts = AccountRecords(store, config)
        for name in ("research", "editor", "reader"):
            accounts.set_password(name, "ResearchOnly2026", reset=False)
            accounts.replace_grants(
                DeskIdentity(
                    principal=name, rights=["config_view" if name == "reader" else "config_edit"]
                )
            )
    with ExitStack() as stack:
        start_host(stack, tmp_path, module)
        url = f"http://127.0.0.1:{port}/"
        await_condition(lambda: httpx.get(url, trust_env=False).is_success)
        subprocess.run(
            ["node", str(Path("browser/tests/browser_config.mjs").resolve()), url],
            cwd=tmp_path,
            check=True,
            timeout=150,
        )
    assert run_local(settings.config_repo, "rev-parse", "main") == head
    assert (
        run_local(settings.config_repo, "branch", "--list", "seedrail/*").count(b"seedrail/") == 1
    )
