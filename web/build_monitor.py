"""Build the same Management assets for local checks and release wheels."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

from lclang.cli import CliContext, CliResult, ParameterDoc, cli

ROOT = Path(__file__).resolve().parents[1]


def prepare_browser(root: Path, package: Path, verify: bool, component: str = "") -> None:
    """Compile a disposable copy of the browser source into the staged package.

    :param root: Temporary build directory.
    :param package: Staged Management module directory.
    :param verify: Include browser unit tests before building.
    :param component: Optional test path relative to the browser test directory.
    :returns: None. No Node installation is needed by the finished wheel.
    :raises OSError: A required file or tool is missing.
    :raises subprocess.CalledProcessError: An installation, check or build failed.
    """
    work = root / "browser"
    work.mkdir()
    source = ROOT / "web"
    shutil.copytree(source / "src", work / "src")
    shutil.copyfile(ROOT / "seed-rail-logo.png", work / "src/seed-rail-logo.png")
    shutil.copyfile(source / "monitor_page.html", work / "index.html")
    shutil.copyfile(source / "monitor_build.mjs", work / "monitor_build.mjs")
    if verify or component:
        shutil.copytree(source / "tests", work / "tests")
    packages = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["tool"][
        "seedrail"
    ]["web"]["packages"]
    env = os.environ.copy()
    env.update(TEMP=str(root), TMP=str(root), TMPDIR=str(root), npm_config_logs_dir=str(root))
    env.setdefault("npm_config_cache", str(Path(sys.prefix) / "npm-cache"))
    npm = shutil.which("npm")
    if not npm:
        raise OSError("Install Node.js with npm before building the Management wheel.")

    def run_tool(*args: str) -> None:
        """Run a build tool from the isolated frontend root.

        :param args: Executable and separate arguments.
        :returns: None.
        :raises subprocess.CalledProcessError: The tool failed.
        """
        subprocess.run(args, env=env, cwd=work, check=True)

    run_tool(
        npm,
        "install",
        "--ignore-scripts",
        "--prefer-offline",
        "--no-save",
        "--no-package-lock",
        "--no-fund",
        "--no-audit",
        *packages,
    )
    print(
        "Resolved web packages:",
        ", ".join(
            f"{name}=={json.loads((work / 'node_modules' / name / 'package.json').read_text(encoding='utf8'))['version']}"
            for item in packages
            for name in (item.rsplit("@", 1)[0],)
        ),
        flush=True,
    )
    run_tool(
        "node",
        "node_modules/typescript/bin/tsc",
        "--noEmit",
        "--strict",
        "--skipLibCheck",
        "--jsx",
        "react-jsx",
        "--target",
        "es2022",
        "--module",
        "esnext",
        "--moduleResolution",
        "bundler",
        "src/monitor_app.tsx",
    )
    if verify or component:
        # A diagnostic run reports the files it exercised. Only the full suite measures the whole UI.
        coverage = (
            (
                "--coverage.include=src/**/*.{ts,tsx}",
                "--coverage.thresholds.lines=95",
                "--coverage.thresholds.statements=95",
                "--coverage.thresholds.functions=95",
                "--coverage.thresholds.branches=95",
            )
            if verify
            else ("tests/" + component,)
        )
        run_tool(
            "node",
            "node_modules/vitest/vitest.mjs",
            "run",
            # Leave CPU time for DOM interaction checks when coverage and service tests overlap.
            "--maxWorkers=2",
            "--testTimeout=15000",
            "--coverage.reportOnFailure",
            "--environment=jsdom",
            "--coverage",
            *coverage,
        )
    run_tool("node", "monitor_build.mjs")
    shutil.copytree(work / "node_modules/monaco-editor/min/vs", work / "dist/assets/vs")
    shutil.copyfile(source / "editor_worker.js", work / "dist/assets/editor_worker.js")
    shutil.copytree(work / "dist", package / "web_static")


def build_wheels(root: Path, output: Path, full: bool) -> None:
    """Build role distributions from clean copies with the monitor embedded.

    :param root: Private work tree with no previous build products.
    :param output: Destination directory for the wheels.
    :param full: Include contracts and all service packages plus the dependency inventory.
    :returns: None.
    :raises OSError: The build cannot copy a project or start an external tool.
    :raises subprocess.CalledProcessError: Packaging or dependency resolution failed.
    """
    projects = [ROOT / "services/management"]
    if full:
        projects.extend(ROOT / f"services/{role}" for role in ("worker", "scheduler", "seeder"))
        projects.append(ROOT / "packages/contracts")
    for source in projects:
        stage = root / "builds" / source.name
        shutil.copytree(
            source / "src",
            stage / "src",
            ignore=shutil.ignore_patterns("*.egg-info", "__pycache__", "web_static"),
        )
        shutil.copyfile(source / "pyproject.toml", stage / "pyproject.toml")
    prepare_browser(root, root / "builds/management/src/seedrail_management", False)
    env = dict(os.environ, TEMP=str(root), TMP=str(root), TMPDIR=str(root))
    subprocess.run(
        [
            sys.executable,
            "-IB",
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--no-build-isolation",
            "--no-index",
            "--no-cache-dir",
            "-w",
            str(output),
            *(str(root / "builds" / project.name) for project in projects),
        ],
        cwd=root,
        env=env,
        check=True,
    )
    if full:
        sys.path.insert(0, str(ROOT / "web"))
        from package_inventory import collect_dependencies

        collect_dependencies(root, output, env)


@cli.command(
    "build",
    "Build the Management wheel including browser assets.",
    parameter_docs=(
        ParameterDoc("output", str, True, "Destination wheel directory."),
        ParameterDoc(
            "all_roles",
            bool,
            False,
            "Build a complete same-version kit in an empty directory.",
            False,
        ),
    ),
)
async def build_package(context: CliContext) -> CliResult:
    """Produce one service wheel or the full local installation kit.

    :param context: Output directory, requested roles and dry-run options.
    :returns: Wheel location or build plan.
    :raises Exception: Compilation, packaging or cleanup failed.
    """
    output = Path(str(await context.frame.get("output"))).resolve()
    full = await context.frame.get("all_roles", False) in (True, "true")
    if full and output.exists() and (not output.is_dir() or any(output.iterdir())):
        return CliResult.fail(f"Choose an empty folder for this installation kit. Found {output}.")
    if not context.dryrun:
        with TemporaryDirectory(prefix="seedrail-package-") as folder:
            root = Path(folder)
            stage = root / "kit"
            build_wheels(root, stage, full)
            shutil.copytree(stage, output, dirs_exist_ok=True)
    return CliResult.success(f"Wheel directory: {output}")


if __name__ == "__main__":
    raise SystemExit(asyncio.run(build_package.run()))
