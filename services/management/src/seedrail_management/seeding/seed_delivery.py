"""Deliver one frozen submission to the local Scheduler and reconcile lost replies."""

import json
import sqlite3
import sys
from typing import Any
from urllib.parse import urlencode

import httpx
from pydantic import TypeAdapter, ValidationError
from seedrail_contracts.rpc_messages import SeedDocument, ServiceAddress
from seedrail_contracts.rpc_transport import ProtocolError, send_message
from seedrail_contracts.seed_batches import ImportReceipt, ImportStatus, parse_batch

from ..config.preview_runner import find_packages
from ..identity.folder_access import EXECUTE, DeskIdentity

_RECEIPTS = TypeAdapter(list[ImportReceipt])


def status_rank(status: str) -> int:
    """Prioritize any unresolved day over dates that have already settled.

    :param status: Stored outcome for one business date.
    :returns: Attention order. Unrecognized legacy statuses retain their original wording.
    """
    return {"unchanged": 0, "registered": 1, "waiting": 2, "pending": 3, "rejected": 4}.get(
        status, 3
    )


def build_document(
    info: dict[str, Any], tasks: list[dict[str, Any]], submission: str, port: int, grant: str
) -> SeedDocument:
    """Attach a date-scoped grant only to the host-controlled Seeder command.

    :param info: Validated template metadata and resolved inputs.
    :param tasks: Snapshot definitions from the isolated Seeder.
    :param submission: Management request identity.
    :param port: Local Management listener.
    :param grant: Opaque capability for one automatic continuation.
    :returns: Validated registration document with ordinary tasks unchanged.
    :raises ValueError: A resolved definition violates the wire contract.
    """
    selected: list[dict[str, Any]] = []
    for task in tasks:
        if task["task_id"] == "seeder":
            if not info["include"]:
                continue
            task = dict(
                task,
                argv=[
                    sys.executable,
                    "-IB",
                    "-c",
                    "import sys; sys.path[:0]=sys.argv[1:3]; del sys.argv[1:3]; from seedrail_seeder.seed_command import run_command; raise SystemExit(run_command())",
                    *find_packages(),
                    *task["argv"][1:],
                ],
                env=[["SEEDRAIL_MANAGEMENT_PORT", str(port)], ["SEEDRAIL_CONTINUATION", grant]],
            )
        selected.append(task)
    batch = dict(
        format_version=1,
        scope=info["scope"],
        business_offsets=info["business_offsets"],
        seed_id=submission,
        as_of_date=info["day"],
        task_group_template_id=info["template"],
        task_group_id=info["group"],
        template=info["version"],
        parameters=list(info["parameters"].items()),
        tasks=selected,
    )
    return SeedDocument(parse_batch(json.dumps(batch)))


def matches_registration(submission: str, info: dict[str, Any], items: Any) -> bool:
    """Match each decision to the original day before reporting success.

    :param submission: One day's Management journal ID.
    :param info: Registration metadata recorded before delivery.
    :param items: Receipt rows returned by the Scheduler.
    :returns: Whether the receipt accounts for all requested historical changes.
    """
    try:
        decisions = _RECEIPTS.validate_python(items)
    except ValidationError:
        return False
    if not decisions:
        return False
    expected = {
        entry["task"]: (entry["choice"], entry["target"])
        for entry in info.get("actions", ())
        if entry["choice"] != "kept"
    }
    seen: set[str] = set()
    for item in decisions:
        if (
            item.submission_id != "desk." + submission
            or item.seed_id != submission
            or item.key is None
            or item.key.as_of_date.isoformat() != info["day"]
            or item.key.task_instance_id in seen
        ):
            return False
        task = item.key.task_instance_id
        if (
            "actions" in info
            and item.status
            not in (ImportStatus.WAITING, ImportStatus.QUEUED, ImportStatus.REJECTED)
            and expected.get(task) != (item.status, item.task_instance_version)
        ):
            return False
        seen.add(task)
    return "actions" not in info or seen == expected.keys()


class SeedDelivery:
    """Keep the write intent durable across a lost network acknowledgement."""

    def __init__(
        self, db: sqlite3.Connection, client: httpx.AsyncClient, peer: ServiceAddress
    ) -> None:
        """Install a journal beside template and audit records.

        :param db: Shared SQLite database.
        :param client: Host transport.
        :param peer: Private Scheduler address.
        :returns: None.
        :raises sqlite3.Error: Cannot install the journal.
        """
        self.db, self.client, self.peer = db, client, peer
        db.execute(
            "CREATE TABLE IF NOT EXISTS continuation_skips(id TEXT PRIMARY KEY,info TEXT NOT NULL)"
        )
        db.execute("""CREATE TABLE IF NOT EXISTS seed_runs(
          id TEXT PRIMARY KEY,series TEXT NOT NULL,grant TEXT UNIQUE,info TEXT NOT NULL,
          status TEXT NOT NULL,fingerprint TEXT NOT NULL,parent TEXT)""")

    async def send_batch(
        self, submission: str, document: SeedDocument | None = None, **query: Any
    ) -> str:
        """POST once, then use only receipt reads after uncertain delivery.

        :param submission: Stable submission identifier.
        :param document: Initial frozen request, absent during recovery.
        :param query: Observed Scheduler identity and replacement guards.
        :returns: Registration, rejection or unresolved delivery status.
        :raises sqlite3.Error: The journal could not record the response.
        """
        path = "management/seeds/" + submission + "?" + urlencode(query)
        try:
            reply = await send_message(self.client, self.peer, path, document)
            receipt: dict[str, Any] | None = reply.json()
            if not isinstance(receipt, dict):
                return "pending"
            if document is None:
                saved = self.db.execute(
                    """SELECT info FROM seed_runs WHERE id=?
                    AND json_extract(info,'$.runtime_source')=?""",
                    (submission, receipt.get("source")),
                ).fetchone()
                if not saved or not matches_registration(
                    submission, json.loads(saved["info"]), receipt.get("items")
                ):
                    return "pending"
            states = {item["status"] for item in receipt["items"]}
            status = (
                "rejected"
                if "rejected" in states
                else "waiting"
                if states & {"queued", "waiting_for_stop"}
                else "registered"
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code >= 500 or document is None:
                return "pending"
            status = "rejected"
        except httpx.HTTPError:
            return "pending"
        # Two receipt reads can finish in the opposite order. A late waiting
        # observation cannot reopen a settled registration.
        with self.db:
            row = self.db.execute(
                """UPDATE seed_runs SET status=CASE WHEN status IN ('pending','waiting')
                THEN ? ELSE status END WHERE id=? RETURNING status""",
                (status, submission),
            ).fetchone()
        return row["status"] if row else status

    async def reconcile_request(self, user: DeskIdentity, request_id: str) -> None:
        """Check only the caller's uncertain registrations through the read-only RPC.

        :param user: Principal and current execution roots.
        :param request_id: Personal request number from the explicit receipt lookup.
        :returns: None. A missing or unverified result leaves the journal unchanged.
        :raises sqlite3.Error: The journal cannot be read or updated.
        """
        pending = self.db.execute(
            """SELECT id,info FROM seed_runs WHERE status IN ('pending','waiting')
            AND json_extract(info,'$.actor')=? AND json_extract(info,'$.request_id')=?
            AND json_extract(info,'$.parent_execution') IS NULL""",
            (user.principal, request_id),
        ).fetchall()
        for row in pending:
            if user.allows_access(EXECUTE, tuple(json.loads(row["info"])["scope"])):
                await self.send_batch(row["id"])

    async def read_runtime(self, readers: set[str] | None = None) -> dict[str, Any]:
        """Reconcile incomplete registrations and read current version ownership.

        :param readers: Optional formal read grants for filtering the history list.
        :returns: Scheduler identity and Seeder instances.
        :raises ProtocolError: The Scheduler is unavailable.
        :raises sqlite3.Error: The journal could not be read.
        """
        for row in self.db.execute(
            "SELECT id FROM seed_runs WHERE status IN ('pending','waiting')"
        ).fetchall():
            await self.send_batch(row["id"])
        return await self.read_links(readers)

    async def read_links(self, readers: set[str] | None = None) -> dict[str, Any]:
        """Read continuation facts without reconciling any requests.

        :param readers: Optional formal read grants for filtering the history list.
        :returns: Current links and reservations.
        :raises ProtocolError: The scheduler cannot be reached.
        """
        path = "management/seeders"
        if readers and "" not in readers:
            access = json.dumps(dict(read_formal=sorted(readers), read_temporary=[]))
            path += "?" + urlencode(dict(access=access))
        try:
            data: dict[str, Any] = (await send_message(self.client, self.peer, path)).json()
            return data
        except httpx.HTTPError as exc:
            raise ProtocolError("scheduler_unavailable", 503) from exc
