"""Arbitrate durable launch, withdrawal and report acknowledgement."""

import sqlite3
from contextlib import closing
from pathlib import Path

from seedrail_contracts.rpc_messages import DeliveryRecord, WorkerPulse, WorkerSettings
from seedrail_contracts.worker_dispatch import DispatchRequest

from ..execution_store import open_store, read_report, write_store
from ..local_worker import LocalWorker


def decode_record(row: sqlite3.Row) -> DeliveryRecord:
    """Restore a complete report, including earlier start evidence.

    :param row: Execution and local revision.
    :returns: Evidence for a single binding.
    :raises ValueError: Stored request or report is malformed.
    """
    return DeliveryRecord(
        order=DispatchRequest.model_validate_json(row["request"]),
        report=read_report(row).model_copy(update={"revision": row["revision"]}),
    )


def inspect_order(root: Path, order: DispatchRequest, withdraw: bool = False) -> DeliveryRecord:
    """Atomically observe acceptance or invalidate an unaccepted dispatch.

    :param root: Locked Worker directory.
    :param order: Frozen assignment.
    :param withdraw: Make an unseen binding permanently ineligible.
    :returns: Existing evidence, positive withdrawal or an unknown lookup.
    :raises ValueError: The binding was reused with a different request.
    :raises sqlite3.Error: The decision could not be committed.
    """
    key = (order.source, order.execution_id, order.dispatch_seq)
    with write_store(root) as db:
        prior = db.execute(
            "SELECT request FROM withdrawals WHERE source=? AND eid=? AND seq=?", key
        ).fetchone()
        accepted = db.execute(
            "SELECT * FROM executions WHERE source=? AND eid=?", key[:2]
        ).fetchone()
        known = prior or accepted
        if known and DispatchRequest.model_validate_json(known["request"]) != order:
            raise ValueError(f"Conflicting binding for execution {order.execution_id}.")
        if accepted and not prior:
            return decode_record(accepted)
        if withdraw:
            db.execute(
                "INSERT OR IGNORE INTO withdrawals VALUES(?,?,?,?)", (*key, order.model_dump_json())
            )
        return DeliveryRecord(order=order, withdrawn=bool(prior or withdraw))


class DeliveryStore:
    """Tie process generations and cumulative report progress to the journal."""

    def __init__(self, host: LocalWorker, settings: WorkerSettings) -> None:
        """Assign the next persistent startup counter.

        :param host: Worker owning the directory.
        :param settings: Routing and service options.
        :returns: None.
        :raises sqlite3.Error: Identity cannot be persisted.
        """
        self.host = host
        self.settings = settings
        self.root = host.root
        with write_store(self.root) as db:
            self.identity, self.boot = db.execute(
                "UPDATE identity_store SET boot=boot+1 RETURNING store_id,boot"
            ).fetchone()

    def read_inventory(self, session: str) -> tuple[WorkerPulse, tuple[DeliveryRecord, ...]]:
        """Sample occupancy and observations not yet acknowledged.

        :param session: Current lease or blank for registration.
        :returns: Capacity facts and a bounded batch of current records.
        :raises sqlite3.Error: Journal access failed.
        """
        health = self.host.read_health()
        with closing(open_store(self.root)) as db:
            db.execute("BEGIN")
            unconfirmed = tuple(
                (row[0], row[1], row[2])
                for row in db.execute(
                    "SELECT source,eid,json_extract(request,'$.dispatch_seq') FROM executions "
                    "WHERE revision>confirmed ORDER BY rowid"
                )
            )
            active = tuple(
                (order.source, order.execution_id, order.dispatch_seq)
                for row in db.execute("SELECT request FROM executions WHERE done=0")
                for order in (DispatchRequest.model_validate_json(row[0]),)
            )
            records = tuple(
                decode_record(row)
                for row in db.execute(
                    "SELECT * FROM executions WHERE revision>confirmed ORDER BY rowid LIMIT 128"
                )
            )
        return WorkerPulse(
            store_id=self.identity,
            scheduler_port=self.settings.scheduler_port,
            boot=self.boot,
            session=session,
            health=health,
            tags=self.settings.tags,
            active=active,
            pending=len(unconfirmed),
            unconfirmed=unconfirmed,
        ), records

    def confirm_reports(self, receipts: dict[str, int]) -> None:
        """Acknowledge only the delivered revisions, never newer results.

        :param receipts: Ticket and highest accepted revision pairs.
        :returns: None.
        :raises sqlite3.Error: The acknowledgement must be retried.
        """
        with write_store(self.root) as db:
            db.executemany(
                "UPDATE executions SET confirmed=max(confirmed,?) WHERE ticket=? AND revision>=?",
                [(revision, ticket, revision) for ticket, revision in receipts.items()],
            )


def locate_record(root: Path, source: str, eid: int, seq: int) -> tuple[DeliveryRecord, Path]:
    """Resolve a log request to its original dispatch.

    :param root: Worker directory.
    :param source: Scheduler database.
    :param eid: Execution number.
    :param seq: Active binding.
    :returns: Stored record and original log root.
    :raises ProtocolError: No matching execution exists.
    :raises sqlite3.Error: The journal cannot be read.
    """
    from seedrail_contracts.rpc_transport import ProtocolError

    with closing(open_store(root)) as db:
        row = db.execute(
            "SELECT * FROM executions WHERE source=? AND eid=?", (source, eid)
        ).fetchone()
        if not row or (item := decode_record(row)).order.dispatch_seq != seq:
            raise ProtocolError("unknown_execution", 404)
        return item, Path(row["logs"])
