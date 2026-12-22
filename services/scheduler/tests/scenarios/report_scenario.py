"""Build portfolio keys for reporting scenarios."""

from datetime import date

from seedrail_contracts.task_definitions import (
    InstanceKey,
)

FRIDAY = date(2026, 12, 18)
MONDAY = date(2026, 12, 21)


def make_report_key(task, group="reports", day=MONDAY, **locator):
    """Build a daily reporting key.

    :param task: Report or upstream task identifier.
    :param group: Owning task group.
    :param day: Report business date.
    :param locator: Portfolio or vendor dimensions.
    :returns: Immutable instance key.
    :raises ValueError: An identifier or date is invalid.
    """
    return InstanceKey(".".join([group, task, *[locator[k] for k in sorted(locator)]]), day)
