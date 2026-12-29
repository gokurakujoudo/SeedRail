"""Encode immutable scheduler inputs and comparable frame decisions as data-only JSON."""

import json
from typing import Any

from pydantic import TypeAdapter
from seedrail_contracts.cascade_requests import CascadeBatch
from seedrail_contracts.historical_seeds import HistoricalWindow
from seedrail_contracts.seed_batches import SeedBatch
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec
from seedrail_scheduler.domain.execution_records import (
    DependencyDecision,
    DispatchExpired,
    ExecutionAccepted,
    ExecutionFinished,
    ExecutionStarted,
    ExecutionSuperseded,
    MaintenanceControl,
    SchedulerEvent,
    TaskControl,
    WorkerSnapshot,
    WorkerUpdate,
)
from seedrail_scheduler.domain.frame_events import SchedulerFrame

# Several reports have only an execution ID. Never infer the type from their fields.
_INPUTS: dict[str, TypeAdapter[Any]] = {
    kind.__name__: TypeAdapter(kind)
    for kind in (
        SeedBatch,
        HistoricalWindow,
        MaintenanceControl,
        CascadeBatch,
        TaskSpec,
        WorkerUpdate,
        WorkerSnapshot,
        ExecutionAccepted,
        ExecutionStarted,
        ExecutionFinished,
        ExecutionSuperseded,
        DispatchExpired,
        TaskControl,
    )
}
_FRAME = TypeAdapter(SchedulerFrame)
_DECISIONS = TypeAdapter(list[tuple[InstanceKey, DependencyDecision]])


def encode_inputs(events: tuple[SchedulerEvent, ...]) -> str:
    """Preserve the order and concrete type of each external input.

    :param events: One submission, possibly containing several commands or reports.
    :returns: JSON pairs of type names and validated data, including the resolved Seed.
    :raises KeyError: The host submitted an unsupported input type.
    :raises ValueError: A value cannot be represented as finite JSON.
    """
    items: list[tuple[str, object]] = []
    for event in events:
        name = type(event).__name__
        items.append((name, _INPUTS[name].dump_python(event, mode="json", warnings=False)))
    return json.dumps(items, ensure_ascii=False, allow_nan=False)


def decode_inputs(payload: str) -> tuple[SchedulerEvent, ...]:
    """Restore only allowlisted external inputs, without loading templates again.

    :param payload: Submitted JSON from the local runtime journal.
    :returns: Validated inputs in the original call order.
    :raises ValueError: Data is malformed, unknown or incompatible with this build.
    """
    try:
        return tuple(
            _INPUTS[name].validate_json(json.dumps(value), strict=True, extra="forbid")
            for name, value in json.loads(payload)
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"Cannot restore scheduler inputs. Check the journal record. {exc}"
        ) from exc


def encode_frame(frame: SchedulerFrame) -> str:
    """Archive deterministic decisions without stringifying composite dependency keys.

    Inputs already live in the journal. Replay regenerates internal timers.

    :param frame: A completed frame, including its precise next wakeup.
    :returns: Comparable JSON containing ordered evaluations and frame outputs.
    :raises ValueError: A decision cannot be encoded as finite JSON.
    """
    payload = _FRAME.dump_python(frame, mode="json", exclude={"events", "evaluations"})
    payload["evaluations"] = _DECISIONS.dump_python(list(frame.evaluations.items()), mode="json")
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False)
