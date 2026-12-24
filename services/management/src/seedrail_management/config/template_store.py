"""Store independent task group drafts, main versions and mutation receipts."""

import hashlib
import json
import re
import sqlite3
from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

from seedrail_contracts.rpc_transport import ProtocolError

from ..identity.access_store import AccessStore, DeskIdentity
from ..identity.folder_access import folder_path, template_path
from ..reviews.folder_policy import capture_scope, guard_move
from ..reviews.review_schema import confirm_deletion, install_reviews
from .config_models import ConfigRequest
from .config_rules import check_name, check_source
from .folder_store import FOLDER_ACTIONS, FolderStore
from .library_access import check_target
from .main_versions import initialize_main, restore_main
from .mutation_receipts import MutationReceipts


class TemplateStore(MutationReceipts):
    """Use short SQLite transactions shared with the local Management audit trail."""

    def __init__(self, store: AccessStore):
        """Create the single-file version library without opening a production worktree.

        :param store: Local identities and database connection.
        :returns: None.
        :raises sqlite3.Error: Schema installation failed.
        """
        self.store = store
        self.db = store.db
        self.folders = FolderStore(self.db)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS publication_revision(template TEXT PRIMARY KEY,sequence INTEGER);
        CREATE TABLE IF NOT EXISTS seed_publications(template TEXT PRIMARY KEY, version TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS template_versions(
            version TEXT PRIMARY KEY, template TEXT NOT NULL, branch TEXT, name_key TEXT,
            official INTEGER, owner TEXT NOT NULL, source TEXT NOT NULL, stamp TEXT NOT NULL,
            note TEXT NOT NULL, updated TEXT NOT NULL,
            CHECK ((official IS NULL AND branch IS NOT NULL AND name_key IS NOT NULL)
                OR (official>0 AND branch IS NULL AND name_key IS NULL)),
            UNIQUE(template,name_key), UNIQUE(template,official));
        CREATE TABLE IF NOT EXISTS receipt_targets(owner TEXT,request TEXT,template TEXT,scope TEXT,PRIMARY KEY(owner,request));
        CREATE TABLE IF NOT EXISTS template_receipts(
            owner TEXT, request TEXT, fingerprint TEXT, result TEXT, PRIMARY KEY(owner,request));
        """)
        restore_main(self.db)
        install_reviews(self.db)

    def list_versions(self) -> dict[str, Any]:
        """Return current publication flags without exposing source text.

        :returns: One snapshot of folders, main pointers and named drafts.
        :raises sqlite3.Error: Database read failed.
        """
        with self.db:
            self.db.execute("BEGIN")
            files: list[dict[str, Any]] = []
            for row in self.db.execute("""SELECT g.template,g.folder_id,g.stamp,g.head,g.active,p.version AS published,
                v.source,COALESCE(x.sequence,0) AS sequence FROM template_groups g LEFT JOIN seed_publications p USING(template)
                LEFT JOIN template_versions v ON v.version=p.version LEFT JOIN publication_revision x USING(template) ORDER BY g.template"""):
                metadata = dict(row, active=bool(row["active"]))
                raw = str(metadata.pop("source") or "")
                metadata["disabled"] = bool(
                    re.search(r"^enabled\s*:\s*False\s*(?:#.*)?$", raw, re.MULTILINE)
                )
                files.append(metadata)
            return dict(
                reviews=[
                    dict(row)
                    for row in self.db.execute("SELECT * FROM review_overview ORDER BY pr DESC")
                ],
                templates=[file["template"] for file in files],
                files=files,
                folders=[
                    dict(row)
                    for row in self.db.execute(
                        "SELECT folder_id,parent_id,name,stamp FROM template_folders ORDER BY parent_id,name_key"
                    )
                ],
                versions=[
                    dict(row)
                    for row in self.db.execute("""SELECT version,template,branch,official,
                    owner,stamp,note,updated FROM template_versions
                    ORDER BY template,official DESC,updated DESC""")
                ],
            )

    def read_version(self, item: ConfigRequest) -> sqlite3.Row:
        """Resolve an opaque identifier only within its group.

        :param item: Template ID, version ID and optional expected stamp for reading.
        :returns: Saved branch or imported main version.
        :raises ProtocolError: Missing version or obsolete copy.
        """
        row = self.db.execute(
            "SELECT * FROM template_versions WHERE template=? AND version=?",
            (item.template, item.version),
        ).fetchone()
        if row is None:
            raise ProtocolError("unknown_version", 404)
        if item.stamp and item.stamp != row["stamp"]:
            raise ProtocolError("version_changed")
        return cast(sqlite3.Row, row)

    def apply_change(
        self, owner: str, action: str, item: ConfigRequest, user: DeskIdentity | None = None
    ) -> dict[str, str]:
        """Commit a library change with its receipt and audit event.

        :param user: Authenticated grants for an HTTP request.
        :param owner: Verified editor identity.
        :param action: Authorized mutation route.
        :param item: Single-file input and idempotency key.
        :returns: Original or new acknowledgement, with no source text.
        :raises ProtocolError: Stale, forbidden or invalid operation.
        :raises sqlite3.Error: All database changes are rolled back.
        """
        if not item.request_id:
            raise ProtocolError("request_id_required", 422)
        # A retry from a client without directory fields keeps its original fingerprint.
        omitted = {"name", "folder_id", "parent_id", "pr", "revision"} - item.model_fields_set
        fingerprint = hashlib.sha256(
            (action + item.model_dump_json(exclude=omitted)).encode()
        ).hexdigest()
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if user:
                check_target(self.db, user, action, item)
            receipt = self.read_receipt(owner, item.request_id, fingerprint)
            if receipt:
                return receipt
            old = folder_path(self.db, item.folder_id or "") if action == "delete_folder" else ()
            before = None
            if action in ("move_file", "update_folder"):
                before = guard_move(self.store, owner, action, item)
            if action == "move_file":
                result = self.folders.move_file(item)
            elif action in FOLDER_ACTIONS:
                result = self.folders.change_folder(action, item)
            else:
                check_name(item.template)
                if action in {"save_as", "import", "create_template"}:
                    result = self.create_version(owner, action, item)
                else:
                    result = self.change_branch(owner, action, item)
            self.db.execute(
                "INSERT INTO template_receipts VALUES(?,?,?,?)",
                (owner, item.request_id, fingerprint, json.dumps(result)),
            )
            if action in ("create_folder", "update_folder", "delete_folder"):
                self.bind_receipt(
                    owner, item.request_id, "", old or folder_path(self.db, result["folder_id"])
                )
            else:
                self.bind_receipt(
                    owner, item.request_id, item.template, template_path(self.db, item.template)
                )
            if before:
                self.store.write_event(
                    owner,
                    "config_move",
                    "changed",
                    item.request_id,
                    context=json.dumps(
                        dict(before=before, after=capture_scope(self.db, action, item))
                    ),
                )
            context = result.copy()
            if action in {"create_folder", "update_folder"}:
                context.update(name=item.name, parent_id=item.parent_id or "")
            elif action != "delete_folder":
                context["template"] = item.template
            self.store.write_event(
                owner,
                "config_" + action,
                "deleted" if action in {"delete", "delete_folder"} else "saved",
                item.request_id,
                context=json.dumps(context),
            )
            return result

    def create_version(self, owner: str, action: str, item: ConfigRequest) -> dict[str, str]:
        """Create a named draft or initialize a new group with an inactive main.

        :param owner: Editor or importing administrator.
        :param action: Save a branch or import the first main version.
        :param item: Draft name and source copy, or the uploaded group text.
        :returns: Opaque identity and current write token.
        :raises ProtocolError: A group or branch already exists, or the input is incomplete.
        :raises sqlite3.Error: The version or main pointer could not be stored.
        """
        source = item.source
        if action != "save_as":
            if item.official is not None or item.branch or item.version or item.stamp:
                raise ProtocolError("invalid_main_import", 422)
            if action == "create_template" and source is not None:
                raise ProtocolError("invalid_main_import", 422)
            if action == "import":
                source = check_source(source or "")
            self.folders.ensure_template(
                item.model_copy(update={"folder_id": item.folder_id or ""})
            )
            return initialize_main(self.db, item.template, owner, source, item.note)

        branch = check_name(item.branch)
        name_key = branch.casefold()
        if name_key == "main" or item.official is not None:
            raise ProtocolError("reserved_main", 422)
        if item.version:
            copied = self.read_version(item)
            if item.stamp != copied["stamp"]:
                raise ProtocolError("version_changed")
            if source is None:
                source = copied["source"]
        if source is None:
            raise ProtocolError("source_required", 422)
        if self.folders.ensure_template(item):
            initialize_main(self.db, item.template, owner)
        version, stamp = uuid4().hex, uuid4().hex
        try:
            self.db.execute(
                "INSERT INTO template_versions VALUES(?,?,?,?,NULL,?,?,?,?,?)",
                (
                    version,
                    item.template,
                    branch,
                    name_key,
                    owner,
                    check_source(source),
                    stamp,
                    item.note,
                    datetime.now(UTC).isoformat(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ProtocolError("branch_exists") from exc
        return dict(version=version, stamp=stamp)

    def change_branch(self, owner: str, action: str, item: ConfigRequest) -> dict[str, str]:
        """Overwrite or discard exactly the selected owner's current draft.

        :param owner: Authenticated principal, including administrators.
        :param action: Save or delete.
        :param item: Expected write token and optional replacement content.
        :returns: Updated token or deleted identity.
        :raises ProtocolError: Not the owner, stale write token or invalid input.
        """
        row = self.read_version(item)
        if row["official"] is not None or row["owner"] != owner:
            raise ProtocolError("branch_owner_required", 403)
        if item.stamp != row["stamp"]:
            raise ProtocolError("version_changed")
        if action == "delete":
            confirm_deletion(self.db, owner, item)
            self.db.execute("DELETE FROM template_versions WHERE version=?", (item.version,))
            return dict(deleted=item.version)
        if item.source is None or item.branch or item.official is not None:
            raise ProtocolError("invalid_overwrite", 422)
        stamp = uuid4().hex
        self.db.execute(
            "UPDATE template_versions SET stamp=?,source=?,note=?,updated=? WHERE version=?",
            (
                stamp,
                check_source(item.source),
                item.note,
                datetime.now(UTC).isoformat(),
                item.version,
            ),
        )
        return dict(version=item.version, stamp=stamp)
