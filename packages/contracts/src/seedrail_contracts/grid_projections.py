"""Transfer read-only projected dependency keys between Management and Scheduler."""

from .rpc_messages import WireRecord
from .task_definitions import InstanceKey


class ForecastInputs(WireRecord):
    """Identify a proposed task and its candidates without passing executable fields.

    :param key: Rendered task identity and business day.
    :param parents: Evaluated leaf keys across all dependency rules.
    """

    key: InstanceKey
    parents: list[InstanceKey]


class GridProjection(WireRecord):
    """Bind a second read to the runtime that supplied the handoff inputs.

    :param source: Scheduler database identity.
    :param revision: Scheduler frame from which the projections were calculated.
    :param candidates: Task identities evaluated from accessible active templates.
    """

    source: str
    revision: int
    candidates: list[ForecastInputs]
