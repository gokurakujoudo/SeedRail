"""Verify personal issuance and the independent Management host."""

import asyncio
import re

import uvicorn
from rpc_examples import make_configs
from seedrail_management.identity.access_store import AccessStore, ManagementSettings
from seedrail_management.management_command import run_command


def test_serve_management(tmp_path, monkeypatch, capsys):
    """Preview and start the desk with a rotated credential.

    :param tmp_path: Private service root.
    :param monkeypatch: Restrict the server lifetime.
    :param capsys: Capture issuance only inside the test.
    :returns: None.
    """
    scheduler, _, _ = make_configs(tmp_path)
    config = ManagementSettings.model_validate(
        dict(
            port=8877,
            database=tmp_path / "desk.db",
            scheduler=dict(port=scheduler.port, token=scheduler.management_token),
        )
    )
    file = tmp_path / "desk.json"
    file.write_text(config.model_dump_json(), encoding="utf8")
    args = ["-o", "config", str(file)]
    access = ["access", *args, "-o", "principal", "alice", "-o", "rights"]
    assert run_command([*access, "view", "--dryrun"]) == 0
    assert run_command(["serve", *args, "--dryrun"]) == 0
    assert not config.database.exists()
    assert run_command([*access, "view,operate"]) == 0
    output = capsys.readouterr().out
    token = re.search(r"[\w-]{43}", output)
    assert token
    with AccessStore(config.database) as db:
        assert db.check_identity("Bearer " + token[0]).principal == "alice"
        assert token[0] not in str(list(db.db.iterdump()))
    assert run_command([*access, "revoke"]) == 0

    async def start_server(self):
        """Run one bounded synchronization cycle.

        :param self: Local server.
        :returns: None.
        """
        self.started = True
        await asyncio.sleep(0.08)

    monkeypatch.setattr(uvicorn.Server, "serve", start_server)
    assert run_command(["serve", *args]) == 0


def test_administer_user(tmp_path, monkeypatch, capsys):
    """Grant browser-only access and preserve the machine credential.

    :param tmp_path: Private desk.
    :param monkeypatch: Supply input through the no-echo prompt.
    :param capsys: Inspect terminal output for leaked secrets.
    :returns: None.
    """
    from seedrail_management import management_command

    scheduler, _, _ = make_configs(tmp_path)
    file = tmp_path / "monitor.json"
    config = ManagementSettings(
        port=8877,
        database=tmp_path / "users.sqlite",
        scheduler=dict(port=scheduler.port, token=scheduler.management_token),
    )
    file.write_text(config.model_dump_json(), encoding="utf8")
    base = ["account", "-o", "config", str(file), "-o", "principal", "alice", "-o", "action"]
    assert run_command([*base, "grant"]) != 0
    assert run_command([*base, "password", "--dryrun"]) == 0 and not config.database.exists()
    password = "Private price check"
    entries = iter([password, "wrong", password, password])
    monkeypatch.setattr(management_command, "getpass", lambda _: next(entries))
    assert run_command([*base, "password"]) != 0
    assert run_command([*base, "password"]) == 0
    assert run_command([*base, "grant", "-o", "rights", "view,logs"]) == 0
    assert run_command([*base, "disable"]) == 0
    assert run_command([*base, "enable"]) == 0
    assert password not in capsys.readouterr().out


def test_static_monitor(tmp_path, monkeypatch):
    """Serve the packaged app without caching private responses.

    :param tmp_path: Disposable static files.
    :param monkeypatch: Resolve an isolated package.
    :returns: None.
    """
    from management_examples import open_monitor
    from rpc_scenarios import run_scenario
    from seedrail_management.monitor import management_service

    async def read_monitor(wire, engine, host):
        """Read the static shell without a bearer header.

        :param wire: Private hosts.
        :param engine: Pricing journal.
        :param host: Active Worker.
        :returns: None.
        """
        monkeypatch.setattr(management_service, "__file__", str(tmp_path / "monitor" / "app.py"))
        site = tmp_path / "web_static"
        site.mkdir()
        (site / "index.html").write_text("Holdings", encoding="utf8")
        async with open_monitor(wire) as desk:
            result = await desk.get("http://monitor/")
            assert result.text == "Holdings" and result.headers["cache-control"] == "no-store"

    asyncio.run(run_scenario(tmp_path, read_monitor))
