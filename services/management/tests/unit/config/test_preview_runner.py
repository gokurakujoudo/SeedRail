"""Check failure isolation at the optional Seeder boundary."""

import subprocess

import pytest
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_management.config import preview_runner
from seedrail_management.config.preview_runner import run_preview


def test_lose_interpreter(monkeypatch):
    """Refuse malformed previews and distinguish missing modules from timeouts.

    :param monkeypatch: Simulate deployment and host failures.
    :returns: None.
    """
    with pytest.raises(ProtocolError, match="invalid_group_preview"):
        run_preview(template="pricing", source="bad")

    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 0, b"x" * 8388609)
    )
    with pytest.raises(ProtocolError, match="large"):
        run_preview()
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
