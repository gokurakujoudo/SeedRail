"""Verify installed scripts and dependency declarations without inheriting development packages."""

import os
import subprocess
import sys
import venv
from importlib import metadata
from pathlib import Path

COMMANDS = ("management", "scheduler", "worker", "seeder")


def install_services(target: Path, services: tuple[str, ...]) -> Path:
    """Create a clean venv and resolve only dependencies declared by the requested wheels.

    :param target: Private site and scripts directory, never the developer environment.
    :param services: Roles that must be independently installable.
    :returns: Directory containing the four possible Windows launchers.
    :raises OSError: The environment or a launcher cannot be created.
    :raises subprocess.CalledProcessError: Resolution or a package entry point failed.
    :raises AssertionError: A version or independent distribution boundary is wrong.
    """
    venv.EnvBuilder(with_pip=False).create(target)
    tools = target / "Scripts"
    python = tools / "python.exe"
    pip = [sys.executable, "-IB", "-m", "pip", "--python", str(python)]
    names = ["seedrail-" + role for role in services]
    if len(services) > 1:
        names[0] += "[config]"
    subprocess.run(
        [
            *pip,
            "install",
            "--no-index",
            "--find-links",
            str(Path("wheels").resolve()),
            "--quiet",
            "--no-compile",
            *names,
        ],
        cwd=target,
        check=True,
        timeout=300,
    )
    subprocess.run([*pip, "check"], cwd=target, check=True, timeout=90)
    packages = list(metadata.distributions(path=[str(target / "Lib/site-packages")]))
    local = {p.name: p.version for p in packages if p.name.startswith("seedrail-")}
    assert local == {"seedrail-" + name: "0.0.14" for name in (*services, "contracts")}
    for service in services:
        output = subprocess.check_output(
            [tools / f"seedrail-{service}.exe", "--version"],
            cwd=target,
            env={**os.environ, "PYTHONNOUSERSITE": "1"},
            timeout=60,
        )
        assert b"0.0.14" in output
    print("Independent entry points verified:", services, flush=True)
    if len(services) > 1:
        for package in sorted(packages, key=lambda p: p.name.lower()):
            license_id = (
                package.metadata.get("License-Expression")
                or package.metadata.get("License")
                or "see package metadata"
            )
            print(package.name, package.version, license_id.splitlines()[0][:95])
    return tools
