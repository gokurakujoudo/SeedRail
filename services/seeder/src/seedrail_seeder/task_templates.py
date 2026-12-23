"""Resolve each task in an independent lclang Frame and freeze the resulting batch."""

import json
from dataclasses import replace
from datetime import date, timedelta
from functools import partial
from hashlib import sha256
from pathlib import Path

from lclang.utils import to_ymd
from lclang.utils.calendar import BDCalendar, DayType
from seedrail_contracts.dependency_order import iterate_targets, order_tasks
from seedrail_contracts.seed_batches import SeedBatch, encode_batch
from seedrail_contracts.task_definitions import (
    InstanceKey,
    TaskSpec,
)
from seedrail_contracts.template_fields import TaskTemplate as TaskTemplate

from .request_arguments import read_request
from .template_inputs import (
    BoundTemplate,
    SeedRequest,
    bind_template,
    make_instant,
    resolve_parameters,
)


def build_command(bound: BoundTemplate, day: date, output: object) -> list[str]:
    """Render a future invocation without recursively resolving another group.

    :param bound: Current template and effective parameters.
    :param day: Future business date chosen by the task's expression.
    :param output: Destination for the next file.
    :returns: Argument vector preserving the original scalar types.
    :raises ValueError: The requested date does not advance or the output is missing.
    """
    if (
        type(day) is not date
        or day <= bound.request.as_of_date
        or not isinstance(output, str)
        or not output.strip()
    ):
        raise ValueError(
            f"Choose an output file and a date after {bound.request.as_of_date} for {bound.task_group_id}. Received {day!r}, {output!r}."
        )
    command = [
        "seedrail-seeder",
        "seed",
        "--as-of",
        to_ymd(day),
        "-o",
        "template",
        str(bound.request.template.resolve()),
        "-o",
        "output",
        output,
    ]
    for key, value in sorted(bound.values.items()):
        command.extend(["-o", f"parameters.{key}", json.dumps(value, ensure_ascii=False)])
    return command


async def resolve_task(bound: BoundTemplate, task_id: str) -> TaskSpec:
    """Resolve the task calendar before evaluating its ID, dependencies and arguments.

    :param bound: Parsed request and literal arguments.
    :param task_id: Task section selected by the group.
    :returns: Frozen task with a concrete business date.
    :raises ValueError: Evaluation failed or the selected calendar cannot answer.
    """
    day = bound.request.as_of_date
    preset: dict[str, object] = {
        **bound.values,
        "task_id": task_id,
        "task_group_id": bound.task_group_id,
        "as_of_date": day,
        "at_time": make_instant,
        "duration": timedelta,
        "seed_next": partial(build_command, bound),
    }
    prefix = f"tasks.{task_id}."
    field = prefix + "business_calendar"
    name: object = None
    try:
        async with bound.config.to_frame(preset=preset) as frame:
            name = await frame.get(field)
        if isinstance(name, BDCalendar):
            calendar = name
            name = calendar.calendar_id
        elif isinstance(name, str) and name in bound.calendars:
            calendar = bound.calendars[name]
        else:
            raise ValueError(
                f"{field} needs a calendar. Use an expression such as calendars.ALL_WEEKDAYS "
                f"without quotes. Received {name!r}."
            )
        if await calendar.get_day_type(day) == DayType.Undefined:
            raise ValueError(f"Calendar {name!r} does not define {day}.")
        preset["business_calendar"] = calendar
        async with bound.config.to_frame(preset=preset) as frame:
            field = prefix + "task_instance_id_template"
            rendered = await frame.get(field)
            if not isinstance(rendered, str):
                raise ValueError(f"Expected a string ID. Received {rendered!r}.")
            key = InstanceKey(rendered, day)
            fields: dict[str, object] = {}
            for local in bound.group.tasks[task_id]:
                if local not in {"business_calendar", "task_instance_id_template"}:
                    field = prefix + local
                    fields[local] = await frame.get(field)
        field = f"tasks.{task_id}"
        task = TaskTemplate.model_validate(fields)
        if Path(task.argv[0]).name.lower() in {"seedrail-seeder", "seedrail-seeder.exe"}:
            if task.argv[1:2] != ["seed"]:
                raise ValueError("Use seedrail-seeder seed to export a template.")
            options = read_request(task.argv[2:])
            if options.output is None or options.output.resolve() == options.template.resolve():
                raise ValueError("Use seed_next with a separate output file.")
            if options.template.resolve() == bound.request.template.resolve():
                if options.as_of_date <= day:
                    raise ValueError(f"Self-seeding must advance past {day}.")
                names = {name.split(".")[0] for name in bound.config.definitions}
                resolve_parameters(bound.group, names, options.parameters)
        return task.build_definition(key, task_id, name)
    except Exception as exc:
        raise ValueError(
            f"Cannot resolve {bound.task_group_id}.{task_id} for {day} using calendar {name!r}. Check {field}. {exc}"
        ) from exc


async def preview_seed(request: SeedRequest) -> SeedBatch:
    """Resolve a complete request without publishing a file or invoking commands.

    :param request: Template reference, business date and scalar bindings.
    :returns: Stable snapshot with a content label for tracing replays.
    :raises ValueError: Configuration, graph or task validation failed.
    """
    try:
        bound = await bind_template(request)
        # A misplaced exit policy could silently allow every exit code.
        for path in bound.config.definitions:
            owner, _, option = path.partition(".")
            if owner in bound.group.tasks and option in TaskTemplate.model_fields.keys() | {
                "business_calendar",
                "task_instance_id_template",
            }:
                raise ValueError(f"Move {path} to tasks.{path} in {request.template}.")
        tasks = [await resolve_task(bound, name) for name in bound.group.tasks]
        batch = SeedBatch(
            1,
            "preview",
            request.as_of_date,
            bound.group.task_group_template_id,
            bound.task_group_id,
            str(request.template.resolve()),
            tuple(bound.values.items()),
            tuple(tasks),
        )
        order_tasks({task.key: frozenset(iterate_targets(task.depends)) for task in batch.tasks})
        return replace(batch, seed_id=sha256(encode_batch(batch).encode()).hexdigest())
    except Exception as exc:
        raise ValueError(f"Cannot seed {request.template} for {request.as_of_date}. {exc}") from exc
