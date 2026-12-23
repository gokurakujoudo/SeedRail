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

    :param day: Business date for both snapshots.
    :param parameters: Explicit literal overrides only.
    """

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
    :param trial: Server-issued trial reference.
    :param folder_id: Policy scope.
    :param minimum: Local approval threshold or inheritance.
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
    trial: str = ""
    folder_id: str = ""
    minimum: int | None = Field(default=None, strict=True, ge=1, lt=2**31)
    blocking: bool | None = Field(default=None, strict=True)
