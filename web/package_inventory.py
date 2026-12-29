"""Collect installable dependencies and their license declarations for one Windows build."""

import json
import re
import shutil
import subprocess
import sys
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile


def list_wheels(folder: Path) -> list[str]:
    """Read package metadata directly from the distributions selected by pip.

    :param folder: Newly built installation kit.
    :returns: Markdown table rows for first-party and external Python packages.
    :raises OSError: A wheel cannot be opened.
    :raises zipfile.BadZipFile: A distribution is damaged.
    :raises StopIteration: A wheel lacks project metadata.
    """
    entries: list[str] = []
    for wheel in sorted(folder.glob("*.whl")):
        with ZipFile(wheel) as archive:
            path = next(n for n in archive.namelist() if n.endswith(".dist-info/METADATA"))
            metadata = BytesParser().parsebytes(archive.read(path), headersonly=True)
            licenses = [
                v.split(" :: ")[-1]
                for v in metadata.get_all("Classifier", [])
                if v.startswith("License ::")
            ]
            license_id = (
                metadata["License-Expression"] or ", ".join(licenses) or metadata["License"]
            )
            label = str(license_id or "未声明").splitlines()[0][:100].replace("|", "/")
            entries.append(f"| {metadata['Name']} | {metadata['Version']} | {label} |")
    return entries


def list_browser_packages(browser: Path, output: Path) -> list[str]:
    """Retain the dependency declarations and available notices of the browser build.

    :param browser: Fresh workspace containing the compiler and front-end modules.
    :param output: New kit directory for third-party notices.
    :returns: Rows including development dependencies and nested versions.
    :raises OSError: A manifest or notice could not be read or copied.
    :raises ValueError: A package manifest is invalid.
    """
    entries: set[str] = set()
    for path in sorted(browser.rglob("package.json")):
        if path.parent.parent.name != "node_modules" and not path.parent.parent.name.startswith(
            "@"
        ):
            continue
        info = json.loads(path.read_text(encoding="utf8"))
        if not info.get("name") or not info.get("version"):
            continue
        identity = info["name"] + "-" + info["version"]
        directory = output / "notices" / re.sub(r"[^A-Za-z0-9._-]", "_", identity)
        for notice in path.parent.iterdir():
            if (
                notice.name.lower().startswith(("license", "notice", "copying"))
                and notice.is_file()
            ):
                directory.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(notice, directory / notice.name)
        license_id = str(info.get("license") or "未声明").replace("|", "/")
        entries.add(f"| {info['name']} | {info['version']} | {license_id} |")
    return sorted(entries)


def collect_dependencies(root: Path, output: Path, env: dict[str, str]) -> None:
    """Resolve the built wheels and record the exact contents of this kit.

    :param root: Isolated build workspace.
    :param output: Kit folder containing only the local wheels.
    :param env: Process environment with temporary storage redirected.
    :returns: None.
    :raises OSError: Collection or inventory output failed.
    :raises subprocess.CalledProcessError: A dependency wheel could not be resolved.
    """
    subprocess.run(
        [
            sys.executable,
            "-IB",
            "-m",
            "pip",
            "download",
            "--disable-pip-version-check",
            "--only-binary=:all:",
            "--dest",
            str(output),
            "--retries",
            "2",
            "--timeout",
            "30",
            "--quiet",
            *(str(wheel) for wheel in sorted(output.glob("seedrail_*.whl"))),
        ],
        cwd=root,
        env=env,
        check=True,
    )
    heading = ["| 依赖 | 版本 | 许可证声明 |", "| --- | --- | --- |"]
    lines = [
        "# SeedRail 本机构建依赖清单",
        "",
        "此清单记录构建时读取的元数据。未声明或多重许可的条目需核对随包文件。",
        "",
        "## Python 安装包",
        "",
        "原始声明及随附许可文本见各 wheel 内的 dist-info 目录。",
        "",
        *heading,
        *list_wheels(output),
        "",
        "## Web 构建",
        "",
        "包含编译和测试工具。可获取的包级许可文件见 notices 目录。",
        "",
        *heading,
        *list_browser_packages(root / "browser" / "node_modules", output),
        "",
    ]
    (output / "dependency-inventory.md").write_text("\n".join(lines), encoding="utf8")
