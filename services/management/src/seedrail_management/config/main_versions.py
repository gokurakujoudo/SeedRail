"""Initialize the first main snapshot independently of branch edits and activation."""

import json
import sqlite3
from datetime import UTC, datetime
from uuid import uuid4


def initialize_main(
    db: sqlite3.Connection, template: str, owner: str, source: str | None = None, note: str = ""
) -> dict[str, str]:
    """Store v1 and its inactive head inside the caller's creation transaction.

    :param db: Open template library with a write transaction.
    :param template: Stable group ID from the new file or the imported header.
    :param owner: Identity that created the group.
    :param source: Imported file text. A blank project receives a disabled starter.
    :param note: Optional description supplied with the import.
    :returns: Group ID, immutable snapshot ID and comparison token.
    :raises sqlite3.Error: The first snapshot or its pointer could not be stored.
    """
    if source is None:
        name = json.dumps(template, ensure_ascii=False)
        source = f"__LCL_VERSION__: 1\ntask_group_template_id: {name}\nenabled: False\n"
    version, stamp = uuid4().hex, uuid4().hex
    db.execute(
        """INSERT INTO template_versions
        (version,template,official,owner,source,stamp,note,updated)
        VALUES(?,?,1,?,?,?,?,?)""",
        (version, template, owner, source, stamp, note, datetime.now(UTC).isoformat()),
    )
    db.execute("UPDATE template_groups SET head=?,active=0 WHERE template=?", (version, template))
    return dict(template=template, version=version, stamp=stamp)


def restore_main(db: sqlite3.Connection) -> None:
    """Repair groups that predate the first mandatory main snapshot.

    Preserve detached reference files outside the graph. Draft authors retain their
    original versions, stamps and ownership even if no branches remain.

    :param db: Management library after the folder and version schemas are ready.
    :returns: None.
    :raises sqlite3.Error: The archive or starter snapshots could not be stored.
    """
    with db:
        db.execute("BEGIN IMMEDIATE")
        missing = db.execute("SELECT template FROM template_groups WHERE head IS NULL").fetchall()
        for (template,) in missing:
            refs = " FROM template_versions WHERE template=? AND branch IS NULL"
            if db.execute("SELECT 1" + refs, (template,)).fetchone():
                db.execute("""CREATE TABLE IF NOT EXISTS legacy_template_references AS
                    SELECT * FROM template_versions WHERE 0""")
                db.execute("INSERT INTO legacy_template_references SELECT *" + refs, (template,))
                db.execute("DELETE" + refs, (template,))
            initialize_main(db, template, "SeedRail")
