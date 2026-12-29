"""Stage independent application sources for versioned capacity comparisons."""

import shutil
import subprocess
import tarfile
from collections.abc import Callable
from pathlib import Path

BASELINE = "86bc6a69c498a6efda4d529928646d9d8e23fcae"
SUITES = ("baseline", "protocol", "worker", "mixed", "views")
VIEW_CASES = (
    "tests/integration/test_grid_capacity.py",
    "tests/integration/test_overview_capacity.py",
)
FOCUSED = {
    "rates": "test_native_rates",
    "bursts": "test_native_bursts",
    "floor": "test_native_floor",
}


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
    :raises subprocess.CalledProcessError: Staging or measurement failed.
    """
    accepted = (*SUITES, "smoke", *FOCUSED)
    if match and match not in accepted:
        raise ValueError(f"Unknown capacity group {match!r}. Choose from {accepted}.")
    for name in (match,) if match else SUITES:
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
        run_module(
            folder,
            "pytest",
            "-c",
            "tests/pyproject.toml",
            "-qs",
            "-x",
            *targets,
        )
