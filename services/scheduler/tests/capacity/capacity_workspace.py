"""Stage independent application sources for versioned capacity comparisons."""

import os
import shutil
import subprocess
import tarfile
from collections.abc import Callable
from pathlib import Path

BASELINE = "86bc6a69c498a6efda4d529928646d9d8e23fcae"
SUITES = ("baseline", "protocol", "worker", "mixed", "views")
VIEW_CASES = (
    "tests/capacity/test_grid_capacity.py",
    "tests/capacity/test_overview_capacity.py",
)
FOCUSED = {
    "rates": "test_native_rates",
    "bursts": "test_native_bursts",
    "floor": "test_native_floor",
}


def build_git_environment() -> dict[str, str]:
    """Keep both branch lookup and baseline extraction in the runner's repository.

    :returns: A copy of the process environment without Git checkout overrides.
    """
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR"):
        env.pop(key, None)
    return env


def verify_capacity_request(service: Path, match: str) -> None:
    """Require the runner's own checkout to be on main before measuring load.

    :param service: Scheduler project containing the test runner.
    :param match: Selected measurement group, or empty for all standard groups.
    :returns: None for a valid request on the local main branch.
    :raises ValueError: The selected group is unknown.
    :raises RuntimeError: Main is not checked out or Git cannot confirm the branch.
    """
    accepted = (*SUITES, "smoke", *FOCUSED)
    if match and match not in accepted:
        raise ValueError(f"Unknown capacity group {match!r}. Choose from {accepted}.")
    repo = service.resolve().parents[1]
    if not (repo / ".git").exists():
        raise RuntimeError(f"Capacity tests require a Git checkout of main. No checkout at {repo}.")
    try:
        ref = subprocess.check_output(
            ["git", "symbolic-ref", "--quiet", "HEAD"],
            cwd=repo,
            env=build_git_environment(),
            stderr=subprocess.PIPE,
        ).strip()
    except (OSError, subprocess.CalledProcessError) as error:
        raise RuntimeError(
            f"Cannot verify main at {repo}. Check Git and the current branch before measuring load."
        ) from error
    if ref != b"refs/heads/main":
        branch = ref.removeprefix(b"refs/heads/").decode("utf-8", errors="replace")
        raise RuntimeError(
            f"Capacity tests run only on main. Current branch at {repo} is {branch!r}."
        )


def stage_baseline(root: Path, service: Path) -> None:
    """Extract the five application packages from one immutable Git commit.

    :param root: Empty workspace for the older release.
    :param service: Scheduler project in the local Git checkout.
    :returns: None. Only the measurement code comes from the current checkout.
    :raises subprocess.CalledProcessError: The baseline commit is unavailable.
    :raises OSError: The archive or measurement inputs cannot be staged.
    """
    sources = [
        "packages/contracts/src",
        *(f"services/{p}/src" for p in ("seeder", "scheduler", "worker", "management")),
    ]
    archive = root / "baseline.tar"
    subprocess.run(
        ["git", "archive", "--format=tar", f"--output={archive}", BASELINE, *sources],
        cwd=service.parents[1],
        env=build_git_environment(),
        check=True,
    )
    with tarfile.open(archive) as bundles:
        bundles.extractall(root, filter="data")
    for source in sources:
        shutil.copytree(root / source, root / "src", dirs_exist_ok=True)
    tests = service / "tests"
    shutil.copytree(tests / "capacity", root / "tests/capacity")
    for name in ("pyproject.toml", "rpc_examples.py"):
        shutil.copyfile(tests / name, root / "tests" / name)


def run_capacity(
    root: Path,
    service: Path,
    match: str,
    run_module: Callable[..., None],
    prepare_workspace: Callable[..., None],
) -> None:
    """Run selected measurement groups once each in private Python processes.

    :param root: Owned by the test runner's temporary directory.
    :param service: Scheduler project containing the test harness.
    :param match: One group, smoke for diagnostics, or empty for the full comparison.
    :param run_module: Isolated interpreter launcher.
    :param prepare_workspace: Source staging function for the active release.
    :returns: None after emitting aggregate measurements to standard output.
    :raises ValueError: The caller asked for an unknown group.
    :raises RuntimeError: The checkout is not on a verified main branch.
    :raises subprocess.CalledProcessError: Staging or measurement failed.
    """
    for name in (match,) if match else SUITES:
        verify_capacity_request(service, match)
        folder = root / name
        folder.mkdir()
        if name == "baseline":
            stage_baseline(folder, service)
        else:
            prepare_workspace(folder, False)
        target = "protocol" if name == "baseline" else name
        if name in FOCUSED:
            target = "worker"
        selector = f"::{FOCUSED[name]}" if name in FOCUSED else ""
        targets = (
            VIEW_CASES if name == "views" else (f"tests/capacity/test_{target}_load.py{selector}",)
        )
        # A checkout can change while a previous group runs or its sources are copied.
        verify_capacity_request(service, match)
        run_module(
            folder,
            "pytest",
            "-c",
            "tests/pyproject.toml",
            "-qs",
            "-x",
            *targets,
        )
