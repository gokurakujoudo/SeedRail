"""Build deployment wheels, then exercise installations outside the source tree."""

import sys
from collections.abc import Callable
from pathlib import Path


def verify_distribution(
    root: Path,
    service: Path,
    run_module: Callable[..., None],
    prepare_workspace: Callable[..., None],
) -> None:
    """Install four independent tool sets and a complete workstation in fresh environments.

    :param root: Python-created temporary workspace.
    :param service: Scheduler source project used to find peer packages.
    :param run_module: Isolated module launcher.
    :param prepare_workspace: Source and test fixture staging helper.
    :returns: None.
    :raises OSError: A required input or build tool is unavailable.
    :raises subprocess.CalledProcessError: Building, resolving or exercising a wheel failed.
    """
    prepare_workspace(root, False)
    repo = service.parents[1]
    sys.path.insert(0, str(repo / "web"))
    from build_monitor import build_wheels

    build_wheels(root, root / "wheels", True)
    run_module(root, "pytest", "-c", "tests/pyproject.toml", "-s", "-q", "tests/installation")
