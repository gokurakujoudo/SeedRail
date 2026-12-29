"""Index committed notifications in frame order without subscribing to operator hooks."""

from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import perf_counter_ns

from seedrail_contracts.task_definitions import FAILURE_GROUP, SUCCESS_GROUP, InstanceKey, TaskState
from seedrail_scheduler.domain.frame_events import SchedulerFrame
from seedrail_scheduler.domain.status_events import HookTopic

from .dispatch_history import DispatchHistory


@dataclass
class OverviewIndex:
    """Rebuild business facts on replay and keep machine timings local to this process.

    :param alerts: Unresolved incidents in event order with their original version.
    :param history: First dispatch observations and reverse links to consumers.
    :param receipts: First committed terminal observation per execution.
    :param replaced: System stops distinguished from operator corrections.
    :param frames: Number of committed frames, excluding idle clocks and input rows.
    :param samples: Recent wall-clock measurement instants and two monotonic durations.
    :param last: Last frame's journal ID and business instant.
    """

    alerts: dict[InstanceKey, list[tuple[int, datetime, TaskState]]] = field(
        default_factory=dict[InstanceKey, list[tuple[int, datetime, TaskState]]]
    )
    receipts: dict[int, datetime] = field(default_factory=dict[int, datetime])
    replaced: set[int] = field(default_factory=set[int])
    history: DispatchHistory = field(default_factory=DispatchHistory)
    frames: int = 0
    samples: deque[tuple[datetime, float, float]] = field(default_factory=lambda: deque(maxlen=120))
    last: tuple[int, datetime] | None = None

    def observe_frame(
        self, frame: SchedulerFrame, revision: int, timing: tuple[int, int] | None = None
    ) -> None:
        """Consume a committed frame exactly once in the writer or replay loop.

        :param frame: Ordered notifications and actual completions.
        :param revision: Committed frame ID, distinct from the count of frames.
        :param timing: Decision start and end in nanoseconds, omitted on replay.
        :returns: None. Retry allocation never erases its preceding failed transition.
        """
        if timing:
            start, stop = timing
            self.samples.append(
                (datetime.now(UTC), (stop - start) / 1e6, (perf_counter_ns() - stop) / 1e6)
            )
        self.history.index_dispatches(frame, revision)
        self.frames += 1
        self.last = revision, frame.at
        for attempt in frame.completed:
            if attempt.observation:
                self.receipts.setdefault(attempt.execution_id, frame.at)
        for event in frame.notifications:
            if event.topic not in (HookTopic.EXECUTION_CREATED, HookTopic.EXECUTION_CHANGED):
                continue
            key, state = event.key, event.after
            if event.action == "superseded":
                assert event.execution_id is not None
                self.replaced.add(event.execution_id)
            elif state in FAILURE_GROUP:
                assert state is not None
                self.alerts.setdefault(key, []).append(
                    (event.task_instance_version, frame.at, state)
                )
            elif state in SUCCESS_GROUP or state in (TaskState.SKIPPED, TaskState.CANCELLED):
                self.alerts.pop(key, None)

    def read_timings(self) -> dict[str, object]:
        """Report recent mean durations and identify the sampling interval explicitly.

        :returns: Optional process measurements and persistent frame coordinates.
        """
        n = len(self.samples)
        return dict(
            frames=self.frames,
            last=self.last,
            samples=n,
            since=self.samples[0][0] if n else None,
            decision_ms=sum(s[1] for s in self.samples) / n if n else None,
            commit_ms=sum(s[2] for s in self.samples) / n if n else None,
        )
