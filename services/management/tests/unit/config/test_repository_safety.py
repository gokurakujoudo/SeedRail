"""Protect private files, branch ownership and untrusted text boundaries."""

import subprocess

import pytest
from config_examples import PRICES, create_market, run_local
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_management.config import preview_runner
from seedrail_management.config.config_rules import check_files
from seedrail_management.config.git_repository import GitRepository
from seedrail_management.config.preview_runner import run_preview


def test_reject_unsafe_files():
    """Keep secret values, aliases, binary files and large content out of the desk.

    :returns: None.
    """
    for files in [
        {"groups/../private.lclcfg": "x"},
        {"calendars/a.lclcfg": "x"},
        {PRICES: "password: abc"},
        {PRICES: "\x00"},
        {
            PRICES: "A",
            PRICES.upper().replace("GROUPS", "groups").replace("LCLCFG", "lclcfg"): "B",
            "groups/Case.lclcfg": "x",
            "groups/case.lclcfg": "y",
        },
        {PRICES: "a" * 300000},
        {PRICES: "b" * 4200000},
    ]:
        with pytest.raises(ProtocolError):
            check_files(files)


def test_check_local_repository(tmp_path, monkeypatch):
    """Never discover a parent, execute a bad Git or overwrite a checked-out draft.

    :param tmp_path: Test-local repository.
    :param monkeypatch: Inject large process output.
    :returns: None.
    """
    settings = create_market(tmp_path)
    root = settings.config_repo
    for value in (
        None,
        settings.model_copy(update={"config_repo": tmp_path}),
        settings.model_copy(update={"executable": tmp_path}),
    ):
        with pytest.raises(ProtocolError):
            GitRepository(value)
    repo = GitRepository(settings)
    with pytest.raises(ProtocolError, match="unknown_config_commit"):
        repo.check_commit("HEAD")
    with pytest.raises(ProtocolError, match="failed"):
        repo.run_git("rev-parse", "--verify", "missing")
    run_local(root, "switch", "-c", "seedrail/market")
    with pytest.raises(ProtocolError, match="checked_out"):
        repo.move_branch("seedrail/market", repo.head, repo.head)
    (root / PRICES).write_bytes(b"A" * 270000)
    run_local(root, "commit", "-am", "oversize")
    with pytest.raises(ProtocolError, match="unsupported"):
        repo.read_files("HEAD")
    code = root / "services/management/src/seedrail_management"
    code.mkdir(parents=True)
    (code / "managed.py").write_bytes(b"")
    with pytest.raises(ProtocolError, match="unsafe"):
        GitRepository(settings)
    run_local(root, "add", ".")
    run_local(root, "commit", "-m", "source tree")
    run_local(root, "branch", "-f", "main", "HEAD")
    code.rename(root / "relocated")
    with pytest.raises(ProtocolError, match="unsafe"):
        GitRepository(settings)
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 0, b"x" * 8388609)
    )
    with pytest.raises(ProtocolError, match="large"):
        repo.run_git("status")
    with pytest.raises(ProtocolError, match="large"):
        run_preview()


def test_lose_interpreter(monkeypatch):
    """Refuse malformed previews and distinguish missing modules from timeouts.

    :param monkeypatch: Simulate deployment and host failures.
    :returns: None.
    """
    with pytest.raises(ProtocolError, match="invalid_group_preview"):
        run_preview(files={PRICES: "bad"}, base={})

    monkeypatch.setattr(subprocess, "run", expire_process)
    with pytest.raises(ProtocolError, match="timeout"):
        run_preview()
    monkeypatch.setattr(preview_runner, "find_spec", lambda name: None)
    with pytest.raises(ProtocolError, match="unavailable"):
        run_preview()


def expire_process(*args, **kwargs):
    """Exhaust the preview time budget.

    :param args: Command.
    :param kwargs: Process settings.
    :returns: Never.
    :raises subprocess.TimeoutExpired: Worker budget expired.
    """
    raise subprocess.TimeoutExpired("preview", kwargs["timeout"])
