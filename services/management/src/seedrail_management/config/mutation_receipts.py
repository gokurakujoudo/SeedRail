"""Store scoped acknowledgements for configuration mutations."""

import json
import sqlite3

from seedrail_contracts.rpc_transport import ProtocolError

from ..identity.folder_access import VIEW, DeskIdentity


class MutationReceipts:
    """Authorize immutable change metadata using the original directory IDs."""

    db: sqlite3.Connection

    def bind_receipt(self, owner: str, request_id: str, scope: tuple[str, ...]) -> None:
        """Associate an acknowledgement with its fixed folder path.

        :param owner: Request author.
        :param request_id: Idempotency identifier.
        :param scope: Folder ancestry at commit time.
        :returns: None.
        :raises sqlite3.Error: The association could not be recorded.
        """
        self.db.execute(
            "INSERT INTO receipt_targets(owner,request,scope) VALUES(?,?,?)",
            (owner, request_id, json.dumps(scope)),
        )

    def read_receipt(
        self, owner: str, request_id: str, fingerprint: str = "", user: DeskIdentity | None = None
    ) -> dict[str, str] | None:
        """Look up the original result without replaying a save or deletion.

        :param owner: Authenticated editor.
        :param request_id: Client-generated request identifier.
        :param user: Current grants for direct receipt inspection.
        :param fingerprint: Expected operation identity, empty for lookup only.
        :returns: Recorded version metadata or None if never committed.
        :raises ProtocolError: The same key identifies a different mutation.
        """
        row = self.db.execute(
            "SELECT * FROM template_receipts WHERE owner=? AND request=?", (owner, request_id)
        ).fetchone()
        if row is None:
            return None
        if user:
            target = self.db.execute(
                "SELECT scope FROM receipt_targets WHERE owner=? AND request=?",
                (owner, request_id),
            ).fetchone()
            user.require_access(VIEW, tuple(json.loads(target[0])) if target else ("",))
        if fingerprint and fingerprint != row["fingerprint"]:
            raise ProtocolError("request_changed")
        result: dict[str, str] = json.loads(row["result"])
        return result
