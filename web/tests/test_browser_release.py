"""Check a Friday fund publication review against the real Management service."""

import socket
import subprocess
from contextlib import ExitStack
from pathlib import Path

import httpx
import pytest
from browser_evidence import show_forms
from config_examples import make_change
from rpc_examples import make_configs
from seedrail_management.config.config_models import ConfigRequest
from seedrail_management.config.template_store import TemplateStore
from seedrail_management.identity.access_store import AccessStore, DeskIdentity, ManagementSettings
from seedrail_management.identity.account_records import AccountRecords
from seedrail_management.reviews.review_details import describe_review
from service_hosts import await_condition, start_host


def test_browser_release(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Compare the same check in an editor, a formal review and a narrow viewport.

    :param tmp_path: Private service files, proposal store and browser observations.
    :param capsys: Publish the two layouts after all checks pass.
    :returns: None.
    :raises AssertionError: Trial inputs changed the proposal or triggered a command.
    :raises OSError: The fixture or local service could not be opened.
    :raises subprocess.CalledProcessError: The browser rejected the comparison.
    :raises subprocess.TimeoutExpired: The browser did not finish in time.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        settings = ManagementSettings(
            port=probe.getsockname()[1],
            database=tmp_path / "fund.db",
            scheduler=make_configs(tmp_path)[2],
        )
    module = "seedrail_management.management_command"
    (tmp_path / (module + ".json")).write_text(settings.model_dump_json(), encoding="utf8")
    source = Path("tests/scenarios/fund_nav.lclcfg").read_text(encoding="utf8")
    candidate = source.replace("tasks.check_limits.expected_exit_codes: [0]\n", "").replace(
        "tasks.check_limits(required=status.Success)", "tasks.check_limits"
    )
    with AccessStore(settings.database) as store:
        library = TemplateStore(store)
        main = ConfigRequest(**make_change("fund_nav", source=source))
        branch = ConfigRequest(**make_change("fund_nav", branch="核对条件", source=candidate))
        library.apply_change("archive", "import", main)
        library.apply_change("research", "save_as", branch)
        accounts = AccountRecords(store, settings)
        accounts.set_password("research", "ResearchOnly2026", reset=False)
        accounts.replace_grants(
            DeskIdentity(principal="research", rights=["task_group_config_edit"])
        )
    with ExitStack() as stack:
        start_host(stack, tmp_path, module)
        url = f"http://127.0.0.1:{settings.port}/"
        client = stack.enter_context(httpx.Client(trust_env=False))
        await_condition(lambda: client.get(url).is_success)
        subprocess.run(
            ["node", str(Path("browser/tests/browser_release.mjs").resolve()), url],
            cwd=tmp_path,
            check=True,
            timeout=110,
        )
    with AccessStore(settings.database) as store:
        review = describe_review(store.db, 1)
        assert review["state"] == "open" and review["approvals"] == []
        assert review["revision"] == 1 and review["checks"] == "passed"
        assert "needs_votes" in review["blockers"]
        (check,) = review["rounds"][0]["checks"]
        assert check["status"] == "passed" and check["attempt"] == 1
        assert store.db.execute("SELECT count(*) FROM requests").fetchone()[0] == 0
    show_forms(tmp_path, capsys, "release", "release-narrow")
