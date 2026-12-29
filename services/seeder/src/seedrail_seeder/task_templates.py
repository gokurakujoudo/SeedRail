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

from .dependency_expressions import LocalTasks, OutcomeCatalog, combine_terms, read_condition
from .dependency_validation import check_siblings
from .group_references import ACTIVE_CALENDARS, GroupCatalog
from .request_arguments import read_request
from .template_inputs import (
    BoundTemplate,
    SeedRequest,
    bind_template,
    make_instant,
)


class CalendarUnavailable(ValueError):
    """Identify an incomplete simulation only after all known edges have been checked."""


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


async def task_bindings(
    bound: BoundTemplate, task_id: str, calendar: BDCalendar
) -> tuple[dict[str, object], date]:
    """Supply identical task-local bindings for graph inspection and registration.

    :param bound: Validated parameters and calendar-independent definitions.
    :param task_id: Local task name or the continuation.
    :param calendar: Group business calendar.
    :returns: Fresh frame values and the date for checking the continuation.
    :raises Exception: The next business date is unavailable.
    """
    day = bound.request.as_of_date
    rolling = task_id == "seeder"
    preset: dict[str, object] = {
        **bound.values,
        "task_group_template_id": bound.group.task_group_template_id,
        "tasks": LocalTasks(bound.task_group_id, day, tuple(bound.group.tasks)),
        "groups": GroupCatalog(day),
        "status": OutcomeCatalog(),
        "at_least": partial(combine_terms, "AT_LEAST_N"),
        "exactly": partial(combine_terms, "EXACTLY_N"),
        "task_id": task_id,
        "task_group_id": bound.task_group_id,
        "as_of_date": day,
        "at_time": make_instant,
        "duration": timedelta,
        "calendar_book": bound.calendars,
        "seeder.business_calendar": calendar,
    }
    next_day = day
    if rolling:
        next_day = await calendar.next_bd(day)

        def seed_successor(target: date) -> list[str]:
            """Build the managed command without exposing the request object as an argument.

            :param target: Computed next business day.
            :returns: Validated CLI tokens.
            :raises ValueError: The target day does not advance.
            """
            return build_command(bound, target)

        preset.update(
            business_calendar=calendar,
            next_seeder_date=next_day,
            seed_next=seed_successor,
        )
    return preset, next_day


async def resolve_task(bound: BoundTemplate, task_id: str, calendar: BDCalendar) -> TaskSpec:
    """Evaluate a task or the unique continuation against an independent LCL frame.

    :param bound: Parsed request and effective parameter values.
    :param task_id: Local task name or the reserved seeder.
    :param calendar: Group calendar evaluated once in the Seeder's identity scope.
    :returns: Frozen definition with a concrete business date.
    :raises ValueError: Evaluation failed or a continuation could change the command.
    """
    day = bound.request.as_of_date
    rolling = task_id == "seeder"
    prefix = "seeder." if rolling else f"tasks.{task_id}."
    field = "seeder.business_calendar" if rolling else prefix + "argv"
    try:
        preset, next_day = await task_bindings(bound, task_id, calendar)
        async with bound.config.to_frame(preset=preset) as frame:
            options = bound.group.seeder if rolling else bound.group.tasks[task_id]
            key = InstanceKey(f"{bound.task_group_id}.{task_id}", day)
            fields: dict[str, object] = {}
            for local in options:
                if local == "business_calendar":
                    continue
                field = prefix + local
                try:
                    value = await frame.get(field)
                except Exception:
                    context = bound.request.context
                    if local != "depends" or not context.unavailable:
                        raise
                    # Validate all remaining fields and tasks. Never publish a partial graph.
                    fields["depends"] = await check_siblings(
                        frame, bound.config.definitions[field].expression, context, task_id
                    )
                    continue
                fields[local] = read_condition(value) if local == "depends" else value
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


async def resolve_business_calendar(bound: BoundTemplate, day: date) -> BDCalendar:
    """Resolve the current continuation's calendar independently of its command.

    :param bound: Group with validated identity parameters and fixed calendar tables.
    :param day: Business date used by this iteration of the continuation.
    :returns: The group's business calendar evaluated for that day.
    :raises ValueError: The expression does not produce a business calendar.
    :raises Exception: Evaluation of a calendar dependency failed.
    """
    # Scoped aliases can defer a field lookup until a function is called. Never
    # provide those fields with a vendor or another non-identity parameter.
    async with bound.config.to_frame(
        preset={
            **{name: bound.values[name] for name in bound.group.identity_parameters},
            "task_group_id": bound.task_group_id,
            "task_group_template_id": bound.group.task_group_template_id,
            "task_id": "seeder",
            "as_of_date": day,
            "calendar_book": bound.calendars,
        }
    ) as cal_frame:
        try:
            calendar = await cal_frame.get("seeder.business_calendar")
        except Exception as exc:
            raise ValueError(
                f"Check seeder.business_calendar in {bound.task_group_id}. "
                f"Only identity parameters are available. {exc}"
            ) from exc
    if not isinstance(calendar, BDCalendar):
        raise ValueError(
            f"Check seeder.business_calendar in {bound.task_group_id} for {day}. "
            f"Use an LCL calendar such as calendars.ALL_WEEKDAYS. Received {calendar!r}."
        )
    return calendar


async def preview_seed(request: SeedRequest | BoundTemplate) -> SeedBatch:
    """Resolve a complete request without publishing a file or invoking commands.

    :param request: A standalone request or an already bound snapshot for this day.
    :returns: Stable snapshot with a content label for tracing replays.
    :raises CalendarUnavailable: Some dependency dates cannot be calculated.
    :raises ValueError: Configuration, graph or task validation failed.
    """
    snapshot = None
    if isinstance(request, BoundTemplate):
        snapshot, request = request, request.request
    try:
        bound = snapshot or await bind_template(request)
        # A misplaced exit policy could silently allow every exit code.
        for path in bound.config.definitions:
            owner, _, option = path.partition(".")
            if owner in bound.group.tasks and option in TaskTemplate.model_fields.keys() | {
                "business_calendar",
                "task_instance_id_template",
            }:
                raise ValueError(f"Move {path} to tasks.{path} in {request.template}.")
        names = (*bound.group.tasks, "seeder")
        selection = request.task_names if request.task_names is not None else names
        if not selection or len(set(selection)) != len(selection) or set(selection) - set(names):
            raise ValueError(
                f"Select distinct declared tasks from {names!r} for {bound.task_group_id}."
            )
        request.context.failures.clear()
        request.context.unavailable.clear()
        calendar = await resolve_business_calendar(bound, request.as_of_date)
        # A declaration takes precedence over a host preset. Substitute the
        # resolved calendar so a consumer's task_id cannot change the lookup.
        bound = bound.without_calendar()
        with ACTIVE_CALENDARS.set(request.context):
            tasks = [
                await resolve_task(bound, name, calendar) for name in names if name in selection
            ]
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
        if request.context.failures:
            raise CalendarUnavailable(f"Missing dependency calendars in {bound.task_group_id}.")
        return replace(batch, seed_id=sha256(encode_batch(batch).encode()).hexdigest())
    except CalendarUnavailable:
        raise
    except Exception as exc:
        raise ValueError(f"Cannot seed {request.template} for {request.as_of_date}. {exc}") from exc
