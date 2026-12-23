"""Organize templates in a shared SQLite tree without changing group identifiers."""

import sqlite3
from uuid import uuid4

from seedrail_contracts.rpc_transport import ProtocolError

from .config_models import ConfigRequest
from .config_rules import check_name

FOLDER_ACTIONS = ("create_folder", "update_folder", "delete_folder", "move_file")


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
                template TEXT PRIMARY KEY, folder_id TEXT NOT NULL, stamp TEXT NOT NULL,
                head TEXT, active INTEGER NOT NULL DEFAULT 0)""")
            if "folder_id" not in {
                r["name"] for r in db.execute("PRAGMA table_info(template_groups)")
            }:
                db.execute(
                    "ALTER TABLE template_groups ADD COLUMN folder_id TEXT NOT NULL DEFAULT ''"
                )
                db.execute("ALTER TABLE template_groups ADD COLUMN stamp TEXT NOT NULL DEFAULT ''")
                db.execute("ALTER TABLE template_groups ADD COLUMN head TEXT")
                db.execute(
                    "ALTER TABLE template_groups ADD COLUMN active INTEGER NOT NULL DEFAULT 0"
                )
                db.execute("UPDATE template_groups SET stamp=lower(hex(randomblob(16)))")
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
            "INSERT INTO template_groups(template,folder_id,stamp) VALUES(?,?,?)",
            (item.template, destination, uuid4().hex),
        )
        return True

    def move_file(self, item: ConfigRequest) -> dict[str, str]:
        """Move a group and all its versions by changing only the file location.

        :param item: Group ID, expected location stamp and destination folder.
        :returns: Destination and replacement location stamp.
        :raises ProtocolError: The group or folder is missing or the location changed.
        """
        check_name(item.template)
        destination = self.check_destination(item.folder_id)
        row = self.db.execute(
            "SELECT stamp FROM template_groups WHERE template=?", (item.template,)
        ).fetchone()
        if row is None:
            raise ProtocolError("unknown_template", 404)
        if row["stamp"] != item.stamp:
            raise ProtocolError("file_changed")
        stamp = uuid4().hex
        self.db.execute(
            "UPDATE template_groups SET folder_id=?,stamp=? WHERE template=?",
            (destination, stamp, item.template),
        )
        return dict(folder_id=destination, stamp=stamp)

    def change_folder(self, action: str, item: ConfigRequest) -> dict[str, str]:
        """Check the selected folder's identity before moving, renaming or deleting it.

        :param action: Authorized folder mutation.
        :param item: Current folder stamp and requested change.
        :returns: Folder identity with its fresh stamp or a deletion receipt.
        :raises ProtocolError: A stale, missing or nonempty folder prevents the operation.
        """
        if action == "create_folder":
            return self.save_folder(item, uuid4().hex, create=True)
        row = self.db.execute(
            "SELECT stamp FROM template_folders WHERE folder_id=?", (item.folder_id,)
        ).fetchone()
        if row is None or not item.folder_id:
            raise ProtocolError("unknown_folder", 404)
        if row["stamp"] != item.stamp:
            raise ProtocolError("folder_changed")
        if action == "update_folder":
            return self.save_folder(item, item.folder_id, create=False)
        if self.db.execute(
            """SELECT 1 FROM template_folders WHERE parent_id=?
               UNION ALL SELECT 1 FROM template_groups WHERE folder_id=? LIMIT 1""",
            (item.folder_id, item.folder_id),
        ).fetchone():
            raise ProtocolError("folder_not_empty")
        self.db.execute("DELETE FROM template_folders WHERE folder_id=?", (item.folder_id,))
        return dict(deleted=item.folder_id)

    def save_folder(self, item: ConfigRequest, folder_id: str, *, create: bool) -> dict[str, str]:
        """Keep sibling names unique and prevent a folder becoming its own ancestor.

        :param item: Desired parent and display name.
        :param folder_id: Existing or freshly assigned identity.
        :param create: Insert a new folder when true, otherwise change only this folder.
        :returns: Folder identity and current change stamp.
        :raises ProtocolError: Invalid parent, cycle or duplicate sibling name.
        """
        name = check_name(item.name)
        parent = self.check_destination(item.parent_id)
        if (
            not create
            and self.db.execute(
                """WITH RECURSIVE ancestors(id) AS (
                SELECT ? UNION ALL
                SELECT parent_id FROM template_folders JOIN ancestors ON folder_id=id
            ) SELECT 1 FROM ancestors WHERE id=?""",
                (parent, folder_id),
            ).fetchone()
        ):
            raise ProtocolError("folder_cycle")
        stamp = uuid4().hex
        values = (parent, name, name.casefold(), stamp, folder_id)
        try:
            if create:
                self.db.execute(
                    "INSERT INTO template_folders(parent_id,name,name_key,stamp,folder_id) VALUES(?,?,?,?,?)",
                    values,
                )
            else:
                self.db.execute(
                    "UPDATE template_folders SET parent_id=?,name=?,name_key=?,stamp=? WHERE folder_id=?",
                    values,
                )
        except sqlite3.IntegrityError as exc:
            raise ProtocolError("folder_exists") from exc
        return dict(folder_id=folder_id, stamp=stamp)
