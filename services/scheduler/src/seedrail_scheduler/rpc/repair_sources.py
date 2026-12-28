"""Validate one-off repair sources under the same writer that registers the command."""

from seedrail_contracts.management_messages import RepairObservation
from seedrail_contracts.rpc_transport import ProtocolError
from seedrail_scheduler.store.service_runtime import ServiceRuntime


def observe_source(
    engine: ServiceRuntime, eid: int, scope: tuple[str, ...]
) -> tuple[RepairObservation, bool] | None:
    """Bind a selected formal version to the latest instance in its original folder.

    :param engine: Live runtime owning the attempt.
    :param eid: Execution whose definition was selected for copying.
    :param scope: Complete ancestry of the one-off destination.
    :returns: Latest observation and stop requirement, or None for a forbidden source.
    """
    selected = engine.executions.get(eid)
    if selected is None:
        return None
    task = engine.versions[selected.key][selected.task_instance_version]
    current = engine.tasks[selected.key]
    if (
        not task.source
        or task.source.scope != scope
        or not current.source
        or current.source.scope != scope
        or task.spec.task_id == "seeder"
        or current.spec.task_id == "seeder"
        or engine.operations.find_owner(selected.key)
    ):
        return None
    latest = current.attempts[-1]
    blocked = selected.key in engine.switching or bool(
        current.active_id and engine.executions[latest].worker
    )
    return RepairObservation(
        source=engine.source,
        execution_id=eid,
        latest_id=latest,
        state=current.state,
        correction_count=current.correction_count,
    ), blocked


def check_repair(
    engine: ServiceRuntime, expected: RepairObservation, scope: tuple[str, ...]
) -> None:
    """Prevent a second command from racing a live dispatch or a changed source.

    :param engine: Writer just before committing a new one-off task.
    :param expected: Operator's preflight observation.
    :param scope: Destination authorized for both kinds of execution.
    :returns: None when the original command can safely be copied.
    :raises ProtocolError: The source changed, is in flight, or cannot be copied.
    """
    current = observe_source(engine, expected.execution_id, scope)
    if not current or current[0] != expected:
        raise ProtocolError("repair_changed")
    if current[1]:
        raise ProtocolError("repair_in_flight")
