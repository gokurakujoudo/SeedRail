"""Read the local group identity without resolving imports, tasks or parameters."""

from pathlib import Path

from lclang.config import ConfigDefinition, parse_config
from lclang.lang.ast import LclConstant


def read_switch(path: Path, fallback: str = "") -> tuple[str, bool]:
    """Check the two root declarations before any import or evaluation.

    :param path: UTF-8 group file.
    :param fallback: Original template name for a managed snapshot.
    :returns: Stable group name and switch, enabled by default.
    :raises ValueError: The header is missing, repeated or dynamic.
    :raises OSError: The file is unavailable.
    :raises Exception: The document syntax is invalid.
    """
    fields: dict[str, object] = {}
    for item in parse_config(path.read_text(encoding="utf-8-sig")).declarations:
        if isinstance(item, ConfigDefinition) and item.name in {
            "task_group_template_id",
            "enabled",
        }:
            if item.name in fields or not isinstance(item.expression, LclConstant):
                raise ValueError(f"Declare {item.name} once as a literal in {path.name}.")
            fields[item.name] = item.expression.value
    name, enabled = (
        fields.get("task_group_template_id", fallback or path.stem),
        fields.get("enabled", True),
    )
    if not isinstance(name, str) or not name.strip() or not isinstance(enabled, bool):
        raise ValueError(f"Provide a stable group ID and a Boolean enabled flag in {path.name}.")
    return name, enabled
