"""Resolve each task in an independent lclang Frame and freeze the resulting batch."""

from dataclasses import replace
from datetime import date, timedelta
from functools import partial
from hashlib import sha256
from pathlib import Path

from lclang.utils import to_ymd
from lclang.utils.calendar import BDCalendar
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
)


def build_command(bound: BoundTemplate, day: date) -> list[str]:
    """Describe a future managed handoff without opening any file.

    :param bound: Validated group with its original business date.
    :param day: Target date chosen by the Seeder calendar.
    :returns: The native Seeder command for one authorized continuation.
    :raises ValueError: The requested business date does not advance.
    """
    if type(day) is not date or day <= bound.request.as_of_date:
        raise ValueError(
            f"Choose a date after {bound.request.as_of_date} for {bound.task_group_id}. Received {day!r}."
        )
    return ["seedrail-seeder", "advance", "--as-of", to_ymd(day)]


async def resolve_task(bound: BoundTemplate, task_id: str) -> TaskSpec:
    """Evaluate a task or the unique continuation against an independent LCL frame.

    :param bound: Parsed request and effective parameter values.
    :param task_id: Local task name or the reserved seeder.
    :returns: Frozen definition with a concrete business date.
    :raises ValueError: Evaluation failed or a continuation could change the command.
    """
    day = bound.request.as_of_date
    rolling = task_id == "seeder"
    preset: dict[str, object] = {
        **bound.values,
        "task_id": task_id,
        "task_group_id": bound.task_group_id,
        "as_of_date": day,
        "at_time": make_instant,
        "duration": timedelta,
        "calendar_book": bound.calendars,
    }
    prefix = "seeder." if rolling else f"tasks.{task_id}."
    field = prefix + "task_instance_id_template"
    try:
        next_day = day
        if rolling:
            field = "seeder.business_calendar"
            async with bound.config.to_frame(preset=preset) as calendar_frame:
                calendar = await calendar_frame.get(field)
            if not isinstance(calendar, BDCalendar):
                raise ValueError(
                    f"Use an LCL calendar such as calendars.ALL_WEEKDAYS. Received {calendar!r}."
                )
            next_day = await calendar.next_bd(day)
            preset.update(
                business_calendar=calendar,
                next_seeder_date=next_day,
                seed_next=partial(build_command, bound),
            )
        rendered: object
        async with bound.config.to_frame(preset=preset) as frame:
            if rolling:
                rendered = "seeder." + bound.task_group_id
                options = tuple(n for n in bound.group.seeder if n != "business_calendar")
            else:
                async with bound.config.to_frame(
                    preset={k: v for k, v in preset.items() if k != "as_of_date"}
                ) as id_frame:
                    rendered = await id_frame.get(field)
                options = bound.group.tasks[task_id]
                if not isinstance(rendered, str) or rendered.startswith("seeder."):
                    raise ValueError(
                        f"Expected a string ID outside seeder.*. Received {rendered!r}."
                    )
            key = InstanceKey(rendered, day)
            fields: dict[str, object] = {}
            for local in options:
                if not rolling and local == "task_instance_id_template":
                    continue
                field = prefix + local
                fields[local] = await frame.get(field)
        field = prefix.rstrip(".")
        if rolling:
            fields.setdefault("expected_exit_codes", [0])
        task = TaskTemplate.model_validate(fields)
        if rolling:
            if task.not_before is None or (day - task.not_before.date()).days > 30:
                raise ValueError(f"Set seeder.not_before no more than 30 days before {day}.")
            if (
                list(task.argv) != build_command(bound, next_day)
                or task.env
                or task.cwd
                or tuple(task.expected_exit_codes or ()) != (0,)
            ):
                raise ValueError(
                    "Use seeder.argv: seed_next(next_seeder_date) with exit code 0 and no environment or working directory override."
                )
        elif Path(task.argv[0]).name.lower() in {"seedrail-seeder", "seedrail-seeder.exe"}:
            if task.argv[1:2] != ["seed"]:
                raise ValueError("Use seeder.argv for the managed template continuation.")
            other = read_request(task.argv[2:])
            if other.output is None or other.template.resolve() == bound.request.template.resolve():
                raise ValueError(
                    "Use seeder.argv with seed_next for this template. Other exports need a separate output file."
                )
        return task.build_definition(key, task_id)
    except Exception as exc:
        raise ValueError(
            f"Cannot resolve {bound.task_group_id}.{task_id} for {day}. Check {field}. {exc}"
        ) from exc


async def calculate_offsets(
    tasks: list[TaskSpec], day: date, calendar: BDCalendar
) -> tuple[tuple[str, int, bool], ...]:
    """Count group workdays for possible local dates near each UTC timestamp.

    :param tasks: Evaluated business definitions.
    :param day: Unshifted business date.
    :param calendar: Calendar used by the group continuation.
    :returns: Local date, signed workday count and holiday marker within ten years.
    """
    targets = {
        task.not_before.date() + timedelta(days=i)
        for task in tasks
        if task.not_before
        for i in (-1, 0, 1)
    }
    # Freeze the navigation window before a later template revision can change the calendar.
    for move in (calendar.prev_bd, calendar.next_bd):
        cursor = day
        for _ in range(5):
            cursor = await move(cursor)
            targets.add(cursor)
    result: list[tuple[str, int, bool]] = []
    for target in sorted(targets):
        distance = (target - day).days
        if abs(distance) > 3660:
            continue
        step = 1 if distance >= 0 else -1
        offset = 0
        for i in range(step, distance + step, step):
            current = day + timedelta(days=i)
            if await calendar.this_or_next_bd(current) == current:
                offset += step
        result.append((str(target), offset, await calendar.this_or_next_bd(target) != target))
    return tuple(result)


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
        tasks = [await resolve_task(bound, name) for name in (*bound.group.tasks, "seeder")]
        async with bound.config.to_frame(
            preset={
                **bound.values,
                "task_group_id": bound.task_group_id,
                "task_id": "seeder",
                "as_of_date": request.as_of_date,
                "calendar_book": bound.calendars,
            }
        ) as cal_frame:
            calendar = await cal_frame.get("seeder.business_calendar")
        assert isinstance(calendar, BDCalendar)
        offsets = await calculate_offsets(tasks, request.as_of_date, calendar)
        batch = SeedBatch(
            1,
            "preview",
            request.as_of_date,
            bound.group.task_group_template_id,
            bound.task_group_id,
            str(request.template.resolve()),
            tuple(bound.values.items()),
            tuple(tasks),
            business_offsets=offsets,
        )
        order_tasks({task.key: frozenset(iterate_targets(task.depends)) for task in batch.tasks})
        return replace(batch, seed_id=sha256(encode_batch(batch).encode()).hexdigest())
    except Exception as exc:
        raise ValueError(f"Cannot seed {request.template} for {request.as_of_date}. {exc}") from exc
