"""Share the operator action vocabulary between clients and the engine."""

from enum import StrEnum


class ControlAction(StrEnum):
    """Enumerate supported operator actions."""

    SKIP = "skip"
    CANCEL = "cancel"
    ABOLISH = "abolish"
    PAUSE = "pause"
    RESUME = "resume"
    MARK_AS_READY = "mark_as_ready"
    FORCE_RERUN = "force_rerun"
