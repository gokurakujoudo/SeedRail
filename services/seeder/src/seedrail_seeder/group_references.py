"""Resolve cross-group task names without reading upstream command fields."""

from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from lclang.config import ConfigDefinition, FileConfigResolver, load_config, parse_config
from lclang.utils.calendar import BDCalendar
from seedrail_contracts.seed_batches import ParameterValue
from seedrail_contracts.seed_series import render_group as render_group
from seedrail_contracts.template_fields import DependencyTarget

from .dependency_expressions import ReferenceProxy, TaskReference
from .group_switch import read_switch
from .template_declarations import read_group


@dataclass(repr=False)
class CalendarContext:
    """Collect version evidence for the active calendars read by one simulation.

    :param publications: Trusted active sources supplied only by Management.
    :param observations: Source versions read during this simulation.
    :param unavailable: Missing calendar requests identified during the current evaluation.
    :param failures: Failed dependency fields, without exposing remote source text.
    """

    publications: dict[str, dict[str, Any]] | None = None
    observations: dict[str, dict[str, object]] = field(default_factory=dict[str, dict[str, object]])
    unavailable: dict[str, str] = field(default_factory=dict[str, str])
    failures: list[dict[str, str]] = field(default_factory=list[dict[str, str]])

    async def read_calendar(
        self, template: str, args: tuple[ParameterValue, ...], day: date
    ) -> BDCalendar:
        """Evaluate only the active upstream calendar using its own identity.

        :param template: Referenced group template name.
        :param args: Positional identity values, never unrelated runtime arguments.
        :param day: Business date at which this dependency is calculated.
        :returns: Evaluated upstream business calendar.
        :raises ValueError: The publication or its calendar cannot be resolved.
        :raises OSError: The temporary isolated template cannot be staged.
        """
        from .template_inputs import PARAMETER_TYPES

        if self.publications is None:
            raise ValueError(f"Use Management to read {template}.seeder.business_calendar.")
        publication = self.publications.get(template)
        if not publication:
            self.unavailable[template] = "inactive" if template in self.publications else "missing"
            raise ValueError(
                f"Group {template} is missing or inactive. No active calendar is available."
            )
        source: str = publication["source"]
        if any(
            not isinstance(item, ConfigDefinition) for item in parse_config(source).declarations
        ):
            raise ValueError(f"Keep {template}'s calendar in the same template file.")
        with TemporaryDirectory(prefix="seedrail-calendar-") as folder:
            path = Path(folder).resolve() / "upstream.lclcfg"
            path.write_text(source, encoding="utf-8")
            if not read_switch(path, template)[1]:
                self.unavailable[template] = "disabled"
                raise ValueError(f"Group {template} is disabled.")
            config = await load_config(path, resolver=FileConfigResolver(path.parent))
            group = await read_group(config, template)
            names = group.identity_parameters
            if len(args) != len(names) or any(
                type(value) is not PARAMETER_TYPES[group.parameters[name].type]
                for name, value in zip(names, args, strict=True)
            ):
                raise ValueError(f"Pass the typed identities {names!r} to groups.{template}().")
            group_id = render_group(template, args)
            async with config.to_frame(
                preset={
                    **dict(zip(names, args, strict=True)),
                    "task_group_id": group_id,
                    "task_id": "seeder",
                    "as_of_date": day,
                    "task_group_template_id": template,
                }
            ) as frame:
                result = await frame.get("seeder.business_calendar")
            if not isinstance(result, BDCalendar):
                raise ValueError(f"Check seeder.business_calendar in group {template}.")
            self.observations[group_id] = dict(
                template=template,
                version=publication["version"],
                group=group_id,
                sequence=publication["sequence"],
                official=publication["official"],
            )
            return result


ACTIVE_CALENDARS = ContextVar[CalendarContext]("active_calendars")


async def resolve_calendar(
    template: str, args: tuple[ParameterValue, ...], day: date
) -> BDCalendar:
    """Resolve a reference without placing the private source registry in an LCL binding.

    :param template: Upstream template.
    :param args: Evaluated identity parameters in order.
    :param day: Consumer's business date.
    :returns: Active business calendar.
    :raises ValueError: Calendar resolution is unavailable or invalid.
    """
    return await ACTIVE_CALENDARS.get().read_calendar(template, args, day)


@dataclass(frozen=True)
class GroupReference(ReferenceProxy):
    """Expose a named task with the caller's day as its default.

    :param _template: Remote template ID.
    :param _args: Positional identity values.
    :param _day: Calling task's business day.
    """

    _template: str
    _args: tuple[ParameterValue, ...]
    _day: date

    async def resolve_attribute(self, name: str, *, safe: bool, span: object) -> TaskReference:
        """Select a task without consulting its registration history.

        :param safe: Native optional lookup marker. A concrete task always has a key.
        :param span: Caller source location retained by the interpreter.
        :param name: Target task or reserved Seeder.
        :returns: Concrete task key and optional lazy calendar accessor.
        :raises AttributeError: The field is a Python protocol attribute.
        """
        if name.startswith("__"):
            raise AttributeError(name)
        target = DependencyTarget(
            task_instance_id=f"{render_group(self._template, self._args)}.{name}",
            as_of_date=self._day,
        )
        return TaskReference(
            target,
            None,
            partial(resolve_calendar, self._template, self._args, self._day)
            if name == "seeder"
            else None,
        )


@dataclass(frozen=True)
class GroupCatalog(ReferenceProxy):
    """Bind a cross-group reference in the calling task's date context.

    :param _day: Calling business day.
    """

    _day: date

    def __getitem__(self, name: str) -> partial[GroupReference]:
        """Return a constructor accepting the ordered identity arguments.

        :param name: Template ID including punctuation when quoted.
        :returns: Callable constructing an unevaluated reference.
        :raises AttributeError: The template name cannot identify a group.
        """
        if not name.strip() or name.startswith("__"):
            raise AttributeError(name)
        return partial(self._select_group, name)

    async def resolve_attribute(
        self, name: str, *, safe: bool, span: object
    ) -> partial[GroupReference]:
        """Allow names like close without treating them as resource cleanup hooks.

        :param name: Template identifier.
        :param safe: Native optional lookup marker.
        :param span: Source location retained by the interpreter.
        :returns: Constructor for one business identity.
        :raises AttributeError: The name is invalid.
        """
        return self[name]

    def _select_group(self, name: str, *values: ParameterValue) -> GroupReference:
        """Capture identity values before selecting an upstream task.

        :param name: Target template ID.
        :param values: Identity arguments.
        :returns: Date-bound group reference.
        """
        return GroupReference(name, values, self._day)
