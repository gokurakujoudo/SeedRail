"""Deliver one frozen submission to the local Scheduler and reconcile lost replies."""

import json
import sqlite3
import sys
from typing import Any
from urllib.parse import urlencode

import httpx
from seedrail_contracts.rpc_messages import SeedDocument, ServiceAddress
from seedrail_contracts.rpc_transport import ProtocolError, send_message
from seedrail_contracts.seed_batches import parse_batch

from ..config.preview_runner import find_packages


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
            states = {item["status"] for item in reply.json()["items"]}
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
        with self.db:
            self.db.execute("UPDATE seed_runs SET status=? WHERE id=?", (status, submission))
        return status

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
