"""Organize templates in a shared SQLite tree without changing group identifiers."""

import sqlite3
from uuid import uuid4

from seedrail_contracts.rpc_transport import ProtocolError

from .config_models import ConfigRequest
from .config_rules import check_name

FOLDER_ACTIONS = ("create_folder", "rename_folder", "delete_folder")


class FolderStore:
    """Use the version library's transaction for every change to the folder tree."""

    def __init__(self, db: sqlite3.Connection) -> None:
        """Place existing templates in the root once and preserve their version records.

        :param db: The Management connection, shared with the receipt and audit stores.
        :returns: None.
        :raises sqlite3.Error: Installation failed and the schema changes were rolled back.
        """
        self.db = db
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS template_folders(
                folder_id TEXT PRIMARY KEY, parent_id TEXT NOT NULL, name TEXT NOT NULL,
                name_key TEXT NOT NULL, stamp TEXT NOT NULL, UNIQUE(parent_id, name_key))""")
            db.execute("""CREATE TABLE IF NOT EXISTS template_groups(
                template TEXT PRIMARY KEY, folder_id TEXT NOT NULL,
                head TEXT, active INTEGER NOT NULL DEFAULT 0)""")
            if "folder_id" not in {
                r["name"] for r in db.execute("PRAGMA table_info(template_groups)")
            }:
                db.execute(
                    "ALTER TABLE template_groups ADD COLUMN folder_id TEXT NOT NULL DEFAULT ''"
                )
                db.execute("ALTER TABLE template_groups ADD COLUMN head TEXT")
                db.execute(
                    "ALTER TABLE template_groups ADD COLUMN active INTEGER NOT NULL DEFAULT 0"
                )
            db.execute("CREATE INDEX IF NOT EXISTS files_by_folder ON template_groups(folder_id)")

    def check_destination(self, folder_id: str | None) -> str:
        """Accept the root or an existing folder and reject a missing destination.

        :param folder_id: Opaque folder ID or an explicit empty root ID.
        :returns: Checked destination.
        :raises ProtocolError: The destination is missing or has been removed.
        """
        if folder_id is None or (
            folder_id
            and not self.db.execute(
                "SELECT 1 FROM template_folders WHERE folder_id=?", (folder_id,)
            ).fetchone()
        ):
            raise ProtocolError("unknown_folder", 404)
        return folder_id

    def ensure_template(self, item: ConfigRequest) -> bool:
        """Create a file in the selected folder or add a branch to a known template.

        :param item: A destination makes this a request for a new template only.
        :returns: True if the caller must initialize main in the same transaction.
        :raises ProtocolError: The name is taken or the destination no longer exists.
        """
        if self.db.execute(
            "SELECT 1 FROM template_groups WHERE template=?", (item.template,)
        ).fetchone():
            if item.folder_id is not None:
                raise ProtocolError("template_exists")
            return False
        destination = self.check_destination(item.folder_id or "")
        self.db.execute(
            "INSERT INTO template_groups(template,folder_id) VALUES(?,?)",
            (item.template, destination),
        )
        return True

    def change_folder(self, action: str, item: ConfigRequest) -> dict[str, str]:
        """Check the selected folder's identity before renaming or deleting it.

        :param action: Authorized folder mutation.
        :param item: Current folder stamp and requested change.
        :returns: Folder identity with its fresh stamp or a deletion receipt.
        :raises ProtocolError: A stale, missing or nonempty folder prevents the operation.
        """
        if action == "create_folder":
            return self.save_folder(item, self.check_destination(item.parent_id))
        if item.parent_id is not None:
            raise ProtocolError("unexpected_parent", 422)
        row = self.db.execute(
            "SELECT stamp FROM template_folders WHERE folder_id=?", (item.folder_id,)
        ).fetchone()
        if row is None or not item.folder_id:
            raise ProtocolError("unknown_folder", 404)
        if row["stamp"] != item.stamp:
            raise ProtocolError("folder_changed")
        if action == "rename_folder":
            return self.save_folder(item)
        if self.db.execute(
            """SELECT 1 FROM template_folders WHERE parent_id=?
               UNION ALL SELECT 1 FROM template_groups WHERE folder_id=? LIMIT 1""",
            (item.folder_id, item.folder_id),
        ).fetchone():
            raise ProtocolError("folder_not_empty")
        self.db.execute("DELETE FROM template_folders WHERE folder_id=?", (item.folder_id,))
        return dict(deleted=item.folder_id)

    def save_folder(self, item: ConfigRequest, parent: str | None = None) -> dict[str, str]:
        """Create a folder or rename it in place while keeping sibling names unique.

        :param item: Display name and the existing folder ID for a rename.
        :param parent: Validated parent for creation, including the empty root ID.
            A rename never writes the parent column.
        :returns: Folder ID and the new change stamp.
        :raises ProtocolError: The name is invalid or already taken by a sibling.
        """
        name = check_name(item.name)
        stamp = uuid4().hex
        folder_id = uuid4().hex if parent is not None else item.folder_id
        assert folder_id
        values = (name, name.casefold(), stamp, folder_id)
        try:
            if parent is not None:
                self.db.execute(
                    "INSERT INTO template_folders(parent_id,name,name_key,stamp,folder_id) VALUES(?,?,?,?,?)",
                    (parent, *values),
                )
            else:
                self.db.execute(
                    "UPDATE template_folders SET name=?,name_key=?,stamp=? WHERE folder_id=?",
                    values,
                )
        except sqlite3.IntegrityError as exc:
            raise ProtocolError("folder_exists") from exc
        return dict(folder_id=folder_id, stamp=stamp)
