"""Resolve one frozen configuration outside the Management process."""

import asyncio
import json
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from lclang.config import FileConfigResolver, ResolvedConfigSource, load_config
from seedrail_contracts.seed_batches import encode_batch

from .group_switch import read_switch
from .task_templates import preview_seed
from .template_declarations import read_group
from .template_inputs import SeedRequest


@dataclass
class SnapshotSources:
    """Record transitive reads including missing optional sources.

    :param root: Private snapshot boundary.
    :param reads: All paths consulted by one group.
    """

    root: Path
    reads: set[str] = field(default_factory=set[str])

    async def resolve_source(
        self, path: Path, *, importer: ResolvedConfigSource | None
    ) -> ResolvedConfigSource:
        """Restrict imports to files materialized for this preview.

        :param path: Canonical candidate.
        :param importer: Parent file.
        :returns: A single frozen source.
        :raises ValueError: The reference escapes its snapshot.
        :raises Exception: The source cannot be read.
        """
        self.reads.add(path.relative_to(self.root).as_posix())
        return await FileConfigResolver(self.root).resolve(path, importer=importer)

    # ConfigSourceResolver calls this fixed protocol name.
    resolve = resolve_source


async def inspect_tree(
    root: Path, files: dict[str, str], selected: str, day: str, parameters: dict[str, Any]
) -> dict[str, Any]:
    """Collect group identities, real references and an optional simulated result.

    :param root: Empty directory for this revision.
    :param files: Validated relative paths and UTF-8 text.
    :param selected: Optional group path.
    :param day: ISO business date.
    :param parameters: Typed non-secret values.
    :returns: Declaration forms and display-only simulation.
    :raises ValueError: Duplicate group or unsupported local calendar.
    :raises Exception: A file, declaration or expression cannot be resolved.
    """
    for name, text in files.items():
        path = root / name
        path.resolve().relative_to(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    groups: dict[str, Any] = {}
    result: dict[str, Any] = {"groups": groups}
    for name in sorted(files):
        path = root / name
        sources = SnapshotSources(root)
        if name.startswith("common/"):
            await load_config(path, resolver=sources)
            continue
        identity, enabled = read_switch(path)
        if identity in groups:
            raise ValueError("Duplicate group identity.")
        entry: dict[str, Any] = dict(path=name, enabled=enabled, parameters={}, reads=[name])
        groups[identity] = entry
        if not enabled:
            continue
        cfg = await load_config(path, resolver=sources)
        group = await read_group(cfg)
        if (
            group.calendars
            or group.task_group_template_id != identity
            or any(d.span.origin != cfg.root_origin for d in cfg.history.get("enabled", ()))
        ):
            raise ValueError("Use built-in calendars and local group identifiers.")
        entry.update(
            parameters={k: v.model_dump() for k, v in group.parameters.items()},
            reads=sorted(sources.reads),
        )
        if selected == name:
            # JSON.stringify drops the decimal point of an integral floating-point input.
            inputs = parameters.copy()
            for key, declaration in group.parameters.items():
                if declaration.type == "float" and type(inputs.get(key)) is int:
                    inputs[key] = float(inputs[key])
            batch = await preview_seed(
                SeedRequest(
                    template=path,
                    as_of_date=date.fromisoformat(day),
                    parameters=inputs,
                    resolver=sources,
                )
            )
            display = json.loads(encode_batch(batch))
            result["preview"] = dict(
                group=batch.task_group_id,
                date=day,
                parameters=dict(batch.parameters),
                tasks=display["tasks"],
            )
    return result


async def simulate_changes(
    files: dict[str, str],
    base: dict[str, str],
    selected: str = "",
    day: str = "",
    parameters: dict[str, Any] | None = None,
    parent: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Compare group closures on both sides, without registering a Seed.

    :param files: Proposed tree.
    :param base: Production snapshot.
    :param parent: Last committed tree, which may include another author's additions.
    :param selected: Optional group path.
    :param day: Business date.
    :param parameters: Typed preview inputs.
    :returns: Stable affected groups, input forms and optional task details.
    :raises ValueError: A group disappeared or was renamed by ID.
    :raises Exception: Invalid configuration or temporary workspace failure.
    """
    with TemporaryDirectory(prefix="seedrail-snapshot-") as folder:
        root = Path(folder).resolve()
        current = await inspect_tree(root / "draft", files, selected, day, parameters or {})
        groups = current["groups"]
        affected: set[str] = set()
        comparisons = {"base": base}
        if parent is not None and parent != base:
            comparisons["parent"] = parent
        for revision, tree in comparisons.items():
            previous = (await inspect_tree(root / revision, tree, "", "", {}))["groups"]
            if previous.keys() - groups.keys():
                raise ValueError("Disable a group instead of deleting its identity.")
            changes = {
                p.casefold() for p in tree.keys() | files.keys() if tree.get(p) != files.get(p)
            }
            for key, group in groups.items():
                reads = group["reads"] + previous.get(key, {}).get("reads", [])
                if changes.intersection(name.casefold() for name in reads):
                    affected.add(key)
        current["affected"] = sorted(affected)
        # Normalize the self-seeding command and avoid exposing temporary paths.
        stable: dict[str, Any] = json.loads(
            json.dumps(current, ensure_ascii=False).replace(
                json.dumps(str(root / "draft"), ensure_ascii=False)[1:-1], "<snapshot>"
            )
        )
        return stable


def serve_preview() -> None:
    """Handle a single private JSON pipe with no filesystem output contract.

    :returns: None. Exceptions reach only the parent process exit status.
    :raises Exception: Invalid input or unsuccessful simulation.
    """
    request = json.loads(sys.stdin.buffer.read())
    result = asyncio.run(simulate_changes(**request))
    sys.stdout.buffer.write(json.dumps(result, allow_nan=False).encode())
