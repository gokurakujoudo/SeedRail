"""Deliver committed notifications to independent, durable local subscriptions."""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from pydantic import TypeAdapter
from seedrail_scheduler.domain.status_events import HookTopic, StatusEvent

_NOTICE = TypeAdapter(StatusEvent)


@dataclass(frozen=True)
class HookMessage:
    """Carry one committed fact through any number of delivery attempts.

    :param event_id: Stable deduplication key within this runtime database.
    :param frame_id: Revision that committed this fact.
    :param at: Logical frame instant, shared by events in the same frame.
    :param event: Immutable business payload.
    """

    event_id: int
    frame_id: int
    at: datetime
    event: StatusEvent


@dataclass(frozen=True)
class DeliveryReport:
    """Summarize a single subscription without suppressing its failure.

    :param acknowledged: Number of messages confirmed during this call.
    :param failed_event_id: First unacknowledged message, if the handler failed.
    :param error: Handler failure with subscription context.
    """

    acknowledged: int
    failed_event_id: int | None = None
    error: str | None = None


@dataclass(frozen=True)
class HookSubscription:
    """Bind a stable local subscriber name to a fixed topic selection.

    :param name: Durable consumer identity, reused after restart.
    :param handler: Synchronous callback. Return normally to acknowledge or raise to retry.
    :param topics: Nonempty set of topic categories, defaulting to every topic.
    """

    name: str
    handler: Callable[[HookMessage], None]
    topics: frozenset[HookTopic] = frozenset(HookTopic)


class HookDispatcher:
    """Consume the committed log separately from frame execution on the scheduler host."""

    def __init__(self, db: sqlite3.Connection) -> None:
        """Share the host connection without taking ownership of it.

        :param db: Scheduler connection using explicit transactions.
        :returns: None.
        """
        self._db = db
        self._busy = False

    def deliver_pending(
        self, *subscriptions: HookSubscription, limit: int = 100
    ) -> dict[str, DeliveryReport]:
        """Deliver an ordered batch per subscriber outside the scheduling transaction.

        A handler error stops only that subscription. Reopening the same name
        resumes after the last confirmed message. A crash between the callback
        and its acknowledgement can repeat the same ID.

        :param subscriptions: Active subscriptions for this poll.
        :param limit: Positive maximum per subscription, including a failed attempt.
        :returns: Success counts and any handler failures keyed by subscription name.
        :raises ValueError: Names or limits are invalid or topics no longer match.
        :raises RuntimeError: A callback polls recursively or a transaction is open.
        :raises sqlite3.Error: Reading or acknowledging an event failed.
        """
        if self._busy or self._db.in_transaction:
            raise RuntimeError(
                "Deliver hooks only after the current transaction or poll completes."
            )
        if limit < 1 or len({s.name for s in subscriptions}) != len(subscriptions):
            raise ValueError(
                f"Use distinct subscription names and a positive limit. Received {limit}."
            )
        self._busy = True
        try:
            offsets = [(sub, self._read_offset(sub)) for sub in subscriptions]
            ceiling = self._db.execute(
                "SELECT coalesce(max(event_id),0) FROM hook_events"
            ).fetchone()[0]
            return {
                sub.name: self._deliver_batch(sub, start, ceiling, limit) for sub, start in offsets
            }
        finally:
            self._busy = False

    def _read_offset(self, sub: HookSubscription) -> int:
        """Register a new subscription or verify its stored filter.

        :param sub: Handler identity with a stable topic selection.
        :returns: Last acknowledged ID or zero for a new subscription.
        :raises ValueError: The name or topic selection is invalid or changed.
        :raises sqlite3.Error: Subscription storage failed.
        """
        if not sub.name.strip() or not sub.topics or not sub.topics <= frozenset(HookTopic):
            raise ValueError(f"Provide a name and valid topics for subscription {sub.name!r}.")
        topics = ",".join(sorted(sub.topics))
        self._db.execute(
            "INSERT INTO hook_offsets(subscription,topics) VALUES(?,?) ON CONFLICT DO NOTHING",
            (sub.name, topics),
        )
        saved, offset = self._db.execute(
            "SELECT topics,coalesce(event_id,0) FROM hook_offsets WHERE subscription=?",
            (sub.name,),
        ).fetchone()
        if saved != topics:
            raise ValueError(
                f"Subscription {sub.name!r} already follows {saved}. Use a new name for {topics}."
            )
        return int(offset)

    def _deliver_batch(
        self, sub: HookSubscription, start: int, ceiling: int, limit: int
    ) -> DeliveryReport:
        """Read a bounded snapshot and confirm each successful callback individually.

        :param sub: Registered subscription.
        :param start: Exclusive acknowledged lower bound.
        :param ceiling: Inclusive upper bound captured before callbacks began.
        :param limit: Maximum selected messages.
        :returns: Delivery count and the first failure, if any.
        :raises sqlite3.Error: Fetching or confirming an event failed.
        :raises ValueError: A stored payload is invalid.
        """
        marks = ",".join("?" for _ in sub.topics)
        rows = self._db.execute(
            f"""SELECT h.event_id,h.frame_id,r.at,h.payload FROM hook_events h
                JOIN runtime_log r ON r.revision=h.frame_id
                WHERE h.event_id>? AND h.event_id<=? AND h.topic IN ({marks})
                ORDER BY h.event_id LIMIT ?""",
            (start, ceiling, *sub.topics, limit),
        ).fetchall()
        for count, (eid, frame_id, at, body) in enumerate(rows):
            message = HookMessage(
                eid, frame_id, datetime.fromisoformat(at), _NOTICE.validate_json(body, strict=True)
            )
            try:
                sub.handler(message)
            except Exception as exc:
                return DeliveryReport(count, eid, f"Hook {sub.name!r} failed on event {eid}: {exc}")
            self._db.execute(
                """UPDATE hook_offsets SET event_id=?
                   WHERE subscription=? AND coalesce(event_id,0)<?""",
                (eid, sub.name, eid),
            )
        return DeliveryReport(len(rows))
