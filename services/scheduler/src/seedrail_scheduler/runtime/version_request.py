"""Preserve the submitted cohort and produce per-task registration receipts."""

from dataclasses import dataclass, field

from seedrail_contracts.seed_batches import ImportReceipt, ImportStatus, SeedBatch
from seedrail_contracts.task_definitions import InstanceKey, TaskSpec


@dataclass
class VersionRequest:
    """Keep one submission intact while the previous definitions drain.

    :param specs: Submitted tasks awaiting comparison or just the reserved changes.
    :param source: Original file, absent for direct event batches.
    :param days: Explicit historical replacements, grouped by the original date.
    :param changes: Revisions reserved after graph validation.
    :param reported: Whether the host has already received a queue notice.
    :param retained: Explanation of each protected registration at admission.
    """

    specs: tuple[TaskSpec, ...]
    source: SeedBatch | None
    days: tuple[SeedBatch, ...] = ()
    changes: dict[InstanceKey, TaskSpec] = field(default_factory=dict[InstanceKey, TaskSpec])
    reported: bool = False
    retained: dict[InstanceKey, str] = field(default_factory=dict[InstanceKey, str])

    def get_keys(self) -> set[InstanceKey]:
        """List all keys whose comparison must be serialized.

        :returns: Unique keys in this submission.
        """
        return {spec.key for spec in self.specs}

    def get_source(self, key: InstanceKey) -> SeedBatch | None:
        """Resolve the exact registration that supplied this task's folder.

        :param key: Logical instance in this submission.
        :returns: The matching daily or ordinary Seed, absent for direct events.
        """
        return next((d for d in self.days if d.as_of_date == key.as_of_date), self.source)

    def make_receipt(
        self, key: InstanceKey, status: ImportStatus, version: int | None = None, reason: str = ""
    ) -> ImportReceipt:
        """Attach the original trace label to a registration decision.

        :param key: Task addressed by the receipt.
        :param status: Interim or final outcome.
        :param version: Assigned or reserved version.
        :param reason: Explanation for a delay or rejection.
        :returns: Immutable receipt for the frame.
        """
        source = self.get_source(key)
        return ImportReceipt(
            source.seed_id if source else "direct",
            key,
            status,
            version,
            reason,
            source.submission_id if source else None,
        )
