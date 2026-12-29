"""Run the same step engine against a single-writer, replayable SQLite journal."""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from time import perf_counter_ns
from types import TracebackType
from typing import Self

from seedrail_scheduler.domain.execution_records import SchedulerEvent, TaskExecution
from seedrail_scheduler.domain.frame_events import SchedulerFrame
from seedrail_scheduler.runtime.scheduler_core import StepScheduler

from .frame_records import save_frame
from .hook_delivery import HookDispatcher
from .journal_codec import decode_inputs, encode_frame, encode_inputs
from .overview_index import OverviewIndex
from .runtime_schema import open_database


class SQLiteScheduler(StepScheduler):
    """Own a runtime database for the lifetime of one scheduler host."""

    def __init__(self, path: Path) -> None:
        """Reconstruct committed state without publishing old decisions to workers.

        :param path: Persistent local database, created when absent.
        :returns: None.
        :raises sqlite3.Error: The database cannot be opened or read.
        :raises ValueError: The journal is malformed or produces different decisions.
        """
        self._db = open_database(path)
        self.hooks = HookDispatcher(self._db)
        try:
            self._restore_runtime()
        except BaseException:
            self._db.close()
            raise

    def __enter__(self) -> Self:
        """Enter a bounded scheduler session.

        :returns: This scheduler with its recovered clock and queue.
        """
        return self

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Release the database even when the host fails between calls.

        :param error_type: Exception type, if any.
        :param error: Exception leaving the session.
        :param traceback: Context for the host exception.
        :returns: None. Exceptions propagate to the host.
        """
        self._db.close()

    def _restore_runtime(self) -> None:
        """Replay inputs and frame boundaries, checking each committed decision.

        :returns: None. No new writes, hooks or worker calls occur during recovery.
        :raises ValueError: A saved frame diverges from the deterministic replay.
        :raises sqlite3.Error: The journal cannot be read.
        """
        self._replay_pending = True
        super().__init__()
        self.overview = OverviewIndex()
        self.__dict__.pop("current_frame", None)
        self._revision: int = 0
        rows = self._db.execute(
            "SELECT revision,kind,at,payload FROM runtime_log ORDER BY revision"
        )
        for revision, kind, instant, payload in rows:
            at = datetime.fromisoformat(instant)
            if revision != self._revision + 1:
                raise ValueError(f"Missing scheduler history before revision {revision}.")
            if kind == "inputs":
                super().post_events(at, *decode_inputs(payload))
            elif kind == "clock":
                self.now = at
            elif self.get_next_time() != at or encode_frame(super().step_frame()) != payload:
                raise ValueError(f"Scheduler replay diverged at frame {revision} on {instant}.")
            else:
                self.overview.observe_frame(self.current_frame, revision)
            self._revision = revision
        self._replay_pending = False

    def ensure_recovered(self) -> None:
        """Retry an interrupted rollback before exposing any partially replayed state.

        :returns: None when all previously committed frames are available.
        :raises sqlite3.Error: The journal is still unavailable.
        :raises ValueError: A saved frame diverges from replay.
        """
        if self._replay_pending:
            self._restore_runtime()

    @contextmanager
    def _write_revision(self) -> Generator[int]:
        """Isolate each submission, clock movement or complete frame.

        :yields: The next revision, reserved under SQLite's write lock.
        :raises RuntimeError: Another writer committed since this host last synchronized.
        :raises sqlite3.Error: A statement or the commit failed.
        """
        try:
            with self._db:
                self._db.execute("BEGIN IMMEDIATE")
                current = self._db.execute(
                    "SELECT coalesce(max(revision),0) FROM runtime_log"
                ).fetchone()[0]
                if current != self._revision:
                    raise RuntimeError(
                        f"Detected another scheduler at revision {current}. Check the active host before retrying."
                    )
                yield self._revision + 1
            self._revision += 1
        except BaseException:
            self._restore_runtime()
            raise

    def post_events(self, at: datetime, *events: SchedulerEvent) -> None:
        """Commit input order before acknowledging receipt to the caller.

        :param at: Offset-aware time for delivery.
        :param events: Immutable definitions, resolved Seed batches, controls or worker reports.
        :returns: None. Inputs survive even if the process stops before the next frame.
        :raises ValueError: The delivery time or a serialized input is invalid.
        :raises sqlite3.Error: The input transaction failed.
        :raises RuntimeError: The host is stale.
        """
        payload = encode_inputs(events)
        # Validate the exact bytes used on restart before accepting the submission.
        restored = decode_inputs(payload)
        with self._write_revision() as revision:
            super().post_events(at, *restored)
            self._db.execute(
                "INSERT INTO runtime_log VALUES(?,'inputs',?,?)",
                (revision, at.isoformat(), payload),
            )

    def step_frame(self) -> SchedulerFrame:
        """Return new dispatches only after the full frame has committed.

        :returns: The same frame as the in-memory engine.
        :raises StopIteration: No live events remain.
        :raises sqlite3.Error: Frame persistence failed and the frame was rolled back.
        :raises RuntimeError: The host is stale.
        """
        with self._write_revision() as revision:
            start = perf_counter_ns()
            frame = super().step_frame()
            stop = perf_counter_ns()
            self._db.execute(
                "INSERT INTO runtime_log VALUES(?,'frame',?,?)",
                (revision, frame.at.isoformat(), encode_frame(frame)),
            )
            save_frame(self._db, self, frame, revision)
        self.overview.observe_frame(frame, revision, (start, stop))
        return frame

    def advance_clock(self, at: datetime) -> list[SchedulerFrame]:
        """Commit each due frame and persist any remaining idle time.

        :param at: Inclusive target on the scheduler's clock.
        :returns: Committed frames in chronological order.
        :raises ValueError: The target has no offset or precedes the current clock.
        :raises sqlite3.Error: An individual frame or idle-clock transaction failed.
        :raises RuntimeError: The host is stale.
        """
        previous = self.now
        frames = super().advance_clock(at)
        if (frames[-1].at if frames else previous) != self.now:
            assert self.now is not None
            with self._write_revision() as revision:
                self._db.execute(
                    "INSERT INTO runtime_log VALUES(?,'clock',?,'')",
                    (revision, self.now.isoformat()),
                )
        return frames

    def inspect_history(self) -> dict[str, int]:
        """Measure stored history without advancing the clock or acknowledging a hook.

        :returns: Revision, schema and counts from this single-writer connection.
        :raises sqlite3.Error: SQLite could not read the journal.
        """
        frames = self._db.execute("SELECT count(*) FROM scheduler_frames").fetchone()[0]
        pending = self._db.execute(
            "SELECT count(*) FROM hook_offsets AS o JOIN hook_events AS h "
            "ON h.event_id > coalesce(o.event_id, 0) "
            "AND instr(',' || o.topics || ',', ',' || h.topic || ',') > 0"
        ).fetchone()[0]
        return dict(
            schema=self._db.execute("PRAGMA user_version").fetchone()[0],
            revision=self._revision,
            tasks=len(self.tasks),
            executions=len(self.executions),
            frames=frames,
            pending_events=pending,
        )

    def list_pending_dispatches(self) -> list[TaskExecution]:
        """Find unacknowledged reservations for reconciliation by execution ID.

        :returns: Outstanding intents in original decision order, never new executions.
        :raises sqlite3.Error: The database is unavailable.
        """
        rows = self._db.execute(
            "SELECT execution_id FROM dispatch_intents ORDER BY frame_id,ordinal"
        )
        return [self.executions[row[0]] for row in rows]
