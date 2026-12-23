"""Validate repository paths and reject recognizable secrets without echoing values."""

import re
from pathlib import PureWindowsPath

from seedrail_contracts.rpc_transport import ProtocolError

CONTENT_LIMIT = 256 * 1024
SECRET = re.compile(
    r"(?i)(?:password|passwd|api[_-]?key|private[_ -]?key|access[_-]?key|secret|"
    r"(?:access|refresh|auth)?[_-]?token|authorization|credential|bearer\s+|"
    r"://[^/\s]+:[^/\s]+@|(?:gh[pousr]_|sk-|akia)[a-z0-9_-]{12,}|"
    r"eyJ[\w-]+\.[\w-]+\.[\w-]+)"
)


def check_content(value: str) -> str:
    """Inspect literal and rendered text at every trust boundary.

    :param value: Untrusted content, including paths and metadata.
    :returns: Unmodified text.
    :raises ProtocolError: A recognizable credential must stay on the Worker.
    """
    if SECRET.search(value):
        raise ProtocolError("sensitive_configuration", 422)
    return value


def check_path(name: str) -> str:
    """Restrict all tree operations to portable configuration names.

    :param name: Repository-relative POSIX name.
    :returns: Validated literal path.
    :raises ProtocolError: Unsupported location, path alias or special file name.
    """
    parts = name.split("/")
    if (
        parts[0] not in {"groups", "common"}
        or not name.endswith(".lclcfg")
        or len(name) > 200
        or any(
            not re.fullmatch(r"[\w-][\w .-]*", p)
            or p.endswith((" ", "."))
            or re.fullmatch(r"(?i)CON|AUX|NUL|PRN|COM[0-9]|LPT[0-9]", p.split(".")[0])
            for p in parts
        )
        or PureWindowsPath(name).drive
    ):
        raise ProtocolError("invalid_config_path", 422)
    return check_content(name)


def check_files(files: dict[str, str]) -> dict[str, str]:
    """Validate one complete snapshot before saving, displaying or staging it.

    :param files: Relative UTF-8 sources.
    :returns: The same snapshot.
    :raises ProtocolError: Paths collide or content exceeds safe editor limits.
    """
    if len(files) > 256 or sum(len(data.encode()) for data in files.values()) > 4 * 1024 * 1024:
        raise ProtocolError("configuration_too_large", 413)
    names = {check_path(name).casefold() for name in files}
    if len(names) != len(files) or any(
        any(str(p).replace("\\", "/") in names for p in PureWindowsPath(n).parents) for n in names
    ):
        raise ProtocolError("config_path_collision", 422)
    for data in files.values():
        if "\x00" in data or len(data.encode()) > CONTENT_LIMIT:
            raise ProtocolError("unsupported_config_text", 422)
        check_content(data)
    return files
