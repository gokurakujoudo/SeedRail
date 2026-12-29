"""Locate direct LCL group references without executing downstream drafts."""

import ast
import io
import sqlite3
import tokenize
from typing import Any

from ..identity.folder_access import VIEW, DeskIdentity, folder_path
from .impact_cache import ImpactCache


def find_references(source: str, template: str) -> list[tuple[int, str]]:
    """Find dot and string-index references, keeping dynamic or incomplete paths uncertain.

    :param source: Visible LCL file, possibly an incomplete draft.
    :param template: Exact template identifier, independent of the current task names.
    :returns: Source line and task name, empty for an indirect or unresolved reference.
    """
    hits: list[tuple[int, str]] = []
    if "groups" not in source:
        return hits
    try:
        tokens = [
            token
            for token in tokenize.generate_tokens(io.StringIO(source).readline)
            if token.type not in (tokenize.COMMENT, tokenize.NL, tokenize.INDENT, tokenize.DEDENT)
            and token.string.strip()
        ]
        words = [t.string for t in tokens] + [""] * 4
        for i, token in enumerate(tokens):
            if token.string != "groups":
                continue
            line = token.start[0]
            if words[i + 1] == ".":
                target, j = words[i + 2], i + 3
            elif (
                words[i + 1] == "["
                and words[i + 3] == "]"
                and tokens[i + 2].type == tokenize.STRING
            ):
                target, j = ast.literal_eval(words[i + 2]), i + 4
            else:
                hits.append((line, ""))
                continue
            if target != template:
                continue
            depth = 0
            while j < len(tokens):
                word = words[j]
                depth += (word == "(") - (word == ")")
                j += 1
                if depth <= 0:
                    break
            hits.append((line, words[j + 1] if words[j] == "." else ""))
    except tokenize.TokenError, ValueError, SyntaxError:
        hits.append((0, ""))
    return hits


def list_references(
    db: sqlite3.Connection, user: DeskIdentity, template: str, cache: ImpactCache
) -> tuple[list[dict[str, Any]], bool]:
    """Read visible active files, current main, named drafts and submitted review snapshots.

    :param db: Consistent Management connection.
    :param user: Caller authorized separately for every referencing template.
    :param template: Target group whose original and proposed names are both relevant.
    :param cache: Source positions only. Version details and grants come from this request.
    :returns: Matching positions and a flag indicating an explicit scan limit.
    :raises sqlite3.Error: Configuration history is unavailable.
    """
    matches: list[dict[str, Any]] = []
    rows = db.execute("""
        SELECT v.template,g.folder_id,v.version,v.stamp,v.branch,v.official,v.source,
          p.version=v.version AS active,NULL AS pr FROM template_versions v
        JOIN template_groups g ON g.template=v.template
        LEFT JOIN seed_publications p ON p.template=v.template
        WHERE v.branch IS NOT NULL OR g.head=v.version OR p.version=v.version
        UNION ALL
        SELECT o.template,o.folder_id,o.version,r.stamp,o.branch,NULL,r.source,0,o.pr
        FROM review_overview o JOIN review_rounds r USING(pr,revision)
        WHERE o.state='open' ORDER BY 1,3""")
    for row in rows:
        if not user.allows_access(VIEW, folder_path(db, row["folder_id"])):
            continue
        item = dict(row)
        source = item.pop("source")
        key, hits = cache.references.read_source(template, source)
        if hits is None:
            hits = find_references(source, template)
            cache.references.store_result(key, hits[:301])
        for line, task in hits:
            if len(matches) >= 300:
                return matches, True
            matches.append(dict(item, line=line, task=task))
    return matches, False
