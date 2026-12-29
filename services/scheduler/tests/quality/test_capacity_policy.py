"""Exercise the optional load suite without starting any benchmark or business process."""

import os
import subprocess
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
import run_tests
from capacity import capacity_workspace


def test_routine_suites(tmp_path: Path) -> None:
    """Keep portfolio load measurements out of development and incident checks.

    :param tmp_path: Private workspace for inspection of the runner's arguments.
    :returns: None after checking the collected targets without invoking pytest.
    """
    assert run_tests.SUITES == ("unit", "integration", "quality", "web")
    assert not list(Path("tests/integration").glob("test_*_capacity.py"))
    assert all(Path(name).is_file() for name in capacity_workspace.VIEW_CASES)
    with patch.object(run_tests, "prepare_workspace"), patch.object(run_tests, "run_module") as run:
        for suite in ("integration", "recovery"):
            run_tests.run_checks(tmp_path, suite, False, "portfolio", "")
            assert all("capacity" not in arg for arg in run.call_args.args[2:])


def test_capacity_selection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject archived and feature sources even when the calling directory is main.

    :param tmp_path: Disposable Git metadata and empty application directories.
    :param monkeypatch: Keep the Git fixture independent of the caller's checkout.
    :returns: None after checking that only an explicit main request stages any work.
    """
    repo = tmp_path / "main"
    service = repo / "services" / "scheduler"
    service.mkdir(parents=True)
    other = repo / "copy" / "services" / "scheduler"
    other.mkdir(parents=True)
    for key in tuple(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.chdir(repo)
    subprocess.run(["git", "init", "-q", "-b", "main"], check=True)
    stage, launch = Mock(), Mock()
    with pytest.raises(RuntimeError, match="main"):
        capacity_workspace.run_capacity(tmp_path, other, "views", launch, stage)
    stage.assert_not_called()
    launch.assert_not_called()
    capacity_workspace.run_capacity(tmp_path, service, "views", launch, stage)
    stage.assert_called_once_with(tmp_path / "views", False)
    assert launch.call_args.args[-2:] == capacity_workspace.VIEW_CASES
    feature = tmp_path / "feature"
    fork = feature / "services" / "scheduler"
    fork.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "feature/main", str(feature)], check=True)
    monkeypatch.setenv("GIT_DIR", str(repo / ".git"))
    for group in ("", "smoke", "rates", "views"):
        with pytest.raises(RuntimeError, match="feature/main"):
            capacity_workspace.run_capacity(tmp_path, fork, group, launch, stage)
    with pytest.raises(ValueError, match="Unknown capacity group"):
        capacity_workspace.verify_capacity_request(service, "unknown")
    for error in (FileNotFoundError(), subprocess.CalledProcessError(1, "git")):
        with (
            patch.object(subprocess, "check_output", side_effect=error),
            pytest.raises(RuntimeError, match="Cannot verify main"),
        ):
            capacity_workspace.run_capacity(tmp_path, service, "views", launch, stage)
    assert stage.call_count == launch.call_count == 1


def test_checkout_change(tmp_path: Path) -> None:
    """Prevent a newly staged load group from starting after a branch change.

    :param tmp_path: Simulated worktree and measurement staging area.
    :returns: None after verifying that the load process was never launched.
    """
    service = tmp_path / "services" / "scheduler"
    service.mkdir(parents=True)
    (tmp_path / ".git").touch()
    stage, launch = Mock(), Mock()
    with (
        patch.object(
            subprocess, "check_output", side_effect=[b"refs/heads/main", b"refs/heads/dev"]
        ),
        pytest.raises(RuntimeError, match="dev"),
    ):
        capacity_workspace.run_capacity(tmp_path, service, "mixed", launch, stage)
    stage.assert_called_once()
    launch.assert_not_called()
