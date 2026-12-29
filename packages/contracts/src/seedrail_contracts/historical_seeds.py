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
    """Bind a private comparison or a selected set of replacements to one observation.

    :param days: Daily definitions selected from one active group template.
    :param grants: Folders where the operator can register or replace tasks.
    :param downstream_grants: Folders where direct consumer names may be shown.
    :param omitted_names: Template tasks excluded by the operator on every date.
        Their absence from a daily batch does not mean the template deleted them.
    :param deadline: Optional latest start override.
    :param confirmation: Digest of the comparison displayed to the operator.
    :param selected: Explicitly confirmed replacements among protected instances.
    """

    days: tuple[SeedBatch, ...]
    grants: tuple[str, ...]
    downstream_grants: tuple[str, ...] = ()
    omitted_names: tuple[str, ...] = ()
    deadline: datetime | None = None
    confirmation: str = ""
    selected: tuple[str, ...] = ()
