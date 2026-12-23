"""Evaluate one self-contained group version in a private Seeder process."""

import asyncio
import json
import sys
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from lclang.config import ConfigDefinition, FileConfigResolver, load_config, parse_config
from seedrail_contracts.seed_batches import encode_batch

from .group_switch import read_switch
from .task_templates import preview_seed
from .template_declarations import read_group
from .template_inputs import SeedRequest


async def simulate_group(
    template: str,
    source: str,
    day: str = "",
    parameters: dict[str, Any] | None = None,
    header_only: bool = False,
) -> dict[str, Any]:
    """Inspect a single file and optionally simulate a business day without publication.

    :param template: Expected group ID. Only an import may discover it from the file.
    :param source: Exact version or private draft text.
    :param day: ISO business date, empty to inspect parameters only.
    :param parameters: Non-sensitive scalar bindings for the selected day.
    :param header_only: Read the literal group ID and switch without evaluating tasks.
    :returns: Switch, parameter form and optional normalized task details.
    :raises ValueError: The identity changed, a file import or custom calendar was used,
        or the requested business case could not be evaluated.
    :raises Exception: Parsing or temporary storage failed.
    """
    with TemporaryDirectory(prefix="seedrail-snapshot-") as folder:
        root = Path(folder).resolve()
        path = root / "group.lclcfg"
        path.write_bytes(source.encode())
        identity, enabled = read_switch(path)
        if identity != template and (template or not header_only):
            raise ValueError(f"Keep task_group_template_id equal to {template!r}.")
        if header_only:
            return dict(template=identity, enabled=enabled, parameters={})
        if not enabled:
            return dict(enabled=enabled, parameters={})
        declarations = parse_config(source.removeprefix("\ufeff")).declarations
        if any(not isinstance(item, ConfigDefinition) for item in declarations):
            raise ValueError(f"Keep all expressions in the single file for {template!r}.")
        resolver = FileConfigResolver(root)
        group = await read_group(await load_config(path, resolver=resolver))
        if group.calendars:
            raise ValueError(f"Choose a built-in calendar for {template!r}.")
        result: dict[str, Any] = dict(
            enabled=True, parameters={k: v.model_dump() for k, v in group.parameters.items()}
        )
        if not day:
            return result
        inputs = dict(parameters or {})
        # JSON.stringify drops the decimal point of integral floating-point inputs.
        for key, declaration in group.parameters.items():
            if declaration.type == "float" and type(inputs.get(key)) is int:
                inputs[key] = float(inputs[key])
        batch = await preview_seed(
            SeedRequest(
                template=path,
                as_of_date=date.fromisoformat(day),
                parameters=inputs,
                resolver=resolver,
            )
        )
        display = json.loads(
            encode_batch(batch).replace(
                json.dumps(str(root), ensure_ascii=False)[1:-1], "<snapshot>"
            )
        )
        result["preview"] = dict(
            group=batch.task_group_id,
            date=day,
            parameters=dict(batch.parameters),
            tasks=display["tasks"],
        )
        return result


def serve_preview() -> None:
    """Handle a single private JSON pipe and never export an importable Seed.

    :returns: None. The caller receives the simulation on standard output.
    :raises Exception: Invalid input or unsuccessful simulation.
    """
    request = json.loads(sys.stdin.buffer.read())
    result = asyncio.run(simulate_group(**request))
    sys.stdout.buffer.write(json.dumps(result, allow_nan=False).encode())
