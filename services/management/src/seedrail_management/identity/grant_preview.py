"""Compare direct grants on a consistent snapshot of the account and folder tree."""

import hashlib
import hmac
import json
import sqlite3
from collections import defaultdict, deque

from seedrail_contracts.rpc_messages import WireRecord
from seedrail_contracts.rpc_transport import ProtocolError

from .folder_access import APPROVE, EDIT, EXECUTE, TEMPORARY, VIEW, DeskIdentity

# Match the partial index in AccessStore. A token rotation or an intervening edit
# that restores the original grants must also invalidate an old confirmation.
ACCOUNT_QUERY = """
    SELECT p.rights, coalesce(a.enabled,1) AS enabled,
           a.password IS NOT NULL AS has_password, p.digest IS NOT NULL AS has_token,
           (SELECT max(seq) FROM audit_events WHERE principal=p.name
            AND operation IN ('grants','local_access','password','account')) AS last_change
    FROM principals p LEFT JOIN accounts a ON a.name=p.name
"""
CAPABILITIES = (
    VIEW,
    EDIT,
    APPROVE,
    "task_view",
    EXECUTE,
    "read_formal",
    TEMPORARY,
    "read_temporary",
    "audit",
)
type GrantSources = dict[str, dict[str, set[str]]]
type GrantEvidence = dict[str, list[dict[str, str]]]
type PendingFolder = tuple[str, frozenset[str], frozenset[str]]


class PublicAccount(DeskIdentity):
    """Expose credential presence and a version tied to the visible folder tree.

    :param enabled: Whether the account can use its grants.
    :param has_password: Whether a web password is configured.
    :param has_token: Whether a personal automation token is configured.
    :param revision: Version of this account and the current folder tree.
    """

    enabled: bool
    has_password: bool
    has_token: bool
    revision: str


class GrantProposal(WireRecord):
    """Inspect one folder in detail while checking all current folders.

    :param user: Full proposed direct grants for the target account.
    :param folder_id: Focused folder, with the empty string for root.
    :param revision: Target version observed by the current editor.
    """

    user: DeskIdentity
    folder_id: str = ""
    revision: str = ""

    def sign_review(self, key: bytes, tab: str) -> str:
        """Bind the full proposal to the reviewing document and this server.

        :param key: Random key held in memory for this Management instance.
        :param tab: Authenticated administrator tab.
        :returns: Confirmation bound to the proposal, independent of array order.
        """
        body = json.dumps(
            [
                tab,
                self.revision,
                self.folder_id,
                self.user.principal,
                sorted(self.user.rights),
                {name: sorted(rights) for name, rights in self.user.folders.items()},
            ],
            sort_keys=True,
        )
        return hmac.digest(key, body.encode(), "sha256").hex()


def read_sources(sources: GrantSources, path: tuple[str, ...]) -> GrantEvidence:
    """Explain all overlapping grants in root-to-leaf order.

    :param sources: Direct grants for each capability.
    :param path: Live folder ancestry.
    :returns: Source list per capability. Empty lists indicate no grant.
    """
    return {
        right: [
            dict(folder_id=folder, right=direct)
            for folder in path
            for direct in sorted(by_folder.get(folder, ()))
        ]
        for right, by_folder in sources.items()
    }


class FolderSnapshot:
    """Capture the directory tree once for each roster, preview or save.

    :param db: Management connection within a read or write transaction.
    """

    def __init__(self, db: sqlite3.Connection) -> None:
        """Load all folder IDs, including those outside the proposed grants.

        :param db: Connection in the current transaction.
        :returns: None.
        """
        rows = db.execute(
            "SELECT folder_id,parent_id,name,stamp FROM template_folders ORDER BY folder_id"
        ).fetchall()
        snapshot = [(r[0], r[1], r[2], r[3]) for r in rows]
        self.stamp = hashlib.sha256(json.dumps(snapshot).encode()).hexdigest()
        self.folders = [dict(folder_id=row[0], parent_id=row[1], name=row[2]) for row in rows]
        self.parents: dict[str, str] = {row[0]: row[1] for row in rows}

    def read_account(self, row: sqlite3.Row) -> PublicAccount:
        """Version the account using only public fields and its last change number.

        :param row: One row from ACCOUNT_QUERY.
        :returns: Named grants, credential flags and edit version.
        """
        version = hashlib.sha256(json.dumps([self.stamp, tuple(row)]).encode()).hexdigest()
        return PublicAccount(
            **DeskIdentity.model_validate_json(row["rights"]).model_dump(),
            enabled=bool(row["enabled"]),
            has_password=bool(row["has_password"]),
            has_token=bool(row["has_token"]),
            revision=version,
        )

    def check_scope(self, account: PublicAccount, item: GrantProposal) -> None:
        """Reject incomplete replacements and new grants to retired folders.

        :param account: Saved direct grants.
        :param item: Full proposal.
        :returns: None.
        :raises ProtocolError: The folder, version or full scope cannot be verified.
        """
        if item.revision and item.revision != account.revision:
            raise ProtocolError("account_changed")
        if "folders" not in item.user.model_fields_set:
            raise ProtocolError("incomplete_scope")
        if item.folder_id and item.folder_id not in self.parents:
            raise ProtocolError("unknown_folder", 404)
        for key, rights in item.user.folders.items():
            if key not in self.parents and (
                key not in account.folders or not rights.issubset(account.folders[key])
            ):
                raise ProtocolError("unknown_folder", 404)
        if not item.revision:
            raise ProtocolError("preview_required")

    def compare_grants(self, account: PublicAccount, item: GrantProposal) -> dict[str, object]:
        """Compare all reachable folders before issuing a confirmation.

        :param account: Current public account.
        :param item: Proposed replacement and directory focus.
        :returns: Every changed capability and all sources on the selected path.
        :raises ProtocolError: A directory is unreachable or the request is stale.
        """
        self.check_scope(account, item)
        current = {right: account.grant_sources(right) for right in CAPABILITIES}
        proposed = {right: item.user.grant_sources(right) for right in CAPABILITIES}
        children: defaultdict[str, list[str]] = defaultdict(list)
        for folder, parent in self.parents.items():
            children[parent].append(folder)
        pending: deque[PendingFolder] = deque([("", frozenset(), frozenset())])
        changes: list[dict[str, object]] = []
        count = 0
        # Pass effective capabilities to children once. Only the focused folder
        # needs the full list of sources across all its ancestors.
        while pending:
            folder, old_parent, new_parent = pending.popleft()
            before = old_parent.union(right for right in CAPABILITIES if folder in current[right])
            after = new_parent.union(right for right in CAPABILITIES if folder in proposed[right])
            pending.extend((child, before, after) for child in children.get(folder, []) if child)
            count += 1
            if after != before:
                changes.append(
                    dict(
                        folder_id=folder, gained=sorted(after - before), lost=sorted(before - after)
                    )
                )
        if count != len(self.folders) + 1:
            raise ProtocolError("incomplete_scope")
        lineage = [item.folder_id]
        while lineage[-1]:
            lineage.append(self.parents[lineage[-1]])
        path = tuple(reversed(lineage))
        return dict(
            principal=account.principal,
            enabled=account.enabled,
            revision=account.revision,
            folder_id=item.folder_id,
            changes=changes,
            complete=True,
            total=count,
            before=read_sources(current, path),
            after=read_sources(proposed, path),
        )
