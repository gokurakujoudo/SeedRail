"""Run all SeedRail suites in disposable workspaces with test-owned settings."""

import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from lclang.cli import CliContext, CliResult, ParameterDoc, cli

SERVICE_ROOT = Path(__file__).resolve().parents[1]
SUITES = ("unit", "integration", "quality", "web")


def run_module(root: Path, module: str, *arguments: str) -> None:
    """Run a Python module with the workspace as its current and temporary directory.

    :param root: Private workspace for the current suite.
    :param module: Module installed in the active virtual environment.
    :param arguments: Arguments passed to that module.
    :returns: None.
    :raises OSError: The interpreter cannot start.
    :raises subprocess.CalledProcessError: The module returned a failing status.
    """
    env = os.environ.copy()
    env.update({name: str(root) for name in ("TEMP", "TMP", "TMPDIR")})
    env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTEST_ADDOPTS", None)
    env.pop("PYTEST_PLUGINS", None)
    env["COVERAGE_FILE"] = str(root / ".coverage")
    subprocess.run(
        [sys.executable, "-IB", "-m", module, *arguments],
        cwd=root,
        env=env,
        check=True,
    )


def prepare_workspace(
    root: Path, wheel: bool, browser: bool = False, focused: bool = False, component: str = ""
) -> None:
    """Copy local scenarios and supply either source modules or an installed wheel.

    :param root: Empty workspace for this suite.
    :param focused: Build the monitor for a selected browser scenario without running Vitest.
    :param component: Optional component name for focused browser verification.
    :param browser: Compile the monitor and copy browser scenarios.
    :param wheel: Build and install the five packages from a disposable source copy.
    :returns: None.
    :raises OSError: Project files cannot be copied or Python cannot start.
    :raises subprocess.CalledProcessError: Building or installing a package failed.
    :raises RuntimeError: Installed package metadata is incomplete.
    """
    ignore = shutil.ignore_patterns("__pycache__", "*.egg-info", ".pytest_cache")
    shutil.copytree(SERVICE_ROOT / "tests", root / "tests", ignore=ignore)
    tools = SERVICE_ROOT.parents[1] / "tools"
    if tools.is_dir():
        shutil.copytree(tools, root / "tools", ignore=ignore)
    projects = (
        SERVICE_ROOT.parents[1] / "packages/contracts",
        SERVICE_ROOT.parent / "seeder",
        SERVICE_ROOT.parent / "worker",
        SERVICE_ROOT.parent / "management",
        SERVICE_ROOT,
    )
    build_paths: list[str] = []
    for package in projects:
        if package != SERVICE_ROOT:
            source = package / "tests"
            for file in source.rglob("*.py"):
                relative = file.relative_to(source)
                if (root / "tests" / relative).exists():
                    raise RuntimeError(
                        f"Test module {relative} from {package.name} would replace another package's tests."
                    )
            shutil.copytree(source, root / "tests", ignore=ignore, dirs_exist_ok=True)
        project = root / package.name if wheel else root
        shutil.copytree(package / "src", project / "src", ignore=ignore, dirs_exist_ok=True)
        if wheel:
            shutil.copyfile(package / "pyproject.toml", project / "pyproject.toml")
            build_paths.append(f"./{package.name}")
    if browser:
        location = SERVICE_ROOT.parents[1] / "web"
        sys.path.insert(0, str(location))
        from build_monitor import prepare_browser

        module = (root / "management" if wheel else root) / "src/seedrail_management"
        prepare_browser(root, module, not focused, component=component)
        if focused and not component:
            shutil.copytree(location / "tests", root / "browser/tests")
        # Run both sides of each browser scenario from the same staged snapshot.
        shutil.copytree(root / "browser/tests", root / "tests/web")
    if wheel:
        run_module(
            root,
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-cache-dir",
            "--no-deps",
            "--no-build-isolation",
            "--no-index",
            "--no-compile",
            "--target",
            "src",
            *build_paths,
        )
        metadata = list((root / "src").glob("seedrail_*.dist-info/METADATA"))
        if len(metadata) != len(projects):
            raise RuntimeError(
                f"Expected {len(projects)} SeedRail packages in {root}. Found {metadata}."
            )


def run_suite(suite: str, wheel: bool, match: str = "", component: str = "") -> None:
    """Run a single suite and clean up its inputs, outputs and coverage data on exit.

    :param match: Optional test-name filter for a focused diagnostic run.
    :param component: Optional Vitest component name.
    :param suite: Unit, integration, structural or browser checks.
    :param wheel: Test the installed package instead of copied source.
    :returns: None.
    :raises OSError: Workspace setup, command execution or cleanup failed.
    :raises subprocess.CalledProcessError: Installation, testing or coverage checks failed.
    :raises RuntimeError: The temporary workspace still exists after cleanup.
    """
    with TemporaryDirectory(prefix=f"seedrail-{suite}-") as folder:
        root = Path(folder).resolve()
        print(f"Running {suite} in {root}", flush=True)
        if suite == "installation":
            sys.path.insert(0, str(SERVICE_ROOT / "tests"))
            from installation.install_workspace import verify_distribution

            verify_distribution(root, SERVICE_ROOT, run_module, prepare_workspace)
        elif suite == "capacity":
            sys.path.insert(0, str(SERVICE_ROOT / "tests"))
            from capacity.capacity_workspace import run_capacity

            run_capacity(root, SERVICE_ROOT, match, run_module, prepare_workspace)
        else:
            run_checks(root, suite, wheel, match, component)
    if root.exists():
        raise RuntimeError(f"Could not remove the {suite} workspace at {root}.")
    print(f"Removed {root}", flush=True)


def run_checks(root: Path, suite: str, wheel: bool, match: str, component: str) -> None:
    """Run verification against one isolated project copy.

    :param root: Temporary workspace.
    :param suite: Requested verification group.
    :param wheel: Install the local wheels before verification.
    :param match: Optional test name filter.
    :param component: Component tests to include in a focused browser run.
    :returns: None.
    :raises OSError: Workspace setup or process creation failed.
    :raises RuntimeError: The installed distribution set is incomplete.
    :raises subprocess.CalledProcessError: A verification step failed.
    """
    prepare_workspace(root, wheel, suite == "web", bool(match), component)
    config = "tests/pyproject.toml"
    args = ("-c", config, "-q", f"tests/{suite}")
    if match:
        run_module(root, "pytest", *args, "-k", match)
    elif suite == "unit":
        try:
            run_module(root, "coverage", "run", "--rcfile", config, "-m", "pytest", *args)
        finally:
            run_module(root, "coverage", "report", "--rcfile", config)
    else:
        run_module(root, "pytest", *args)


@cli.command(
    "test",
    "Run SeedRail suites inside disposable Python workspaces.",
    parameter_docs=(
        ParameterDoc(
            "component", str, False, "Include matching Vitest files in a focused web run."
        ),
        ParameterDoc(
            "match",
            str,
            False,
            "Filter a diagnostic test run by name. Omit for full coverage verification.",
        ),
        ParameterDoc(
            "suite",
            str,
            False,
            "Choose unit, integration, quality, web, installation or capacity. Omit for the first four.",
        ),
        ParameterDoc(
            "wheel",
            bool,
            False,
            "Use -o wheel to build and test installed wheels instead of source.",
            False,
        ),
    ),
)
async def run_tests(context: CliContext) -> CliResult:
    """Select isolated suites through the native lclang command interface.

    :param context: Parsed framework flags, suite name and optional wheel mode.
    :returns: The CLI result after cleanup or a diagnostic for invalid options.
    :raises OSError: Workspace setup, command execution or cleanup failed.
    :raises subprocess.CalledProcessError: A build, test or coverage check failed.
    :raises RuntimeError: A temporary workspace remains on disk.
    """
    suite = await context.frame.get("suite", None)
    wheel = await context.frame.get("wheel", False)
    match = await context.frame.get("match", "")
    component = await context.frame.get("component", "")
    unknown = context.raw_params.overrides.keys() - {"suite", "wheel", "match", "component"}
    if (
        unknown
        or (component and (suite != "web" or not match or component.startswith("-")))
        or (suite is not None and suite not in (*SUITES, "capacity", "installation"))
        or (suite in ("capacity", "installation") and wheel in (True, "true"))
        or (suite == "installation" and match)
        or wheel not in (True, False, "true", "false")
    ):
        return CliResult.fail(
            f"Choose unit, integration, quality or web with optional -o wheel, capacity without wheels, or installation without flags. Received suite={suite!r}, wheel={wheel!r}, unknown={sorted(unknown)}."
        )
    if context.dryrun:
        return CliResult.success(f"Would run {suite or 'all suites'} with wheel={wheel}.")
    for name in (suite,) if suite else SUITES:
        run_suite(name, wheel in (True, "true"), match, component)
    return CliResult.success("")


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_tests.run()))
