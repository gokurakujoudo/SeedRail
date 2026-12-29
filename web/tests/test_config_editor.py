"""Exercise the offline editor against a real Management process with no Git dependency."""

import socket
import subprocess
from contextlib import ExitStack
from pathlib import Path

import httpx
from browser_evidence import show_forms
from config_examples import make_change
from rpc_examples import make_configs
from scenarios.template_scenario import ROLLOVER
from seedrail_management.config.config_models import ConfigRequest
from seedrail_management.config.template_store import TemplateStore
from seedrail_management.identity.access_store import AccessStore, DeskIdentity, ManagementSettings
from seedrail_management.identity.account_records import AccountRecords
from service_hosts import await_condition, start_host


def test_research_portfolios(tmp_path, capsys):
    """Edit and fork as researchers without connecting to a production runtime.

    :param tmp_path: Test-owned SQLite library and credentials.
    :param capsys: Publish the browser observations after the scenario passes.
    :returns: None.
    :raises subprocess.CalledProcessError: The real browser scenario failed.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config = ManagementSettings(
        port=port,
        database=tmp_path / "research.db",
        scheduler=make_configs(tmp_path)[2],
    )
    module = "seedrail_management.management_command"
    (tmp_path / (module + ".json")).write_text(config.model_dump_json(), encoding="utf8")
    with AccessStore(config.database) as store:
        library = TemplateStore(store)
        library.apply_change("archivist", "import", ConfigRequest(**make_change(source=ROLLOVER)))
        library.apply_change(
            "research", "save_as", ConfigRequest(**make_change(branch="伦敦", source=ROLLOVER))
        )
        accounts = AccountRecords(store, config)
        for name in ("research", "editor", "reader", "archivist", "auditor"):
            accounts.set_password(name, "ResearchOnly2026", reset=False)
            accounts.replace_grants(
                DeskIdentity(
                    principal=name,
                    rights=[
                        {
                            "reader": "task_group_config_view",
                            "archivist": "task_group_config_edit",
                            "auditor": "task_group_config_approval",
                        }.get(name, "task_group_config_edit"),
                        *(
                            ["task_group_config_approval"]
                            if name in ("research", "editor", "archivist")
                            else []
                        ),
                    ],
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
            # Several authenticated tabs now exercise Monaco navigation in addition to review.
            timeout=260,
        )
    with AccessStore(config.database) as store:
        catalog = TemplateStore(store).list_versions()
        rows = catalog["versions"]
        assert [(r["branch"], r["owner"]) for r in rows] == [
            (None, "archivist"),
            (None, "editor"),
            (None, "archivist"),
            (None, "archivist"),
            ("开市准备", "archivist"),
            (None, "archivist"),
        ]
        assert [r["official"] for r in rows] == [3, 2, 1, 1, None, 1]
        assert catalog["reviews"][0]["merged"] == rows[0]["version"]
        pricing, quotes, settlement = catalog["files"]
        assert pricing["folder_id"] == ""
        (exchange,) = catalog["folders"]
        assert exchange["name"] == "交易所" and exchange["parent_id"] == ""
        assert quotes["folder_id"] == settlement["folder_id"] == exchange["folder_id"] != ""
        assert quotes["head"] == rows[3]["version"] and not quotes["active"]
        assert settlement["template"] == "settlement" and not settlement["active"]
        assert settlement["head"] == rows[5]["version"]
        assert store.db.execute("SELECT count(*) FROM requests").fetchone()[0] == 0
    show_forms(tmp_path, capsys, "draft", "formal", "trial")
