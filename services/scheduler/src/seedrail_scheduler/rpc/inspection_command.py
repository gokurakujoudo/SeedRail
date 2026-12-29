"""Compare local service settings, inspect a running journal, or verify an offline copy."""

import json
import sys
from pathlib import Path
from typing import cast

import httpx
from lclang.cli import CliContext, CliResult, ParameterDoc, cli
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from seedrail_contracts.rpc_messages import SchedulerSettings, ServiceAddress, WorkerSettings
from seedrail_contracts.rpc_transport import send_message
from seedrail_scheduler.store.snapshot_inspection import (
    SnapshotError,
    inspect_snapshot,
    snapshot_reference,
)


class WorkerReading(BaseModel):
    """Accept just the non-sensitive status fields of one Worker heartbeat."""

    connected: bool
    fresh: bool
    clear: bool
    pending: int | None
    scheduler_port: int | None


class JournalReading(BaseModel):
    """Summarize the stored history, excluding subscription names and tasks."""

    schema_version: int = Field(alias="schema")
    revision: int
    tasks: int
    executions: int
    frames: int
    pending_events: int


class ServiceReading(BaseModel):
    """Describe one read of a live Scheduler, without a shutdown guarantee."""

    model_config = ConfigDict(strict=True)
    source: str = Field(pattern=r"^[0-9a-f]{32}$")
    release: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    loaded_port: int
    paused: bool
    frame: int
    bookings: int
    drained: bool
    workers: dict[str, WorkerReading]
    history: JournalReading


async def read_service(peer: Path) -> ServiceReading:
    """Use a separately supplied maintenance identity for one GET only.

    :param peer: Private operator file. Never take a peer address from a file under test.
    :returns: Allowlisted fields for the authenticated read.
    :raises OSError: Operator configuration could not be read.
    :raises ValueError: Configuration or status is invalid.
    :raises httpx.HTTPError: The local Scheduler rejected or could not serve the request.
    """
    address = ServiceAddress.model_validate_json(peer.read_bytes())
    async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
        result = await send_message(client, address, "maintenance/inspection", None)
        return ServiceReading.model_validate_json(result.content)


_DOCUMENT = TypeAdapter(dict[str, object])
_WORKERS = TypeAdapter(dict[str, dict[str, object]])
_PORT = TypeAdapter[int](ServiceAddress.model_fields["port"].rebuild_annotation())
_NAME = TypeAdapter[str](WorkerSettings.model_fields["name"].rebuild_annotation())
_SILENCE = SchedulerSettings.model_fields["silence"]
_INTERVAL = WorkerSettings.model_fields["interval"]


def _select_field[T](adapter: TypeAdapter[T], raw: object) -> T | None:
    """Keep malformed fields out of the report without hiding other routing conflicts.

    :param adapter: Contract for a single field.
    :param raw: Untrusted value read from a file.
    :returns: A checked value or an unknown field.
    """
    try:
        return adapter.validate_python(raw, strict=True)
    except ValueError:
        return None


def _read_role(path: Path | None) -> dict[str, object] | None:
    """Read one private file once, without starting a service or printing raw input.

    :param path: Requested role file, if supplied.
    :returns: The parsed object or no evidence.
    """
    try:
        return _DOCUMENT.validate_json(path.read_bytes()) if path else None
    except OSError, ValueError:
        return None


def compare_settings(options: dict[str, str], status: ServiceReading | None) -> dict[str, object]:
    """Compare Scheduler targets and the return address of a single selected Worker.

    :param options: Requested file paths, possibly incomplete.
    :param status: Optional independent live observation.
    :returns: Field-level evidence, gaps and the comparison result.
    """
    roles = ("scheduler", "worker", "management")
    paths = {role: Path(options[role]).resolve() if role in options else None for role in roles}
    scheduler, worker, management = (_read_role(paths[role]) for role in roles)
    rows: list[dict[str, object]] = []

    def record_field(
        role: str,
        field: str,
        saved: object,
        observed: object = None,
        default: object = None,
    ) -> None:
        """Label file values and contract defaults independently of live evidence.

        :param role: Service owning the file.
        :param field: Public field identifier.
        :param saved: Validated explicit value.
        :param observed: Independently measured runtime value, when available.
        :param default: Contract value only when a readable file omits the field.
        :returns: None.
        """
        origin = "file" if saved is not None else "default" if default is not None else "unknown"
        path = paths[role]
        rows.append(
            dict(
                service=role,
                path=str(path) if path else None,
                field=field,
                origin=origin,
                saved=saved,
                default=default,
                observed=observed,
            )
        )

    allowed = _select_field(_WORKERS, (scheduler or {}).get("workers"))
    name = _select_field(_NAME, (worker or {}).get("name"))
    destination = _select_field(_DOCUMENT, (management or {}).get("scheduler"))
    listener = _select_field(_PORT, (scheduler or {}).get("port"))
    target = _select_field(_PORT, (worker or {}).get("scheduler_port"))
    desk = _select_field(_PORT, (destination or {}).get("port"))
    node = _select_field(_PORT, (worker or {}).get("port"))
    address = (allowed or {}).get(name or "", {})
    callback = _select_field(_PORT, address.get("port"))
    loaded = status.loaded_port if status else None
    pulse = status.workers.get(name) if status and name else None
    fresh = pulse is not None and pulse.fresh
    live_target = pulse.scheduler_port if pulse and fresh else None
    record_field("scheduler", "port", listener, loaded)
    record_field("worker", "scheduler_port", target, live_target)
    record_field("management", "scheduler.port", desk)
    record_field("scheduler", "workers", sorted(allowed) if allowed is not None else None)
    record_field("worker", "name", name, name if fresh else None)
    record_field("scheduler", "workers[name].port", callback)
    record_field("worker", "port", node)
    for role, document, key, contract in (
        ("scheduler", scheduler, "silence", _SILENCE),
        ("worker", worker, "interval", _INTERVAL),
    ):
        adapter = TypeAdapter[float](contract.rebuild_annotation())
        saved = _select_field(adapter, (document or {}).get(key))
        default = contract.default if document is not None and key not in document else None
        record_field(role, key, saved, default=default)

    targets = {listener, target, desk, loaded, live_target} - {None}
    callbacks = {node, callback} - {None}
    # The maintenance list includes historical Workers. Absence rules out a
    # configured name, but only a fresh heartbeat can confirm a running Worker.
    conflict = (
        len(targets) > 1
        or len(callbacks) > 1
        or bool(targets & callbacks)
        or (name is not None and allowed is not None and name not in allowed)
        or (name is not None and status is not None and pulse is None)
    )
    unavailable = "peer" in options and status is None
    missing = unavailable or any(row["origin"] == "unknown" for row in rows)
    finding = "conflict" if conflict else "unknown" if missing else "consistent_files"
    observation = "unavailable" if unavailable else "observed" if status else "not_requested"
    return dict(finding=finding, files=rows, observation=observation, loaded=loaded)


MODES = {
    "settings": {"scheduler", "worker", "management", "peer"},
    "status": {"peer"},
    "reference": {"database", "source", "revision"},
    "snapshot": {"database", "reference"},
}


@cli.command(
    "inspect",
    "Inspect local settings or check a stopped Scheduler copy without dispatch.",
    parameter_docs=(
        ParameterDoc("mode", str, True, "Choose settings, status, reference or snapshot."),
        ParameterDoc("scheduler", str, False, "Saved Scheduler settings for comparison."),
        ParameterDoc("worker", str, False, "Saved Worker settings for comparison."),
        ParameterDoc("management", str, False, "Saved Management settings for comparison."),
        ParameterDoc("peer", str, False, "Independent maintenance peer for a read-only query."),
        ParameterDoc("database", str, False, "Stopped original for reference, copy for snapshot."),
        ParameterDoc("source", str, False, "Verified original database identity."),
        ParameterDoc("revision", int, False, "Last committed revision, not the pause frame."),
        ParameterDoc("reference", str, False, "Manifest captured separately on the stopped host."),
    ),
)
async def inspect_local(context: CliContext) -> CliResult:
    """Keep live observation and offline replay mutually exclusive.

    :param context: Options parsed by the lclang command group.
    :returns: A checked observation, a conflict or the reason verification is incomplete.
    """
    mode = str(await context.frame.get("mode"))
    keys = context.raw_params.overrides.keys() - {"mode"}
    if mode not in MODES or keys - MODES[mode] or (mode != "settings" and MODES[mode] - keys):
        return CliResult.fail("Check inspect mode and the corresponding input files.")
    if context.dryrun:
        return CliResult.success(f"Would inspect {mode} without dispatch.")
    options = {name: str(await context.frame.get(name)) for name in keys}
    try:
        result: dict[str, object]
        if mode == "reference":
            result = snapshot_reference(
                Path(options["database"]), options["source"], int(options["revision"])
            )
        elif mode == "snapshot":
            manifest = json.loads(Path(options["reference"]).read_bytes())
            if not isinstance(manifest, dict):
                return CliResult.fail("Expected a stopped Scheduler reference object.")
            result = inspect_snapshot(Path(options["database"]), cast(dict[str, object], manifest))
        elif mode == "status":
            result = (await read_service(Path(options["peer"]))).model_dump(by_alias=True)
        else:
            try:
                live = await read_service(Path(options["peer"])) if "peer" in options else None
            except OSError, ValueError, httpx.HTTPError:
                live = None
            result = compare_settings(options, live)
    except SnapshotError as error:
        return CliResult.fail(str(error))
    except OSError, ValueError, httpx.HTTPError:
        return CliResult.fail(
            f"Unknown {mode} state. Check the local inputs and authorized endpoint."
        )
    sys.stdout.write(json.dumps(result) + "\n")
    if mode == "settings" and result["finding"] != "consistent_files":
        return CliResult.fail("Check the Worker name, ports and heartbeat settings.")
    return CliResult.success("")
