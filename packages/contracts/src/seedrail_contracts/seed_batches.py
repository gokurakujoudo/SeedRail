"""Validate the immutable seed handoff shared by the scheduler and the seeder."""

import json
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path

from pydantic import TypeAdapter

from .task_definitions import InstanceKey, TaskSpec

type ParameterValue = str | int | bool | float


class DuplicateInstanceKey(ValueError):
    """Identify two declarations for the same logical task and business date."""


@dataclass(frozen=True)
class SeedBatch:
    """Carry one complete request without scheduler-assigned identifiers.

    :param format_version: JSON layout revision.
    :param seed_id: Trace label, never used to deduplicate submissions.
    :param as_of_date: Business date of all definitions in this submission.
    :param task_group_template_id: Stable group template name for audit.
    :param task_group_id: Group identity rendered for this business date and request.
    :param template: Configuration reference used for evaluation.
    :param parameters: Supplied and defaulted request arguments.
    :param submission_id: Optional transport receipt key assigned by the receiving service.
    :param scope: Immutable registration ancestry supplied by Management.
    :param business_offsets: Local-date offsets from the original group calendar.
    :param tasks: Fully resolved definitions, sorted by logical key.
    """

    format_version: int
    seed_id: str
    as_of_date: date
    task_group_template_id: str
    task_group_id: str
    template: str
    parameters: tuple[tuple[str, ParameterValue], ...]
    tasks: tuple[TaskSpec, ...]
    submission_id: str | None = None
    scope: tuple[str, ...] = ("",)
    business_offsets: tuple[tuple[str, int, bool], ...] = ()

    def __post_init__(self) -> None:
        """Check provenance, commands and every logical key before publication.

        :returns: None.
        :raises DuplicateInstanceKey: Two tasks resolve to the same instance and business day.
        :raises ValueError: Metadata, task origins, dates or commands are invalid,
            or two declarations render the same key.
        """
        if (
            self.format_version != 1
            or not self.tasks
            or not all(
                x.strip()
                for x in (
                    self.seed_id,
                    self.task_group_template_id,
                    self.task_group_id,
                    self.template,
                )
            )
        ):
            raise ValueError(
                f"Expected a nonempty version 1 seed with a group and source. Received {self.seed_id!r} from {self.template!r}, format {self.format_version}."
            )
        if len(dict(self.parameters)) != len(self.parameters):
            raise ValueError(f"Seed {self.seed_id} repeats a parameter name.")
        origins: dict[InstanceKey, str] = {}
        for spec in self.tasks:
            if spec.key in origins:
                raise DuplicateInstanceKey(
                    f"Tasks {origins[spec.key]!r} and {spec.task_id!r} in {self.template} both render {spec.key}."
                )
            origins[spec.key] = spec.task_id
            if (
                spec.key.as_of_date != self.as_of_date
                or not spec.task_id.strip()
                or not spec.argv
                or not spec.argv[0].strip()
                or len(dict(spec.env)) != len(spec.env)
            ):
                raise ValueError(
                    f"Check the task ID, command, environment and business date for {spec.key} in {self.template}. Expected {self.as_of_date}."
                )
        object.__setattr__(self, "tasks", tuple(sorted(self.tasks, key=lambda task: task.key)))
        object.__setattr__(self, "parameters", tuple(sorted(self.parameters)))


class ImportStatus(StrEnum):
    """Distinguish interim receipts from final registration results."""

    ADDED = "added"
    UNCHANGED = "unchanged"
    REPLACED = "replaced"
    WAITING = "waiting_for_stop"
    QUEUED = "queued"
    REJECTED = "rejected"


@dataclass(frozen=True)
class ImportReceipt:
    """Record the fate of one key at a scheduler boundary.

    :param seed_id: Label provided by the caller.
    :param key: Logical identity, absent for malformed documents.
    :param submission_id: Idempotency key of the original submission.
    :param status: Current registration decision.
    :param task_instance_version: Current or reserved version, if known.
    :param reason: Context for a delay or rejection.
    """

    seed_id: str
    key: InstanceKey | None
    status: ImportStatus
    task_instance_version: int | None = None
    reason: str = ""
    submission_id: str | None = None


_BATCH = TypeAdapter(SeedBatch)


def encode_batch(batch: SeedBatch) -> str:
    """Serialize ordered commands, dates and normalized policies as UTF-8 ready text.

    :param batch: Validated request.
    :returns: Stable JSON with explicit null policies and sorted worker labels.
    """
    payload = _BATCH.dump_python(batch, mode="json")
    for task in payload["tasks"]:
        task["tags"].sort()
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def collect_fields(items: list[tuple[str, object]]) -> dict[str, object]:
    """Reject ambiguous JSON objects before a decoder can discard a value.

    :param items: Object members in document order.
    :returns: A dictionary with one value per field.
    :raises ValueError: A field occurs twice.
    """
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"JSON field {key!r} appears more than once.")
        result[key] = value
    return result


def parse_batch(raw: str | bytes) -> SeedBatch:
    """Decode a Seed using one policy for files and service submissions.

    :param raw: UTF-8 JSON document.
    :returns: Validated batch with no unknown or repeated fields.
    :raises ValueError: A field violates the Seed contract.
    """
    json.loads(raw, object_pairs_hook=collect_fields)
    return _BATCH.validate_json(raw, strict=True, extra="forbid")


def read_batch(path: Path) -> SeedBatch:
    """Read one explicit file without evaluating any template expressions.

    :param path: UTF-8 JSON document supplied by the host.
    :returns: A validated, detached batch of definitions.
    :raises ValueError: The file is unreadable, ambiguous or violates the contract.
    """
    try:
        raw = path.read_text(encoding="utf-8")
        return parse_batch(raw)
    except (OSError, ValueError, RecursionError, OverflowError) as exc:
        raise ValueError(f"Cannot import seed file {path}. {exc}") from exc
