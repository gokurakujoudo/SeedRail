"""Check both directions of loopback routing without exposing private configuration."""

import json

import pytest
from rpc_examples import make_configs
from seedrail_scheduler.rpc.service_command import run_command


@pytest.fixture
def inspect_files(tmp_path, monkeypatch, capsys):
    """Compare independent role files with private credentials through the real CLI.

    :param tmp_path: Isolated settings directory.
    :param monkeypatch: Restrict relative file names to the temporary directory.
    :param capsys: Capture public output and the diagnostic message.
    :returns: A test helper for edits to the saved settings.
    """
    monkeypatch.chdir(tmp_path)
    scheduler, worker, _ = make_configs(tmp_path)
    files = {
        "scheduler": scheduler.model_dump(mode="json", exclude={"silence"}),
        "worker": worker.model_dump(mode="json", exclude={"interval"}),
        "management": {"scheduler": {"port": scheduler.port, "token": scheduler.management_token}},
    }
    files["scheduler"]["port"] = files["worker"]["scheduler_port"] = 8400
    files["management"]["scheduler"]["port"] = 8400
    files["scheduler"]["workers"]["market"]["port"] = files["worker"]["port"] = 8401
    files["scheduler"]["workers"]["other"] = {"port": 9999, "token": "additional-secret-key"}

    def compare_files(finding, **edits):
        """Apply independent edits and check status, disclosure and file preservation.

        :param finding: Expected comparison result.
        :param edits: Partial overrides for each role.
        :returns: Public evidence by role and field.
        """
        args = ["inspect", "-o", "mode", "settings"]
        before = {}
        for name, fields in files.items():
            path = tmp_path / name
            raw = json.dumps(fields | edits.get(name, {})).encode()
            before[path] = raw
            path.write_bytes(raw)
            args.extend(["-o", name, name])
        assert (run_command(args) == 0) == (finding == "consistent_files")
        output = capsys.readouterr()
        for secret in (
            scheduler.token,
            worker.token,
            scheduler.management_token,
            "additional-secret-key",
        ):
            assert secret not in str(output)
        assert all(path.read_bytes() == raw for path, raw in before.items())
        result = json.loads(output.out)
        assert result["finding"] == finding
        assert all(row["observed"] is None for row in result["files"])
        return {(row["service"], row["field"]): row for row in result["files"]}

    return compare_files


def test_return_address(inspect_files):
    """A matching Scheduler port cannot establish the Worker's identity or return address.

    :param inspect_files: Compare role files in an isolated working directory.
    :returns: None.
    """
    renamed = inspect_files("conflict", worker={"name": "market2"})
    assert renamed["worker", "name"]["saved"] == "market2"
    assert renamed["scheduler", "workers"]["saved"] == ["market", "other"]
    assert renamed["scheduler", "workers[name].port"]["origin"] == "unknown"
    moved = inspect_files("conflict", worker={"port": 8409})
    assert moved["worker", "port"]["saved"] == 8409
    assert moved["scheduler", "workers[name].port"]["saved"] == 8401
    assert (
        inspect_files("conflict", scheduler={"workers": {}})["scheduler", "workers"]["saved"] == []
    )
    check = inspect_files("conflict", worker={"scheduler_port": 8409, "interval": False})
    assert check["worker", "interval"]["origin"] == "unknown"
    shared = inspect_files(
        "conflict", worker={"port": 8400}, scheduler={"workers": {"market": {"port": 8400}}}
    )
    assert shared["scheduler", "workers[name].port"]["saved"] == 8400


def test_heartbeat_defaults(inspect_files):
    """Distinguish omitted heartbeat settings, explicit values and malformed fields.

    :param inspect_files: Compare role files in an isolated working directory.
    :returns: None.
    """
    fields = inspect_files("consistent_files")
    for field, default in ((("scheduler", "silence"), 15), (("worker", "interval"), 5)):
        assert fields[field]["origin"] == "default"
        assert fields[field]["default"] == default
        assert fields[field]["saved"] is None
    changed = inspect_files("consistent_files", scheduler={"silence": 15}, worker={"interval": 2.5})
    assert changed["scheduler", "silence"]["origin"] == "file"
    assert changed["scheduler", "silence"]["saved"] == 15
    assert changed["worker", "interval"]["saved"] == 2.5
    assert changed["worker", "interval"]["origin"] == "file"
    for edits in (
        {"worker": {"name": ""}},
        {"worker": {"interval": None}},
        {"scheduler": {"silence": 0}},
        {"scheduler": {"workers": {"market": {"port": "additional-secret-key"}}}},
        {"management": {"scheduler": None}},
    ):
        fields = inspect_files("unknown", **edits)
        assert any(row["origin"] == "unknown" for row in fields.values())


def test_missing_role(tmp_path, capsys, monkeypatch):
    """Do not infer defaults for a missing or unreadable Worker file.

    :param tmp_path: Isolated folder for an incomplete JSON file.
    :param capsys: Check diagnostics for exposure of raw inputs.
    :param monkeypatch: Limit the CLI to test data.
    :returns: None.
    """
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "worker"
    for content in (None, '{"token":"additional-secret-key"'):
        if content:
            path.write_text(content)
        assert run_command(["inspect", "-o", "mode", "settings", "-o", "worker", "worker"]) != 0
        output = capsys.readouterr()
        report = json.loads(output.out)
        assert report["finding"] == "unknown"
        assert all(row["origin"] == "unknown" for row in report["files"])
        assert "additional-secret-key" not in str(output)
        assert path.exists() == bool(content)
