"""Pass a candidate day's direct dependencies to the runtime visibility filter."""

from datetime import date

from .rpc_messages import WireRecord
from .task_definitions import InstanceKey


class SeedGraph(WireRecord):
    """Describe an advisory query without commands or runtime parameter values.

    :param group: Fully resolved task group ID.
    :param day: Candidate business date.
    :param parents: Resolved dependency keys by local task name.
    :param grants: Authorized roots for viewing formal task identities.
    """

    group: str
    day: date
    parents: dict[str, tuple[InstanceKey, ...]]
    grants: tuple[str, ...]
