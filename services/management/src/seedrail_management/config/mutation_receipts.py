"""Store scoped acknowledgements for configuration mutations."""

import json
import sqlite3

from seedrail_contracts.rpc_transport import ProtocolError

from ..identity.folder_access import VIEW, DeskIdentity, template_path


class MutationReceipts:
    """Authorize immutable change metadata against historical and current scope."""

    db: sqlite3.Connection

    def bind_receipt(
        self, owner: str, request_id: str, template: str, scope: tuple[str, ...]
    ) -> None:
        """Associate an acknowledgement with its original folder and live template.

        :param owner: Request author.
        :param request_id: Idempotency identifier.
        :param template: Affected template or an empty directory-only reference.
        :param scope: Folder ancestry at commit time.
        :returns: None.
        :raises sqlite3.Error: The association could not be recorded.
        """
        self.db.execute(
            "INSERT INTO receipt_targets VALUES(?,?,?,?)",
            (owner, request_id, template, json.dumps(scope)),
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
                "SELECT template,scope FROM receipt_targets WHERE owner=? AND request=?",
                (owner, request_id),
            ).fetchone()
            if target:
                user.require_access(VIEW, tuple(json.loads(target[1])))
                if target[0]:
                    user.require_access(VIEW, template_path(self.db, target[0]))
            else:
                user.require_access(VIEW, ("",))
        if fingerprint and fingerprint != row["fingerprint"]:
            raise ProtocolError("request_changed")
        result: dict[str, str] = json.loads(row["result"])
        return result
