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


def prepare_browser(root: Path, package: Path, verify: bool) -> None:
    """Compile a disposable copy of the browser source into the staged package.

    :param root: Temporary build directory.
    :param package: Staged Management module directory.
    :param verify: Include browser unit tests before building.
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
    if verify:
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
    if verify:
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
            "--coverage.include=src/**/*.{ts,tsx}",
            "--coverage.thresholds.lines=95",
            "--coverage.thresholds.statements=95",
            "--coverage.thresholds.functions=95",
            "--coverage.thresholds.branches=95",
        )
    run_tool("node", "monitor_build.mjs")
    shutil.copytree(work / "node_modules/monaco-editor/min/vs", work / "dist/assets/vs")
    shutil.copyfile(source / "editor_worker.js", work / "dist/assets/editor_worker.js")
    shutil.copytree(work / "dist", package / "web_static")


@cli.command(
    "build",
    "Build the Management wheel including browser assets.",
    parameter_docs=(ParameterDoc("output", str, True, "Destination wheel directory."),),
)
async def build_package(context: CliContext) -> CliResult:
    """Produce a self-contained service wheel in the selected output directory.

    :param context: Output directory and dry-run options.
    :returns: Wheel location or build plan.
    :raises Exception: Compilation, packaging or cleanup failed.
    """
    output = Path(str(await context.frame.get("output"))).resolve()
    if not context.dryrun:
        with TemporaryDirectory(prefix="seedrail-package-") as folder:
            root = Path(folder)
            package = root / "management"
            src = ROOT / "services/management"
            shutil.copytree(
                src / "src",
                package / "src",
                ignore=shutil.ignore_patterns("*.egg-info", "__pycache__", "web_static"),
            )
            shutil.copyfile(src / "pyproject.toml", package / "pyproject.toml")
            prepare_browser(root, package / "src/seedrail_management", False)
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
                    ".",
                ],
                cwd=package,
                check=True,
            )
    return CliResult.success(f"Management wheel directory: {output}")


if __name__ == "__main__":
    raise SystemExit(asyncio.run(build_package.run()))
