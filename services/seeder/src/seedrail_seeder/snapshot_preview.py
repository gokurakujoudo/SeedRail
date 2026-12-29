"""Evaluate one self-contained group version in a private Seeder process."""

import asyncio
import json
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from lclang.config import ConfigDefinition, FileConfigResolver, load_config, parse_config
from lclang.lang import define_frame, to_source
from seedrail_contracts.dependency_order import DependencyCycle, iterate_targets
from seedrail_contracts.seed_batches import DuplicateInstanceKey, encode_batch

from .dependency_preview import preview_edges
from .group_references import CalendarContext
from .group_switch import read_switch
from .task_templates import CalendarUnavailable, preview_seed, resolve_business_calendar
from .template_declarations import read_group
from .template_formatting import format_template
from .template_inputs import PARAMETER_TYPES, BoundTemplate, SeedRequest, bind_inputs


async def simulate_group(
    template: str,
    source: str,
    day: str = "",
    parameters: dict[str, Any] | None = None,
    header_only: bool = False,
    expressions: dict[str, str] | None = None,
    forecast_end: str = "",
    history_end: str = "",
    filename: str = "",
    publications: dict[str, dict[str, Any]] | None = None,
    task_names: list[str] | None = None,
    include_seeder: bool = True,
    graph_only: bool = False,
) -> dict[str, Any]:
    """Inspect a single file and optionally simulate a business day without publication.

    :param template: Expected group ID. Only an import may discover it from the file.
    :param filename: Original import basename, never used to open a path.
    :param publications: Active calendar sources frozen by Management.
    :param include_seeder: Include the continuation when no manual subset is supplied.
    :param graph_only: Read candidate edges without validating commands or registering tasks.
    :param task_names: Explicit registration scope, resolved before building the graph.
    :param source: Exact version or private draft text.
    :param day: ISO business date, empty to inspect parameters only.
    :param history_end: Last business day for a complete historical comparison.
    :param forecast_end: Optional inclusive cutoff for read-only Grid projections.
    :param parameters: Non-sensitive scalar bindings for the selected day.
    :param expressions: LCL overrides evaluated with the requested business date.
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
        identity, enabled = read_switch(path, template or Path(filename).stem or " ")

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
        config = await load_config(path, resolver=resolver)
        group = await read_group(config, identity)
        if group.calendars:
            raise ValueError(f"Choose a built-in calendar for {template!r}.")
        metadata: dict[str, Any] = dict(
            enabled=True, parameters={k: v.model_dump() for k, v in group.parameters.items()}
        )
        metadata.update(
            identity_parameters=group.identity_parameters, task_names=[*group.tasks, "seeder"]
        )
        if not day:
            return metadata
        if task_names is None and (history_end or not include_seeder):
            task_names = list(group.tasks)

        async def simulate_day(day: str, history_end: str = "") -> dict[str, Any]:
            """Bind each date in its own frame using the loaded configuration.

            :param day: Business date for this independent set of expressions.
            :param history_end: Optional end date for the outer calendar walk.
            :returns: One simulation, an input diagnostic or a list of business days.
            :raises ValueError: The date, parameters or resolved tasks are invalid.
            """
            inputs = dict(parameters or {})
            async with define_frame(preset={"as_of_date": date.fromisoformat(day)}) as frame:
                for key, expression in (expressions or {}).items():
                    try:
                        value = await frame.evaluate(expression)
                    except Exception:
                        return dict(error="invalid_expression", parameter=key)
                    if (
                        key in inputs
                        or key not in group.parameters
                        or type(value) is not PARAMETER_TYPES[group.parameters[key].type]
                    ):
                        return dict(error="invalid_expression", parameter=key)
                    inputs[key] = value
            # JSON.stringify drops the decimal point of integral floating-point inputs.
            for key, declaration in group.parameters.items():
                if declaration.type == "float" and type(inputs.get(key)) is int:
                    inputs[key] = float(inputs[key])
            request = SeedRequest(
                template=path,
                as_of_date=date.fromisoformat(day),
                parameters=inputs,
                resolver=resolver,
                template_id=identity,
                context=CalendarContext(publications),
                task_names=tuple(task_names) if task_names is not None else None,
            )
            bound = bind_inputs(request, config, group)
            if graph_only:
                return await preview_edges(bound)
            if history_end:
                calendar = await resolve_business_calendar(bound, request.as_of_date)
                cursor = await calendar.this_or_next_bd(request.as_of_date)
                days: list[dict[str, Any]] = []
                while cursor <= date.fromisoformat(history_end):
                    report = await simulate_day(str(cursor))
                    if "error" in report:
                        return report
                    if report["preview"]["group"] != bound.task_group_id:
                        return dict(error="identity_changed")
                    days.append(report)
                    calendar = await resolve_business_calendar(bound, cursor)
                    cursor = await calendar.next_bd(cursor)
                return dict(days=days)
            if forecast_end:
                return await forecast_dates(bound, date.fromisoformat(forecast_end))
            try:
                batch = await preview_seed(bound)
            except CalendarUnavailable:
                return dict(
                    error="upstream_unavailable",
                    groups=sorted({f["template"] for f in request.context.failures}),
                    unavailable=request.context.failures,
                )
            result = dict(metadata)
            result["calendar_sources"] = list(request.context.observations.values())
            display = json.loads(
                encode_batch(batch).replace(
                    json.dumps(str(root), ensure_ascii=False)[1:-1], "<snapshot>"
                )
            )
            keys = {task.key for task in batch.tasks}
            result["warnings"] = [
                dict(task=task.task_id, target=key.task_instance_id, day=str(key.as_of_date))
                for task in batch.tasks
                for key in iterate_targets(task.depends)
                if key not in keys
            ]
            for observation in result["calendar_sources"]:
                observation["targets"] = [
                    w
                    for w in result["warnings"]
                    if w["target"].rsplit(".", 1)[0] == observation["group"]
                ]
            result["business_offsets"] = display["business_offsets"]
            result["seeder_calendar"] = to_source(
                config.definitions["seeder.business_calendar"].expression
            )
            result["preview"] = dict(
                group=batch.task_group_id,
                date=day,
                parameters=dict(batch.parameters),
                tasks=display["tasks"],
            )
            return result

        return await simulate_day(day, history_end)


MAX_FORECAST_TASKS = 2000


async def forecast_dates(bound: BoundTemplate, end: date) -> dict[str, Any]:
    """Evaluate future instance IDs and earliest handoffs without issuing a command.

    :param bound: Frozen publication, inputs and first target of a real Seeder.
    :param end: Inclusive date bound for this interval.
    :returns: Ordered projected days and a flag if the display budget was reached.
    :raises ValueError: The template or a future expression cannot be evaluated.
    """
    days: list[dict[str, Any]] = []
    count = 0
    request = bound.request
    while request.as_of_date <= end:
        batch = await preview_seed(replace(bound, request=request))
        seeder = next(t for t in batch.tasks if t.task_id == "seeder")
        count += len(batch.tasks)
        if count > MAX_FORECAST_TASKS:
            return dict(days=days, truncated=True)
        offsets = {d: (n, closed) for d, n, closed in batch.business_offsets}
        timing: dict[str, Any] = {}
        for task in batch.tasks:
            stamp = task.not_before
            local_day = str(stamp.astimezone().date()) if stamp else ""
            offset, holiday = offsets.get(local_day, (None, False))
            timing[task.key.task_instance_id] = dict(
                not_before=stamp.isoformat() if stamp else None, offset=offset, holiday=holiday
            )
        days.append(
            dict(
                day=str(request.as_of_date),
                group=batch.task_group_id,
                timing=timing,
                names=[task.key.task_instance_id for task in batch.tasks],
                parents={
                    task.key.task_instance_id: [
                        dict(task_instance_id=key.task_instance_id, as_of_date=str(key.as_of_date))
                        for key in sorted(set(iterate_targets(task.depends)))
                    ]
                    for task in batch.tasks
                },
                seeder=seeder.key.task_instance_id,
                not_before=str(seeder.not_before),
                paused=seeder.initial_state == "Paused",
                skipped=seeder.skip_when,
            )
        )
        request = replace(request, as_of_date=date.fromisoformat(seeder.argv[-1]))
    return dict(days=days, truncated=False)


def evaluate_payload(payload: bytes) -> bytes:
    """Evaluate one JSON document without retaining request or frame state.

    :param payload: One UTF-8 request, including the caller's immutable snapshot.
    :returns: Encoded preview or a classified graph error.
    :raises Exception: Invalid input or unsuccessful simulation.
    """
    request = json.loads(payload)
    try:
        result = (
            format_template(request["source"])
            if request.get("format_only")
            else asyncio.run(simulate_group(**request))
        )
    except ValueError as exc:
        if isinstance(exc.__cause__, DependencyCycle):
            result = dict(error="dependency_cycle")
        elif isinstance(exc, DuplicateInstanceKey):
            result = dict(error="duplicate_instance_key")
        else:
            raise
    return json.dumps(result, allow_nan=False).encode()


def serve_preview() -> None:
    """Handle one private JSON pipe and never export an importable Seed.

    :returns: None. The caller receives the simulation on standard output.
    :raises Exception: Invalid input or unsuccessful simulation.
    """
    sys.stdout.buffer.write(evaluate_payload(sys.stdin.buffer.read()))
