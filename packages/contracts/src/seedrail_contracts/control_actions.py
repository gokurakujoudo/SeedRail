"""Share the operator action vocabulary between clients and the engine."""

from enum import StrEnum


class ControlAction(StrEnum):
    """Enumerate supported operator actions."""

    SKIP = "skip"
    CANCEL = "cancel"
    MARK_AS_SUCCESS = "mark_as_success"
    INTERRUPT = "interrupt"
    ABOLISH = "abolish"
    PAUSE = "pause"
    RESUME = "resume"
    MARK_AS_READY = "mark_as_ready"
    FORCE_RERUN = "force_rerun"


def validate_priority(action: ControlAction, priority: int | None, temporary: bool = False) -> None:
    """Restrict priority changes to manual releases and forced reruns.

    :param action: Requested operator action.
    :param priority: Optional explicit value, including zero for a formal task.
    :param temporary: Whether this task was registered as a one-off command.
    :returns: None for a valid action.
    :raises ValueError: This action cannot set a priority or the value is out of range.
    """
    if priority is None:
        return
    if action not in (ControlAction.MARK_AS_READY, ControlAction.FORCE_RERUN):
        raise ValueError(
            f"Cannot set priority {priority!r} during {action}. Release or rerun the task."
        )
    low, high = (1000, 8000) if temporary else (0, 9999)
    if type(priority) is not int or not low <= priority <= high:
        raise ValueError(
            f"Choose an integer priority from {low} to {high} for {action}. Received {priority!r}."
        )
