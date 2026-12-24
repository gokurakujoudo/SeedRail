"""Check each service entry point with the other service modules unavailable."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ENTRIES = {
    "scheduler": "rpc.service_command",
    "management": "management_command",
    "seeder": "seed_command",
    "worker": "worker_commands",
}

BOOT = """import importlib,sys
sys.path.insert(0,sys.argv[1])
for package in sys.argv[3:]:
    sys.modules[package]=None
entry=importlib.import_module(sys.argv[2])
raise SystemExit(entry.run_command(["--version"]))
"""


@pytest.mark.parametrize("service", sorted(ENTRIES))
def test_service_boundary(tmp_path, service):
    """Load one service plus contracts from the disposable source or wheel tree.

    :param tmp_path: Private import directory.
    :param service: Service to load independently.
    :returns: None.
    :raises subprocess.CalledProcessError: Import or CLI startup failed.
    """
    for name in ("contracts", service):
        module = "seedrail_" + name
        shutil.copytree(Path("src") / module, tmp_path / module)
    entry = f"seedrail_{service}.{ENTRIES[service]}"
    hidden = ["seedrail_" + name for name in ENTRIES if name != service]
    result = subprocess.run(
        [sys.executable, "-IB", "-c", BOOT, str(tmp_path), entry, *hidden],
        check=True,
        cwd=tmp_path,
        capture_output=True,
        timeout=20,
    )
    assert b"0.0.10" in result.stdout
