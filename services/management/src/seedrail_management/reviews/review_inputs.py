"""Model review requests without trusting client-side checks or actor names."""

from datetime import date
from typing import Literal

from pydantic import Field
from seedrail_contracts.management_messages import RequestKey
from seedrail_contracts.rpc_messages import WireRecord

REVIEW_ACTIONS = (
    "review",
    "submit_review",
    "approve",
    "request_changes",
    "withdraw",
    "comment",
    "edit_comment",
    "close_review",
    "merge_review",
    "retry_checks",
    "simulate_review",
    "share_trial",
    "folder_policy",
    "set_policy",
)


class BusinessSample(WireRecord):
    """Keep omitted parameters distinct from false, zero and empty strings.

    :param skip_reason: Author justification for a verified unavailable upstream.
    :param title: Optional scenario name.
    :param expressions: Native LCL overrides evaluated for this business day.
    :param day: Business date for both snapshots.
    :param parameters: Explicit literal overrides only.
    """

    title: str = Field(default="", max_length=160)
    skip_reason: str = Field(default="", max_length=1200)
    expressions: dict[str, str] = Field(default_factory=dict[str, str])
    day: date
    parameters: dict[str, str | bool | int | float] = Field(default_factory=dict)


class ReviewInput(WireRecord):
    """Select a frozen round, simulation or folder policy.

    :param request_id: Caller mutation key.
    :param template: Expected group ID.
    :param version: Draft identity for submission.
    :param stamp: Source or local policy write token.
    :param base: Expected main version.
    :param pr: Review number, zero for creation.
    :param revision: Round shown to the actor.
    :param title: Opening summary.
    :param reason: Motivation for the proposal.
    :param samples: Independent business cases.
    :param message: Discussion text or justification for accepting failed cases.
    :param side: Side of a line comment.
    :param line: One-based source line.
    :param end_line: Inclusive final line, defaulting to the selected start.
    :param comment_id: Original note ID when editing.
    :param previous_edit: Last observed edit ID or zero for the original.
    :param trial: Server-issued trial reference.
    :param folder_id: Policy scope.
    :param minimum: Local approval threshold or inheritance.
    :param activate: Publish the new main in the merge transaction.
    :param blocking: Local change-request rule or inheritance.
    """

    request_id: RequestKey | None = None
    template: str = ""
    version: str = ""
    stamp: str = ""
    base: str = ""
    pr: int = Field(default=0, ge=0, lt=2**63)
    revision: int = 0
    title: str = Field(default="", max_length=160)
    reason: str = Field(default="", max_length=3000)
    samples: list[BusinessSample] = Field(default_factory=list[BusinessSample])
    message: str = Field(default="", max_length=3000)
    side: Literal["", "before", "after"] = ""
    line: int = Field(default=0, ge=0)
    end_line: int = Field(default=0, ge=0)
    comment_id: int = Field(default=0, ge=0, lt=2**63)
    previous_edit: int = Field(default=0, ge=0)
    trial: str = ""
    folder_id: str = ""
    minimum: int | None = Field(default=None, strict=True, ge=1, lt=2**31)
    activate: bool = Field(default=True, strict=True)
    blocking: bool | None = Field(default=None, strict=True)
