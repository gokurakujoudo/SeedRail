"""Define public desk requests separately from authenticated Scheduler messages."""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .control_actions import ControlAction
from .rpc_messages import WireRecord
from .task_definitions import InstanceKey, TaskSpec
from .template_fields import CommandFields
from .worker_dispatch import DispatchRequest

type RequestKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,95}$")]
type AccessRight = Literal[
    "view",
    "logs",
    "temporary",
    "operate",
    "release",
    "rerun",
    "abolish",
    "audit",
    "admin",
    "config_view",
    "config_edit",
    "config_approve",
    "config_merge",
    "config_policy",
]


class TemporaryTask(CommandFields):
    """Accept resolved fields only, without a caller-selected identity.

    :param as_of_date: Business date selected at the desk.
    :param business_calendar: Calendar reference recorded for the command.
    """

    as_of_date: date
    business_calendar: str = Field(default="manual", min_length=1)

    def freeze_task(self, identity: str) -> TaskSpec:
        """Apply the Seeder rules and the native Worker executable checks.

        :param identity: Server-generated suffix for the temporary key.
        :returns: Validated definition with an isolated logical identity.
        :raises ValueError: Invalid time window, command, environment or calendar.
        """
        key = InstanceKey("temporary." + identity, self.as_of_date)
        spec = self.build_definition(key, "temporary", self.business_calendar)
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
        if not self.business_calendar.strip():
            raise ValueError("Supply a calendar name for the temporary command.")
        return spec


class DeskControl(WireRecord):
    """Describe an action against a displayed task version.

    :param key: Logical task and date.
    :param action: Operator intent.
    :param expected_version: Definition observed before acting.
    :param reason: Optional explanation retained in the restricted request.
    """

    key: InstanceKey
    action: ControlAction
    expected_version: int = Field(ge=0, strict=True)
    reason: str = Field(default="", max_length=500)


class OperatorCommand(WireRecord):
    """Bind the request to a server-verified identity and journal.

    :param source: Expected runtime database.
    :param principal: Stable verified owner of this request.
    :param request_id: Retry key scoped to the principal.
    :param admin: Whether this principal may act for another owner.
    :param control: Existing logical task action.
    :param temporary: Frozen preview content for a new task.
    :param identity: Server-generated suffix for a new task.
    """

    source: str
    principal: RequestKey
    request_id: RequestKey
    admin: bool = False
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
        return self

    def get_key(self) -> InstanceKey:
        """Resolve the logical key without binding a particular attempt.

        :returns: Key including the selected business date.
        """
        if self.control:
            return self.control.key
        assert self.temporary
        return InstanceKey("temporary." + self.identity, self.temporary.as_of_date)
