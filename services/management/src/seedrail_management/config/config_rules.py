"""Validate version names and reject recognizable secrets without echoing values."""

import re
from functools import lru_cache

from lclang.config import ConfigDefinition, parse_config
from lclang.lang.ast import LclConstant
from seedrail_contracts.rpc_transport import ProtocolError

CONTENT_LIMIT = 256 * 1024
SECRET = re.compile(
    r"(?i)(?:password|passwd|api[_-]?key|private[_ -]?key|access[_-]?key|secret|"
    r"(?:access|refresh|auth)?[_-]?token|authorization|credential|bearer\s+|"
    r"://[^/\s]+:[^/\s]+@|(?:gh[pousr]_|sk-|akia)[a-z0-9_-]{12,}|"
    r"eyJ[\w-]+\.[\w-]+\.[\w-]+)"
)


@lru_cache(maxsize=64)
def check_disabled(source: str) -> bool:
    """Read a published template's literal switch without evaluating task expressions.

    :param source: Validated active main file or an empty string for an inactive template.
    :returns: True only for an explicit false switch, including parenthesized literals.
    :raises Exception: The stored publication is no longer valid LCL.
    """
    return "enabled" in source and any(
        isinstance(d, ConfigDefinition)
        and d.name == "enabled"
        and isinstance(d.expression, LclConstant)
        and d.expression.value is False
        for d in parse_config(source.removeprefix("\ufeff")).declarations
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


def check_source(text: str) -> str:
    """Preserve exact editor text while rejecting binary and oversized inputs.

    :param text: Untrusted draft or stored snapshot.
    :returns: Original source with whitespace preserved.
    :raises ProtocolError: Text contains recognizable credentials or invalid bytes.
    """
    if "\0" in text or len(text.encode()) > CONTENT_LIMIT:
        raise ProtocolError("unsupported_config_text", 422)
    return check_content(text)


def check_name(name: str) -> str:
    """Keep group and branch names distinct from filesystem paths.

    :param name: User-facing template or branch identifier.
    :returns: Checked name without implicit renaming.
    :raises ProtocolError: Invalid identifier.
    """
    if not re.fullmatch(r"[\w-][\w .-]*", name) or name != name.strip():
        raise ProtocolError("invalid_config_name", 422)
    return check_content(name)
