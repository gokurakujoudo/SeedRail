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
