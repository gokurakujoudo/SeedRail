"""Index first reservations and their actual consumers during commit and replay."""

from dataclasses import dataclass, field
from datetime import datetime

from seedrail_scheduler.domain.dispatch_observations import CandidateObservation
from seedrail_scheduler.domain.frame_events import SchedulerFrame


@dataclass(frozen=True, slots=True)
class DispatchRecord:
    """Locate a single historical check without copying its definition.

    :param frame: Journal revision containing the first reservation.
    :param at: UTC instant retained even when the first binding is withdrawn.
    :param candidates: Observations ordered by the immutable dependency tree.
    """

    frame: int
    at: datetime
    candidates: tuple[CandidateObservation, ...]


@dataclass
class DispatchHistory:
    """Keep reverse links for evidence only, never for every observed candidate.

    :param dispatches: First reservation indexed by global execution ID.
    :param consumers: Attempts actually released using an upstream execution.
    """

    dispatches: dict[int, DispatchRecord] = field(default_factory=dict[int, DispatchRecord])
    consumers: dict[int, list[int]] = field(default_factory=dict[int, list[int]])

    def index_dispatches(self, frame: SchedulerFrame, revision: int) -> None:
        """Consume a committed frame once, ignoring reassignments.

        :param frame: Scheduler decisions at one instant.
        :param revision: Runtime journal sequence.
        :returns: None. Repeated conditions do not duplicate consumer nodes.
        """
        for item in frame.dispatches:
            if item.dispatch_seq != 1:
                continue
            eid = item.execution_id
            self.dispatches[eid] = DispatchRecord(revision, frame.at, frame.observations[eid])
            for parent in {fact.execution_id for fact in item.inputs}:
                assert parent is not None
                self.consumers.setdefault(parent, []).append(eid)
