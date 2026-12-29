"""Read one group's parameter declarations and index its task fields by dotted name."""

from pathlib import Path
from typing import Literal

from lclang.config import Config
from lclang.lang import to_source
from lclang.lang.ast import LclConstant
from lclang.lang.runtime import analyze_dependencies
from pydantic import BaseModel, ConfigDict, Field
from seedrail_contracts.seed_batches import DuplicateInstanceKey, ParameterValue


class ParameterSpec(BaseModel):
    """Describe one named input without inheriting settings from other parameters.

    :param display_title: Label for the caller, defaulting to the parameter name.
    :param type: Required scalar type of the runtime value and any local default.
    :param default: Optional local value. Omit it to require a runtime argument.
    """

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    display_title: str = Field(pattern=r"\S")
    type: Literal["str", "bool", "int", "float"]
    default: ParameterValue | None = None


class GroupTemplate(BaseModel):
    """Describe the group owned by a single configuration file.

    :param task_group_template_id: Stable name of this template across group requests.
    :param identity_parameters: Ordered dimensions of the group identity.
    :param tasks: Task names mapped to their local field names in declaration order.
    :param parameters: Named and individually typed scalar inputs.
    :param seeder: Fields for the unique continuation task.
    :param calendars: Named calendar definitions available for task selection.
    """

    model_config = ConfigDict(extra="forbid", strict=True)
    task_group_template_id: str = Field(pattern=r"\S")
    identity_parameters: list[str]
    tasks: dict[str, tuple[str, ...]] = Field(min_length=1)
    parameters: dict[str, ParameterSpec]
    seeder: tuple[str, ...]
    calendars: dict[str, dict[str, str]]


def index_sections(config: Config) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Collect task and parameter names without evaluating any task expression.

    :param config: The loaded configuration, including declaration history.
    :returns: Parameter and task fields keyed by their section names.
    :raises DuplicateInstanceKey: Two commands declare the same task name.
    :raises ValueError: A section has an invalid shape, uses shared defaults or
        repeats a group identity or field.
    """
    sections: dict[str, dict[str, list[str]]] = {"parameters": {}, "tasks": {}}
    for path, declaration in config.definitions.items():
        root, _, suffix = path.partition(".")
        if root == "seeder":
            if not suffix.isidentifier() or len(config.history[path]) != 1:
                raise ValueError(
                    f"Declare {path} once as seeder.<field> in {config.root_origin.name}."
                )
            continue
        if root != "tasks":
            for reference in analyze_dependencies(declaration.expression):
                if reference.name in {"business_calendar", "as_of_date", "next_seeder_date"}:
                    raise ValueError(
                        f"{path} in {config.root_origin.name} cannot read {reference.name} outside a task field that accepts dates. "
                        "Pass dates and calendars as function arguments, for example (cal, d) -> cal.next_bd(d)."
                    )
        if path in {"task_instance_id_template", "task_group_id_template"} or path.endswith(
            ".task_instance_id_template"
        ):
            raise ValueError(
                f"Remove {path} from {config.root_origin.name}. Declare identity_parameters to identify the group."
            )
        if root == "tasks" and path.endswith(".argv") and len(config.history[path]) > 1:
            raise DuplicateInstanceKey(f"Declare {path} only once in {config.root_origin.name}.")
        if len(config.history[path]) > 1:
            raise ValueError(
                f"Declare {path} only once in {config.root_origin.name}. Each file defines one task group."
            )
        if root not in sections:
            continue
        name, _, field = suffix.partition(".")
        if not name.isidentifier() or not field.isidentifier():
            raise ValueError(
                f"Invalid declaration {path!r}. Use {root}.<name>.<field> in {config.root_origin.name}."
            )
        if root == "parameters" and name == "default":
            raise ValueError(
                f"Shared settings are not supported. Replace {path} with a declaration for each named parameter."
            )
        if root == "tasks" and name in {"seeder", "next_day_seeder"}:
            raise ValueError(f"Move {path} to seeder.<field> in {config.root_origin.name}.")
        if root == "tasks" and field == "business_calendar":
            raise ValueError(
                f"Remove {path} from {config.root_origin.name}. Use seeder.business_calendar "
                "for the next Seed date. Use the calendar directly in not_before or skip_when "
                "to schedule an ordinary task."
            )
        sections[root].setdefault(name, []).append(field)
    return sections["parameters"], sections["tasks"]


async def read_group(config: Config, fallback: str = "") -> GroupTemplate:
    """Evaluate metadata while leaving task policies for their own calendar frames.

    :param config: Parsed group file with dotted declarations.
    :param fallback: Original file stem when previewing a managed snapshot.
    :returns: Validated parameter metadata and an index of task sections.
    :raises ValueError: Declarations, parameter types or group metadata are invalid.
    :raises Exception: lclang cannot resolve a group or parameter expression.
    """
    parameters, tasks = index_sections(config)
    if "calendars" in config.definitions:
        raise ValueError(
            f"The calendars namespace in {config.root_origin.name} belongs to LCL. "
            "Use calendar_tables for standalone date tables."
        )
    if not tasks:
        raise ValueError(f"Define business tasks in {config.root_origin.name}.")
    if (
        not {"seeder.argv", "seeder.business_calendar", "seeder.not_before"}
        <= config.definitions.keys()
    ):
        raise ValueError(
            f"Define seeder.not_before, seeder.business_calendar and seeder.argv with seed_next(next_seeder_date) in {config.root_origin.name}."
        )
    if to_source(config.definitions["seeder.argv"].expression) != "seed_next(next_seeder_date)":
        raise ValueError(
            f"Set seeder.argv to seed_next(next_seeder_date) in {config.root_origin.name}. The Seeder calendar selects the next date."
        )
    template_field = config.definitions.get("task_group_template_id")
    if template_field and not isinstance(template_field.expression, LclConstant):
        raise ValueError(f"Use a constant task_group_template_id in {config.root_origin.name}.")
    declarations: dict[str, dict[str, object]] = {}
    async with config.to_frame() as frame:
        for name, fields in parameters.items():
            details: dict[str, object] = {"display_title": name}
            for field in fields:
                details[field] = await frame.get(f"parameters.{name}.{field}")
            declarations[name] = details
        group = GroupTemplate.model_validate(
            {
                "task_group_template_id": await frame.get("task_group_template_id")
                if template_field
                else fallback or Path(str(config.root_origin.name)).stem,
                "identity_parameters": await frame.get("identity_parameters")
                if "identity_parameters" in config.definitions
                else [],
                "seeder": tuple(k[7:] for k in config.definitions if k.startswith("seeder.")),
                "tasks": {name: tuple(fields) for name, fields in tasks.items()},
                "parameters": declarations,
                "calendars": await frame.get("calendar_tables")
                if "calendar_tables" in config.definitions
                else {},
            }
        )

    names = group.identity_parameters
    if len(set(names)) != len(names) or set(names) - group.parameters.keys():
        raise ValueError(
            f"Check identity_parameters in {group.task_group_template_id}: "
            f"{names!r} must list distinct declared parameters."
        )
    verify_calendar(config, group)
    return group


def verify_calendar(config: Config, group: GroupTemplate) -> None:
    """Trace the complete calendar expression, including unused conditional branches.

    :param config: Loaded definitions with their AST dependencies.
    :param group: Declared identity and runtime bindings.
    :returns: None.
    :raises ValueError: A runtime parameter could change the business calendar.
    """
    runtime = group.parameters.keys() - set(group.identity_parameters)
    paths: list[tuple[str, ...]] = [("seeder.business_calendar",)]
    seen: set[str] = set()
    while paths:
        path = paths.pop()
        name = path[-1]
        if name in runtime:
            raise ValueError(
                f"Calendar in {group.task_group_template_id} depends on a runtime parameter: "
                f"{' -> '.join(path)}. Declare {name} in identity_parameters."
            )
        if name in config.definitions and name not in seen:
            seen.add(name)
            expression = config.definitions[name].expression
            for dep in analyze_dependencies(expression, scoped_names=config.definitions.keys()):
                # A method call such as rules.calendar.minus(...) refers to
                # the longest defined prefix, not every rule in the namespace.
                target = str(dep.name)
                while "." in target and target not in config.definitions:
                    target = target.rpartition(".")[0]
                paths.append((*path, target))
