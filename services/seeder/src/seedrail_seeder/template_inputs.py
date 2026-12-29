"""Load a task group once and bind typed request values without source interpolation."""

from dataclasses import dataclass, field, replace
from datetime import date, datetime, time
from math import isfinite
from pathlib import Path

from lclang.config import Config, ConfigSourceResolver, load_config
from lclang.utils.calendar import (
    BUILTIN_CALENDARS,
    BDCalendar,
    CalendarID,
    DayType,
    HardcodedBDCalendar,
)
from seedrail_contracts.seed_batches import ParameterValue

from .group_references import CalendarContext, render_group
from .template_declarations import GroupTemplate, read_group


@dataclass(frozen=True, kw_only=True)
class SeedRequest:
    """Describe a preview or export for a specific business date.

    :param template: Group configuration path.
    :param as_of_date: Requested business date, including historical dates.
    :param parameters: Literal values supplied by the caller.
    :param resolver: Restricted source provider for a frozen preview.
    :param template_id: Original filename stem in a managed preview.
    :param task_names: Explicit subset for a manual submission, or all declared tasks.
    :param context: Active calendars and their provenance for this request.
    :param output: Export destination, absent for preview.
    """

    template: Path
    as_of_date: date
    parameters: dict[str, ParameterValue]
    output: Path | None = None
    resolver: ConfigSourceResolver | None = None
    template_id: str = ""
    task_names: tuple[str, ...] | None = None
    context: CalendarContext = field(default_factory=CalendarContext)


@dataclass(frozen=True, kw_only=True)
class BoundTemplate:
    """Hold one immutable configuration with request-local inputs.

    :param task_group_id: Group identity rendered once for this request.
    :param request: Invocation and target file.
    :param config: Parsed lclang configuration shared only within this request.
    :param group: Group declarations.
    :param values: Validated values after applying defaults.
    :param calendars: Named date policies available to task sections.
    """

    task_group_id: str
    request: SeedRequest
    config: Config
    group: GroupTemplate
    values: dict[str, ParameterValue]
    calendars: dict[str, BDCalendar]

    def without_calendar(self) -> BoundTemplate:
        """Let each task frame use the calendar already resolved for the group.

        :returns: A copy with the dynamic calendar declaration removed.
        """
        fields = tuple(f for f in self.config.expanded if f.name != "seeder.business_calendar")
        return replace(self, config=replace(self.config, expanded=fields))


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
    :returns: Date tables supplied by the standalone CLI template. Native
        calendar expressions resolve directly in the LCL frame.
    :raises ValueError: A calendar is empty, incomplete, ambiguous or invalid.
    """
    result: dict[str, BDCalendar] = {}
    for name, entries in group.calendars.items():
        dates = {date.fromisoformat(k): DayType(v) for k, v in entries.items()}
        if (
            not dates
            or not name.strip()
            or CalendarID(name) in BUILTIN_CALENDARS
            or DayType.Undefined in dates.values()
            or (max(dates) - min(dates)).days + 1 != len(dates)
            or len(dates) != len(entries)
        ):
            raise ValueError(
                f"Calendar {name!r} needs a unique name and one BusinessDay or Holiday entry per date in its range."
            )
        result[name] = HardcodedBDCalendar(CalendarID(name), dates)
    return result


HOST_NAMES = {
    "task_group_id",
    "business_calendar",
    "task_id",
    "as_of_date",
    "seeder",
    "next_seeder_date",
    "calendar_book",
    "groups",
    "status",
    "at_least",
    "exactly",
    "seed_next",
    "at_time",
    "duration",
}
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
    config = await load_config(request.template, resolver=request.resolver)
    group = await read_group(config, request.template_id or request.template.stem)
    return bind_inputs(request, config, group)


def bind_inputs(request: SeedRequest, config: Config, group: GroupTemplate) -> BoundTemplate:
    """Apply the supplied values to declarations from the same snapshot.

    :param request: Requested date and typed overrides.
    :param config: Parsed single template.
    :param group: Checked declarations from this configuration.
    :returns: Frame inputs with the resolved schedule identity.
    :raises ValueError: Reserved bindings or parameter values are invalid.
    """
    names = {name.split(".")[0] for name in config.definitions}
    if conflicts := names & (HOST_NAMES - {"seeder"}):
        raise ValueError(f"Remove reserved bindings {sorted(conflicts)} from {request.template}.")
    values = resolve_parameters(group, names, request.parameters)
    group_id = render_group(
        group.task_group_template_id, tuple(values[name] for name in group.identity_parameters)
    )
    return BoundTemplate(
        task_group_id=group_id,
        request=request,
        config=config,
        group=group,
        values=values,
        calendars=build_calendars(group),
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
        raise ValueError(
            f"Unknown parameters for {group.task_group_template_id}: {sorted(unknown)}."
        )
    values: dict[str, ParameterValue] = {}
    for name, definition in group.parameters.items():
        if not name.isidentifier() or name in names | HOST_NAMES | {
            "task_group_template_id",
            "identity_parameters",
            "tasks",
            "parameters",
            "calendars",
            "calendar_tables",
            "task_instance_id_template",
        }:
            raise ValueError(
                f"Parameter {name!r} is reserved or invalid in {group.task_group_template_id}."
            )
        if name not in parameters and "default" not in definition.model_fields_set:
            raise ValueError(
                f"Missing parameter {name!r} ({definition.display_title}) for {group.task_group_template_id}. "
                f"Provide a value of type {definition.type} or set parameters.{name}.default."
            )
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
                f"Parameter {name!r} for {group.task_group_template_id} requires {definition.type}. Check the supplied value and default."
            )
        assert value is not None
        values[name] = value
    return values
