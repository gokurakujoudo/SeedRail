"""Persist personal grants, frozen previews and recovery records in a private database."""

import hashlib
import json
import secrets
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Self

from pydantic import Field
from seedrail_contracts.management_messages import (
    AccessRight,
    OperatorCommand,
    RequestKey,
)
from seedrail_contracts.rpc_messages import ServiceAddress, WireRecord
from seedrail_contracts.rpc_transport import ProtocolError


class ManagementSettings(WireRecord):
    """Describe the local monitor and its private connection.

    :param port: Loopback listening port.
    :param idle_seconds: Inactivity limit for a browser session.
    :param lifetime_seconds: Maximum time after login.
    :param database: Private Management database.
    :param scheduler: Local Scheduler and dedicated service credential.
    """

    port: int = Field(gt=0, le=65535)
    idle_seconds: int = Field(default=1800, gt=0)
    lifetime_seconds: int = Field(default=43200, gt=0)
    database: Path
    scheduler: ServiceAddress


class DeskIdentity(WireRecord):
    """Bind an authenticated principal to independently granted rights.

    :param principal: Persistent user identity.
    :param rights: Current grants.
    """

    principal: RequestKey
    rights: frozenset[AccessRight]

    def allows_access(self, right: str) -> bool:
        """Require a separate grant for raw output, even for administrators.

        :param right: Permission under consideration.
        :returns: Whether this identity can perform the action.
        """
        return right in self.rights or (right != "logs" and "admin" in self.rights)

    def require_access(self, right: str) -> None:
        """Reject actions before any Scheduler mutation.

        :param right: Permission being requested.
        :returns: None.
        :raises ProtocolError: This principal lacks the required grant.
        """
        if not self.allows_access(right):
            raise ProtocolError("permission_denied", 403)


class AccessStore:
    """Keep private command payloads separate from the safe audit stream."""

    def __init__(self, path: Path) -> None:
        """Initialize the local identity and request database.

        :param path: Management database, separate from the Scheduler journal.
        :returns: None.
        :raises sqlite3.Error: The store could not be initialized.
        :raises ValueError: The file belongs to another application.
        """
        self.db = sqlite3.connect(path)
        if (
            self.db.execute("PRAGMA application_id").fetchone()[0] != 1397902669
            and self.db.execute("SELECT 1 FROM sqlite_master").fetchone()
        ):
            self.db.close()
            raise ValueError(
                f"Choose a separate Management database. The file {path} belongs to another application."
            )
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA application_id=1397902669;
        CREATE TABLE IF NOT EXISTS principals(name TEXT PRIMARY KEY,digest TEXT UNIQUE,rights TEXT);
        CREATE TABLE IF NOT EXISTS accounts(name TEXT PRIMARY KEY,password TEXT,enabled INTEGER DEFAULT 1,reset INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS sessions(digest TEXT PRIMARY KEY,principal TEXT,created REAL,active REAL,csrf TEXT);
        CREATE TABLE IF NOT EXISTS login_failures(name TEXT,at REAL);
        CREATE TABLE IF NOT EXISTS preview_claims(owner TEXT,preview TEXT,request_id TEXT, PRIMARY KEY(owner,preview));
        CREATE TABLE IF NOT EXISTS previews(id TEXT PRIMARY KEY,owner TEXT,payload TEXT);
        CREATE TABLE IF NOT EXISTS requests(actor TEXT,id TEXT,body TEXT,command TEXT,receipt TEXT,
          PRIMARY KEY(actor,id));
        CREATE TABLE IF NOT EXISTS stop_watch(actor TEXT,id TEXT,PRIMARY KEY(actor,id));
        CREATE TABLE IF NOT EXISTS audit_events(
          seq INTEGER PRIMARY KEY,at TEXT,principal TEXT,operation TEXT,result TEXT,
          request_id TEXT,task_instance_id TEXT,as_of_date TEXT,execution_id INTEGER,context TEXT);
        """)

    def __enter__(self) -> Self:
        """Enter one process-owned session.

        :returns: Active identity store.
        """
        return self

    def __exit__(self, *exc: object) -> None:
        """Release all persistent handles.

        :param exc: Context manager diagnostics.
        :returns: None.
        """
        self.db.close()

    def set_access(self, user: DeskIdentity) -> str:
        """Rotate a credential or revoke it when no rights remain.

        :param user: Stable principal and complete replacement grant.
        :returns: One-time secret for local issuance, empty on revocation.
        :raises ProtocolError: A disabled account cannot receive a fresh token.
        :raises sqlite3.Error: The previous grant remains effective on rollback.
        """
        token = secrets.token_urlsafe(32) if user.rights else ""
        with self.db:
            # A concurrent disable must not slip between the account check and token issuance.
            if not self.db.execute(
                """INSERT INTO principals SELECT ?,?,?
                WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE name=? AND enabled=0)
                ON CONFLICT(name) DO UPDATE SET digest=excluded.digest,
                rights=CASE WHEN excluded.digest IS NULL THEN principals.rights ELSE excluded.rights END""",
                (
                    user.principal,
                    hashlib.sha256(token.encode()).hexdigest() if token else None,
                    user.model_dump_json(),
                    user.principal,
                ),
            ).rowcount:
                raise ProtocolError("account_disabled", 403)
            self.write_event(
                user.principal,
                "local_access",
                "rotated" if token else "revoked",
                context=",".join(sorted(user.rights)),
            )
        return token

    def check_identity(self, header: str) -> DeskIdentity:
        """Authenticate each request against the current grant.

        :param header: Authorization header, never logged.
        :returns: Server-selected identity.
        :raises ProtocolError: Missing, unknown or revoked credential.
        """
        token = header.removeprefix("Bearer ") if header.startswith("Bearer ") else ""
        row = self.db.execute(
            "SELECT rights FROM principals WHERE digest=?",
            (hashlib.sha256(token.encode()).hexdigest(),),
        ).fetchone()
        if not row:
            raise ProtocolError("invalid_personal_token", 401)
        return DeskIdentity.model_validate_json(row[0])

    def write_event(
        self,
        principal: str | None,
        operation: str,
        result: str,
        request_id: str | None = None,
        task_instance_id: str | None = None,
        as_of_date: str | None = None,
        execution_id: int | None = None,
        context: str = "",
    ) -> None:
        """Append allowlisted audit fields in the caller's transaction.

        :param principal: Verified principal or None.
        :param operation: Operation or resource name.
        :param result: Authorization, delivery or decision code.
        :param request_id: Retry identifier.
        :param task_instance_id: Logical task if known.
        :param as_of_date: Business date.
        :param execution_id: Attempt if present.
        :param context: Selected metadata only, never log bytes or command text.
        :returns: None.
        :raises sqlite3.Error: Audit storage failed.
        """
        self.db.execute(
            "INSERT INTO audit_events VALUES(NULL,?,?,?,?,?,?,?,?,?)",
            (
                datetime.now(UTC).isoformat(),
                principal,
                operation,
                result,
                request_id,
                task_instance_id,
                as_of_date,
                execution_id,
                context,
            ),
        )

    def record_action(
        self, cmd: OperatorCommand, result: str, eid: int | None = None, context: str = ""
    ) -> None:
        """Associate a dispatch decision with its audit chain.

        :param cmd: Verified command.
        :param result: Delivery or business status.
        :param eid: Attempt affected by this request.
        :param context: Sanitized decision context.
        :returns: None.
        :raises sqlite3.Error: Audit append failed.
        """
        key = cmd.get_key()
        self.write_event(
            cmd.principal,
            cmd.control.action if cmd.control else "temporary",
            result,
            cmd.request_id,
            key.task_instance_id,
            key.as_of_date.isoformat(),
            eid,
            context,
        )

    def save_decision(self, cmd: OperatorCommand, result: dict[str, object]) -> None:
        """Commit one audit outcome even if a concurrent lookup already found it.

        :param cmd: Original request.
        :param result: Immutable Scheduler receipt.
        :returns: None.
        :raises sqlite3.Error: The transaction must be recovered by lookup.
        """
        with self.db:
            changed = self.db.execute(
                "UPDATE requests SET receipt=? WHERE actor=? AND id=? AND receipt IS NULL",
                (json.dumps(result), cmd.principal, cmd.request_id),
            ).rowcount
            if changed:
                if result["status"] == "stopping":
                    self.db.execute(
                        "INSERT INTO stop_watch VALUES(?,?)", (cmd.principal, cmd.request_id)
                    )
                eid = result["execution_id"]
                self.record_action(
                    cmd,
                    str(result["status"]),
                    eid if isinstance(eid, int) else None,
                    json.dumps(
                        {
                            k: result[k]
                            for k in (
                                "version",
                                "expected_version",
                                "previous_state",
                                "source",
                                "frame",
                                "processed_at",
                                "state",
                                "reason",
                            )
                        },
                        ensure_ascii=False,
                    ),
                )

    def record_stop(self, cmd: OperatorCommand, execution: dict[str, object]) -> None:
        """Link an accepted stop to the actual outcome of the targeted attempt.

        :param cmd: Original request including owner and date.
        :param execution: Latest Scheduler facts.
        :returns: None. Only the first terminal observation writes the result.
        :raises sqlite3.Error: The pending watch remains on rollback.
        """
        with self.db:
            closed = self.db.execute(
                "DELETE FROM stop_watch WHERE actor=? AND id=?", (cmd.principal, cmd.request_id)
            ).rowcount
            if closed:
                self.record_action(
                    cmd,
                    "stop_resolved",
                    int(str(execution["execution_id"])),
                    json.dumps(
                        {
                            k: execution[k]
                            for k in ("state", "finished_at", "reason", "worker", "dispatch_seq")
                        }
                    ),
                )
