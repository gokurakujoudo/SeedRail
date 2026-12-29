"""Compare two authorized history previews using a short-lived, one-use reference."""

import asyncio
import json
import secrets
from dataclasses import dataclass
from time import monotonic
from typing import Any

from fastapi import Request

from ..identity.browser_bindings import TAB_HEADER, digest_reference
from ..identity.folder_access import DeskIdentity
from .seed_inputs import HistorySelection

REFERENCE_HEADER = "x-seedrail-history-reference"
MAX_COMPARISONS = 64
LIFETIME_SECONDS = 600


def comparison_owner(
    request: Request,
    user: DeskIdentity,
    item: HistorySelection,
    source: str,
    scope: tuple[str, ...],
) -> str:
    """Bind the comparison to the same login, privileges, origin and requested range.

    :param request: Authenticated browser tab or personal API request.
    :param user: Account with its current grants.
    :param item: Server-resolved inputs, including typed values for a locked replay.
    :param source: Runtime from the authorized comparison.
    :param scope: Current template ancestry.
    :returns: Opaque binding excluding activation details allowed to change.
    """
    identity = request.headers[TAB_HEADER if request.state.browser else "authorization"]
    inputs = item.model_dump(
        mode="json", exclude={"request_id", "version", "selected", "confirmation", "title"}
    )
    if item.task_names is not None:
        inputs["task_names"] = sorted(item.task_names)
    return digest_reference(
        json.dumps([identity, user.model_dump_json(), source, scope, inputs], sort_keys=True)
    )


@dataclass(frozen=True)
class HistorySummary:
    """Keep only the evidence needed to compare authorized registration rows.

    :param owner: Session and input binding.
    :param expires: Exclusive expiry on the monotonic clock.
    :param official: Main actually used for evaluation.
    :param sequence: Activation counter, even for reactivation of the same main.
    :param parameters: Per-day digest of the exact input values.
    :param scopes: Visible instance keys and their registered ancestry.
    :param stops: Active executions that a replacement would have to stop.
    """

    owner: str
    expires: float
    official: int
    sequence: int
    parameters: dict[str, str]
    scopes: dict[str, tuple[str, ...]]
    stops: dict[str, int]

    def compare_with(self, previous: HistorySummary | None) -> dict[str, Any] | None:
        """Report only changes that can still be checked against this observation.

        :param previous: Single-use summary consumed before evaluating the current request.
        :returns: Previous activation and current visible changes, or no evidence.
        """
        if (
            previous is None
            or previous.expires <= monotonic()
            or previous.owner != self.owner
            or not previous.scopes.items() <= self.scopes.items()
            or not previous.parameters.keys() <= self.parameters.keys()
        ):
            return None
        added = self.stops.items() - previous.stops.items()
        removed = previous.stops.items() - self.stops.items()
        return dict(
            official=previous.official,
            sequence=previous.sequence,
            days=[
                dict(
                    day=day,
                    parameters=(
                        "unknown"
                        if day not in previous.parameters
                        else "same"
                        if digest == previous.parameters[day]
                        else "changed"
                    ),
                )
                for day, digest in self.parameters.items()
            ],
            stops_added=sorted(key for key, _ in added),
            stops_removed=sorted(key for key, _ in removed),
        )


class HistoryComparisons:
    """Hold bounded comparison evidence for one Management service process."""

    def __init__(self) -> None:
        """Start with no entries after every service restart.

        :returns: None.
        """
        self.entries: dict[str, tuple[HistorySummary, asyncio.TimerHandle]] = {}

    def consume_reference(self, request: Request) -> HistorySummary | None:
        """Remove the old entry before a validation, evaluation or network wait.

        :param request: Authorized request with an optional private preview header.
        :returns: A previous observation, if still present. Check its scope and age after evaluation.
        """
        reference = request.headers.get(REFERENCE_HEADER)
        saved = self.entries.pop(reference or "", None)
        if saved:
            saved[1].cancel()
        return saved[0] if saved else None

    def add_reference(
        self, review: dict[str, Any], owner: str, previous: HistorySummary | None
    ) -> None:
        """Attach a fresh reference without persisting any command or input value.

        :param review: Response projection after all access checks.
        :param owner: Opaque session and input binding.
        :param previous: Prior summary, consumed once.
        :returns: None. Add an optional change report and a private reference.
        """
        current = HistorySummary(
            owner=owner,
            expires=monotonic() + LIFETIME_SECONDS,
            official=review["context"]["official"],
            sequence=review["context"]["sequence"],
            parameters={
                row["day"]: digest_reference(row["parameter_text"]) for row in review["days"]
            },
            scopes={row["key"]: tuple(row["origin_scope"]) for row in review["items"]},
            stops={
                row["key"]: row["execution"]
                for row in review["items"]
                if row["requires_worker_stop"] and row["decision"] != "keep"
            },
        )
        review["changes"] = current.compare_with(previous)
        if len(self.entries) >= MAX_COMPARISONS:
            self.entries.pop(next(iter(self.entries)))[1].cancel()
        token = secrets.token_urlsafe(32)
        timer = asyncio.get_running_loop().call_later(
            LIFETIME_SECONDS, self.entries.pop, token, None
        )
        self.entries[token] = (current, timer)
        review["reference"] = token
