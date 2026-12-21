"""Load a task group once and bind typed request values without source interpolation."""

from dataclasses import dataclass
from datetime import date, datetime, time
from math import isfinite
from pathlib import Path
from typing import Literal

from lclang.config import Config, load_config
from lclang.utils.calendar import (
    ALL_DAYS,
    ALL_WEEKDAYS,
    BDCalendar,
    CalendarID,
    DayType,
    HardcodedBDCalendar,
)
from pydantic import BaseModel, ConfigDict, Field
from seedrail_contracts.seed_batches import ParameterValue


@dataclass(frozen=True, kw_only=True)
class SeedRequest:
    """Describe a preview or export for a specific business date.

    :param template: Group configuration path.
    :param as_of_date: Requested business date, including historical dates.
    :param parameters: Literal values supplied by the caller.
    :param output: Export destination, absent for preview.
    """

    template: Path
    as_of_date: date
    parameters: dict[str, ParameterValue]
    output: Path | None = None


class ParameterSpec(BaseModel):
    """Declare a scalar parameter and an optional non-null default."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    type: Literal["str", "bool", "int", "float"]
    default: ParameterValue | None = None


class GroupTemplate(BaseModel):
    """Declare task sections and optionally describe named trading calendars."""

    model_config = ConfigDict(extra="forbid", strict=True)
    task_group_id: str
    tasks: list[str] = Field(min_length=1)
    parameters: dict[str, ParameterSpec]
    calendars: dict[str, dict[str, str]]


@dataclass(frozen=True, kw_only=True)
class BoundTemplate:
    """Hold one immutable configuration with request-local inputs.

    :param request: Invocation and target file.
    :param config: Parsed lclang configuration shared only within this request.
    :param group: Group declarations.
    :param values: Validated values after applying defaults.
    :param calendars: Named date policies available to task sections.
    """

    request: SeedRequest
    config: Config
    group: GroupTemplate
    values: dict[str, ParameterValue]
    calendars: dict[str, BDCalendar]


def make_instant(day: date, clock: str) -> datetime:
    """Combine a business date and a local time with its explicit UTC offset.

    :param day: Date selected by the task calendar.
    :param clock: ISO time such as 17:00+08:00.
    :returns: Local instant. The task contract rejects missing offsets.
    :raises ValueError: The clock string is invalid.
    """
    return datetime.combine(day, time.fromisoformat(clock))


def build_calendars(group: GroupTemplate) -> dict[str, BDCalendar]:
    """Build finite calendars without treating gaps as holidays.

    :param group: Named date classifications declared by the configuration.
    :returns: Built-in and explicitly bounded calendars.
    :raises ValueError: A calendar is empty, incomplete, ambiguous or invalid.
    """
    result: dict[str, BDCalendar] = {"weekdays": ALL_WEEKDAYS, "all_days": ALL_DAYS}
    for name, entries in group.calendars.items():
        dates = {date.fromisoformat(k): DayType(v) for k, v in entries.items()}
        if (
            not dates
            or not name.strip()
            or name in result
            or DayType.Undefined in dates.values()
            or (max(dates) - min(dates)).days + 1 != len(dates)
            or len(dates) != len(entries)
        ):
            raise ValueError(
                f"Calendar {name!r} needs a unique name and one BusinessDay or Holiday entry per date in its range."
            )
        result[name] = HardcodedBDCalendar(CalendarID(name), dates)
    return result


HOST_NAMES = {"business_calendar", "task_id", "as_of_date", "seed_next", "at_time", "duration"}
PARAMETER_TYPES = {"str": str, "int": int, "bool": bool, "float": float}


async def bind_template(request: SeedRequest) -> BoundTemplate:
    """Load declarations and validate all names and values before task evaluation.

    :param request: Explicit template path, date and parameter bindings.
    :returns: Independent context for one preview or export.
    :raises ValueError: A definition is missing, ambiguous or incompatible with the request.
    :raises Exception: lclang cannot load a source or evaluate a declaration.
    """
    if type(request.as_of_date) is not date:
        raise ValueError(
            f"Provide a business date for {request.template}. Received {request.as_of_date!r}."
        )
    config = await load_config(request.template)
    names = {name.split(".")[0] for name in config.definitions}
    if conflicts := names & HOST_NAMES:
        raise ValueError(f"Remove reserved bindings {sorted(conflicts)} from {request.template}.")
    async with config.to_frame() as frame:
        group = GroupTemplate.model_validate(
            {
                "task_group_id": await frame.get("task_group_id"),
                "tasks": await frame.get("tasks"),
                "parameters": await frame.get("parameters", {}),
                "calendars": await frame.get("calendars")
                if "calendars" in config.definitions
                else {},
            }
        )
    if (
        not group.task_group_id.strip()
        or len(set(group.tasks)) != len(group.tasks)
        or any(not name.isidentifier() for name in group.tasks)
    ):
        raise ValueError(
            f"Check the group name and unique task sections in {request.template}. Received {group.tasks!r}."
        )
    values = resolve_parameters(group, names, request.parameters)
    return BoundTemplate(
        request=request, config=config, group=group, values=values, calendars=build_calendars(group)
    )


def resolve_parameters(
    group: GroupTemplate, names: set[str], parameters: dict[str, ParameterValue]
) -> dict[str, ParameterValue]:
    """Check types, reserved bindings and defaults for current and future requests.

    :param group: Declarations shared by both invocations.
    :param names: Root names owned by the configuration.
    :param parameters: User or scheduled argument values.
    :returns: Effective scalar inputs.
    :raises ValueError: A binding is unknown, missing, reserved or incompatible.
    """
    if unknown := parameters.keys() - group.parameters.keys():
        raise ValueError(f"Unknown parameters for {group.task_group_id}: {sorted(unknown)}.")
    values: dict[str, ParameterValue] = {}
    for name, definition in group.parameters.items():
        if not name.isidentifier() or name in names | HOST_NAMES | {
            "parameters",
            "calendars",
            "task_instance_id_template",
        }:
            raise ValueError(f"Parameter {name!r} is reserved or invalid in {group.task_group_id}.")
        value = parameters.get(name, definition.default)
        expected = PARAMETER_TYPES[definition.type]
        if (
            type(value) is not expected
            or (isinstance(value, float) and not isfinite(value))
            or (
                "default" in definition.model_fields_set
                and type(definition.default) is not expected
            )
        ):
            raise ValueError(
                f"Parameter {name!r} for {group.task_group_id} requires {definition.type}. Check the supplied value and default."
            )
        assert value is not None
        values[name] = value
    return values
