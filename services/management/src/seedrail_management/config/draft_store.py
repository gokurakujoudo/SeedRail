"""Keep private working copies, preview evidence and publication intents in Management."""

import hashlib
import json
import sqlite3
from typing import Any, cast
from uuid import uuid4

from seedrail_contracts.rpc_transport import ProtocolError

from ..identity.access_store import AccessStore


def content_key(value: object) -> str:
    """Identify the exact input independent of JSON key order.

    :param value: JSON document.
    :returns: Content fingerprint.
    """
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


class DraftStore:
    """Serialize edits by revision and associate commits with their original caller."""

    def __init__(self, store: AccessStore):
        """Install tables on the shared Management connection.

        :param store: Process-owned identity and audit store.
        :returns: None.
        :raises sqlite3.Error: Schema creation failed.
        """
        self.store = store
        self.db = store.db
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS config_drafts(
            id TEXT PRIMARY KEY, repo TEXT, owner TEXT, base TEXT, parent TEXT,
            revision INTEGER, changes TEXT, evidence TEXT, tip TEXT);
        CREATE TABLE IF NOT EXISTS config_checks(
              owner TEXT, request TEXT, snapshot TEXT, samples TEXT, PRIMARY KEY(owner,request));
            CREATE TABLE IF NOT EXISTS config_commits(
            owner TEXT, request TEXT, fingerprint TEXT, draft TEXT, repo TEXT,
            previous TEXT, target TEXT, status TEXT, PRIMARY KEY(owner,request));
        """)

    def list_drafts(self, repo: str, owner: str) -> list[dict[str, Any]]:
        """Return only the current user's private drafts.

        :param repo: Repository identity.
        :param owner: Authenticated user.
        :returns: Draft metadata and pending receipt identifiers.
        """
        return [
            dict(row)
            for row in self.db.execute(
                """
            SELECT id,base,parent,tip,revision,
            (SELECT request FROM config_commits WHERE draft=id AND status='pending') pending
            FROM config_drafts WHERE repo=? AND owner=? ORDER BY rowid DESC""",
                (repo, owner),
            )
        ]

    def read_draft(self, repo: str, owner: str, identity: str) -> sqlite3.Row:
        """Read one owner-scoped working copy.

        :param repo: Verified repository identity.
        :param owner: Authenticated user.
        :param identity: Draft ID.
        :returns: Frozen row from the current transaction.
        :raises ProtocolError: The draft is missing or belongs to another user or repository.
        """
        row = self.db.execute(
            "SELECT * FROM config_drafts WHERE repo=? AND owner=? AND id=?", (repo, owner, identity)
        ).fetchone()
        if not row:
            raise ProtocolError("draft_unavailable", 404)
        return cast(sqlite3.Row, row)

    def create_draft(self, repo: str, owner: str, base: str, parent: str) -> str:
        """Fork only the production head or a published daughter of that exact head.

        :param repo: Repository identity.
        :param owner: Verified author.
        :param base: Current main commit.
        :param parent: Selected starting commit.
        :returns: New private draft key.
        :raises ProtocolError: The chosen source was based on an older main.
        """
        if (
            parent != base
            and not self.db.execute(
                """SELECT 1 FROM config_commits c
            JOIN config_drafts d ON d.id=c.draft WHERE d.repo=? AND d.base=? AND
            c.target=? AND c.status='committed'""",
                (repo, base, parent),
            ).fetchone()
        ):
            raise ProtocolError("production_changed")
        key = uuid4().hex
        self.db.execute(
            "INSERT INTO config_drafts VALUES(?,?,?,?,?,0,'{}','{}','')",
            (key, repo, owner, base, parent),
        )
        return key

    def check_revision(self, row: sqlite3.Row, revision: int) -> None:
        """Recheck ownership, revision and unresolved intents after asynchronous work.

        :param row: Original authorized snapshot.
        :param revision: Client's expected revision.
        :returns: None.
        :raises ProtocolError: An edit or commit won the race.
        """
        if (
            self.read_draft(row["repo"], row["owner"], row["id"])["revision"] != revision
            or row["revision"] != revision
        ):
            raise ProtocolError("draft_changed")
        if self.db.execute(
            "SELECT 1 FROM config_commits WHERE draft=? AND status='pending'", (row["id"],)
        ).fetchone():
            raise ProtocolError("receipt_pending")

    def save_changes(self, key: str, original: dict[str, str], files: dict[str, str]) -> None:
        """Keep only the private delta and invalidate all prior evidence.

        :param key: Verified draft.
        :param original: Last committed files.
        :param files: Replacement working tree.
        :returns: None.
        """
        delta = {
            p: files.get(p)
            for p in original.keys() | files.keys()
            if original.get(p) != files.get(p)
        }
        self.db.execute(
            "UPDATE config_drafts SET revision=revision+1,changes=?,evidence='{}' WHERE id=?",
            (json.dumps(delta), key),
        )

    def find_receipt(self, owner: str, request: str) -> sqlite3.Row | None:
        """Look up a single immutable submission.

        :param owner: Authenticated author.
        :param request: Idempotency key.
        :returns: Original receipt if any.
        """
        receipt: sqlite3.Row | None = self.db.execute(
            "SELECT * FROM config_commits WHERE owner=? AND request=?", (owner, request)
        ).fetchone()
        return receipt

    def finish_commit(self, row: sqlite3.Row, status: str) -> dict[str, str]:
        """Advance a draft once or keep it blocked when the branch diverged.

        :param row: Journaled request.
        :param status: Reconciled outcome.
        :returns: Stable public result for this request.
        """
        if row["status"] == "pending" and status != "pending":
            with self.db:
                self.db.execute(
                    "UPDATE config_commits SET status=? WHERE owner=? AND request=?",
                    (status, row["owner"], row["request"]),
                )
                if status == "committed":
                    self.db.execute(
                        """UPDATE config_drafts SET parent=?,tip=?,revision=revision+1,
                        changes='{}',evidence='{}' WHERE id=?""",
                        (row["target"], row["target"], row["draft"]),
                    )
                self.store.write_event(
                    row["owner"],
                    "config_commit",
                    status,
                    row["request"],
                    context=f"{row['repo']}/{row['draft']}/{row['target']}",
                )
        return dict(
            status=status, target=row["target"], request_id=row["request"], draft=row["draft"]
        )

    def resolve_receipt(self, row: sqlite3.Row, branches: dict[str, str]) -> dict[str, str]:
        """Repair an interrupted receipt without replaying a Git write.

        :param row: Existing journal intent.
        :param branches: Observed local branch heads.
        :returns: Confirmed result or pending if an outside writer intervened.
        """
        status = row["status"]
        if status == "pending":
            head = branches.get("seedrail/" + row["draft"], "")
            if head == row["target"]:
                status = "committed"
            elif head == row["previous"]:
                status = "not_committed"
        return self.finish_commit(row, status)
