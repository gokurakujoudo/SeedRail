"""Use the installed Seeder as an optional, process-isolated interpreter."""

import json
import os
import subprocess
import sys
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from seedrail_contracts.rpc_transport import ProtocolError

from .config_rules import check_content


def preserve_defaults(result: dict[str, Any]) -> None:
    """Keep numeric identity defaults exact when a browser decodes the JSON response.

    :param result: Parameter declarations from a template check, preview or Seed form.
    :returns: None. Numeric fields gain their original text alongside the typed value.
    :raises KeyError: A parameter declaration has no default entry.
    """
    for field in result.get("parameters", {}).values():
        if type(field["default"]) in (int, float):
            field["default_literal"] = json.dumps(field["default"])


@lru_cache(maxsize=16)
def read_schema(template: str, source: str) -> dict[str, Any]:
    """Reuse the input form of an identical immutable, authorized snapshot.

    :param template: Active template identifier.
    :param source: Exact source text checked by the caller.
    :returns: Read-only declarations, with numeric literals preserved.
    :raises ProtocolError: The snapshot could not be evaluated safely.
    """
    result = run_preview(template=template, source=source)
    preserve_defaults(result)
    return result


BOOT = """import sys
sys.path[:0]=sys.argv[1:]
from seedrail_seeder.snapshot_preview import serve_preview
serve_preview()
"""


def find_packages() -> list[str]:
    """Locate installed packages for isolated preview and Worker interpreters.

    :returns: Validated local import directories.
    :raises ProtocolError: The local Seeder installation is missing.
    """
    packages: list[str] = []
    for name in ("seedrail_seeder", "seedrail_contracts"):
        spec = find_spec(name)
        if not spec or not spec.submodule_search_locations:
            raise ProtocolError("seeder_unavailable", 503)
        packages.append(str(Path(next(iter(spec.submodule_search_locations))).parent))
    return packages


def invoke_interpreter(body: bytes, packages: list[str], folder: str, *, timeout: int) -> bytes:
    """Send one private document to a fresh interpreter.

    :param body: Encoded JSON request.
    :param packages: Verified local package paths.
    :param folder: Empty working directory owned by this request.
    :param timeout: Maximum child lifetime in seconds.
    :returns: Untrusted response bytes for validation by the caller.
    :raises subprocess.CalledProcessError: The interpreter rejected the request.
    :raises subprocess.TimeoutExpired: The preview exhausted its budget.
    """
    return subprocess.run(
        [sys.executable, "-IB", "-X", "utf8", "-c", BOOT, *packages],
        cwd=folder,
        env={
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "TEMP": folder,
            "TMP": folder,
            "TMPDIR": folder,
        },
        input=body,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=timeout,
    ).stdout


def run_preview(**request: Any) -> dict[str, Any]:
    """Start a fresh interpreter with only application module paths and local temp settings.

    :param request: One template text, its permanent ID and optional business inputs.
    :returns: Sanitized metadata with no executable Seed document.
    :raises ProtocolError: Missing package, invalid template or resource limit.
    """
    packages = find_packages()
    with TemporaryDirectory(prefix="seedrail-evaluate-") as folder:
        try:
            body = json.dumps(request, ensure_ascii=False, allow_nan=False).encode()
            response = invoke_interpreter(body, packages, folder, timeout=20)
        except subprocess.CalledProcessError as exc:
            raise ProtocolError("invalid_group_preview", 422) from exc
        except subprocess.TimeoutExpired as exc:
            raise ProtocolError("preview_timeout", 503) from exc
        if len(response) > 8 * 1024 * 1024:
            raise ProtocolError("preview_too_large", 413)
        result: dict[str, Any] = json.loads(response)
        if "error" in result and result["error"] not in (
            "invalid_expression",
            "identity_changed",
            "upstream_unavailable",
        ):
            raise ProtocolError(result["error"], 422)
        check_content(json.dumps(result, ensure_ascii=False))
        return result
