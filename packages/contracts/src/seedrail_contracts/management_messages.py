"""Define public desk requests separately from authenticated Scheduler messages."""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .control_actions import ControlAction, validate_priority
from .rpc_messages import WireRecord
from .task_definitions import InstanceKey, TaskSpec, TaskState
from .template_fields import CommandFields
from .worker_dispatch import DispatchRequest

type RequestKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,95}$")]
type AccessRight = Literal[
    "task_view",
    "task_execute",
    "one_off_task_execute",
    "audit",
    "task_group_config_view",
    "task_group_config_edit",
    "task_group_config_approval",
]


class RepairObservation(WireRecord):
    """Identify the copied attempt and the logical task observed before confirmation.

    :param source: Runtime database where the operator selected the source.
    :param execution_id: Selected definition's original attempt.
    :param latest_id: Latest attempt across all versions.
    :param state: Current logical state.
    :param correction_count: Current number of manual corrections.
    """

    source: str = Field(min_length=1)
    execution_id: int = Field(ge=1, strict=True)
    latest_id: int = Field(ge=1, strict=True)
    state: TaskState
    correction_count: int = Field(ge=0, strict=True)


class TemporaryTask(CommandFields):
    """Accept resolved fields only, without a caller-selected identity.

    :param as_of_date: Business date selected at the desk.
    :param folder_id: Folder that owns the one-off task, or the root if empty.
    :param repair: Optional source of the copied command, kept outside the Worker payload.
    """

    as_of_date: date
    folder_id: str = ""
    repair: RepairObservation | None = None
    priority: int = Field(default=2000, ge=1000, le=8000, strict=True)

    def freeze_task(self, identity: str) -> TaskSpec:
        """Apply the Seeder rules and the native Worker executable checks.

        :param identity: Server-generated suffix for the temporary key.
        :returns: Validated definition with an isolated logical identity.
        :raises ValueError: Invalid time window, command or environment.
        """
        key = InstanceKey("temporary." + identity, self.as_of_date)
        spec = self.build_definition(key, "temporary")
        DispatchRequest(
            source="preview",
            execution_id=1,
            key=key,
            version=0,
            attempt=1,
            worker="preview",
            argv=spec.argv,
            env=spec.env,
            cwd=spec.cwd,
        )
        return spec


class DispatchGuard(WireRecord):
    """Identify one observed reservation, including an unacknowledged reassignment."""

    worker: str = Field(min_length=1)
    execution_id: int = Field(ge=1, strict=True)
    dispatch_seq: int = Field(ge=1, strict=True)


class DeskControl(WireRecord):
    """Describe an action against a displayed task version.

    :param key: Logical task and date.
    :param action: Operator intent.
    :param expected_version: Definition observed before acting.
    :param guarded_binding: Exact Worker assignment to stop, if specified.
    :param priority: Optional precedence for this logical instance.
    :param reason: External processing details, mandatory when confirming success.
    :param expected_execution_id: Execution previously observed in the operator view.
    :param expected_state: Effective state previously observed for this execution.
    :param expected_correction: Number of corrections observed for this execution.
    """

    key: InstanceKey
    action: ControlAction
    expected_version: int = Field(ge=0, strict=True)
    reason: str = Field(default="", max_length=500)
    expected_execution_id: int | None = Field(default=None, gt=0, strict=True)
    expected_state: TaskState | None = None
    expected_correction: int | None = Field(default=None, ge=0, strict=True)
    guarded_binding: DispatchGuard | None = None
    priority: int | None = Field(default=None, strict=True, ge=0, le=9999)

    @model_validator(mode="after")
    def check_priority(self) -> Self:
        """Reject overrides on actions that do not run the task.

        :returns: The unchanged command.
        :raises ValueError: The priority is not valid for this action.
        """
        if self.guarded_binding and self.action != ControlAction.CANCEL:
            raise ValueError(f"Use cancel to stop a Worker dispatch. Received {self.action}.")
        if self.action in (ControlAction.ABOLISH, ControlAction.MARK_AS_SUCCESS):
            if None in (self.expected_execution_id, self.expected_state, self.expected_correction):
                raise ValueError(f"Refresh {self.key} before correcting the current execution.")
            if self.action == ControlAction.MARK_AS_SUCCESS and not self.reason.strip():
                raise ValueError(f"Describe how you reconciled {self.key} outside SeedRail.")
        if self.action == ControlAction.INTERRUPT and self.expected_execution_id is None:
            raise ValueError(f"Select the running execution to interrupt for {self.key}.")
        validate_priority(self.action, self.priority)
        return self


class OperatorCommand(WireRecord):
    """Bind the request to a server-verified identity and journal.

    :param source: Expected runtime database.
    :param principal: Stable verified owner of this request.
    :param request_id: Retry key scoped to the principal.
    :param scope: Frozen folder ancestry for this command.
    :param one_off: Whether an existing target belongs to the temporary desk.
    :param control: Existing logical task action.
    :param temporary: Frozen preview content for a new task.
    :param identity: Server-generated suffix for a new task.
    """

    source: str
    principal: RequestKey
    request_id: RequestKey
    scope: tuple[str, ...] = ("",)
    one_off: bool = False
    control: DeskControl | None = None
    temporary: TemporaryTask | None = None
    identity: str = ""

    @model_validator(mode="after")
    def check_variant(self) -> Self:
        """Reject ambiguous envelopes before entering the frame writer.

        :returns: Validated request.
        :raises ValueError: The operation does not identify one action.
        """
        if (self.control is None) == (self.temporary is None) or bool(self.identity) != bool(
            self.temporary
        ):
            raise ValueError("Provide one control or one server-assigned temporary task.")
        if self.control:
            validate_priority(self.control.action, self.control.priority, self.one_off)
        return self

    def get_key(self) -> InstanceKey:
        """Resolve the logical key without binding a particular attempt.

        :returns: Key including the selected business date.
        """
        if self.control:
            return self.control.key
        assert self.temporary
        return InstanceKey("temporary." + self.identity, self.temporary.as_of_date)
