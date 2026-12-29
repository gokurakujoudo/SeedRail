"""Validate explicit date selections and publication guards."""

from datetime import date, datetime

from pydantic import Field
from seedrail_contracts.management_messages import RequestKey
from seedrail_contracts.rpc_messages import WireRecord
from seedrail_contracts.seed_batches import ParameterValue


class SeedSelection(WireRecord):
    """Identify one published source and the operator's intended business date."""

    template: str
    version: str
    day: date
    request_id: RequestKey
    parameters: dict[str, ParameterValue] = Field(default_factory=dict)
    expressions: dict[str, str] = Field(default_factory=dict)
    include: bool = Field(default=True, strict=True)
    confirmation: str = ""
    series: str = ""
    origin: str = ""
    task_names: tuple[str, ...] | None = None


class ContinuationRequest(WireRecord):
    """Bind a managed Seeder callback to one dispatched execution and target date."""

    day: str
    execution: int = Field(strict=True, gt=0)


class HistorySelection(SeedSelection):
    """Request a single manual comparison or a range of business dates."""

    end: date | None = None
    deadline: datetime | None = None
    include: bool = Field(default=False, strict=True)
    selected: tuple[str, ...] = ()
    title: str = ""


class MainSelection(WireRecord):
    """Guard publication against a concurrent main change."""

    template: str
    head: str
    version: str = ""
    sequence: int = Field(ge=0)
    request_id: RequestKey
    active: bool = Field(strict=True)
