"""Transport one explicit historical selection without flattening its business dates."""

from dataclasses import dataclass
from datetime import datetime

from .rpc_messages import WireRecord
from .seed_batches import SeedBatch


@dataclass(frozen=True)
class HistoricalWindow:
    """Keep forced revisions in one journal event and their original daily sources.

    :param days: Nonempty daily submissions selected by the operator.
    """

    days: tuple[SeedBatch, ...]


class HistoricalRequest(WireRecord):
    """Bind a private comparison or a selected set of replacements to one observation."""

    days: tuple[SeedBatch, ...]
    grants: tuple[str, ...]
    deadline: datetime | None = None
    confirmation: str = ""
    selected: tuple[str, ...] = ()
