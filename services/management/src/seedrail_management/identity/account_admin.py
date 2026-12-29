"""Manage other accounts without exposing secret hashes or granting desk privileges."""

import secrets
from typing import Literal

from fastapi import FastAPI, Request
from pydantic import Field
from seedrail_contracts.rpc_transport import ProtocolError

from .browser_bindings import TAB_HEADER
from .folder_access import DeskIdentity, folder_path
from .grant_preview import ACCOUNT_QUERY, FolderSnapshot, GrantProposal
from .web_sessions import WebSessions


class AccountUpdate(GrantProposal):
    """Change grants or perform one credential or lifecycle operation.

    :param action: Operation to apply to the named account.
    :param confirmation: Proof of a complete grant preview in this tab.
    :param password: Initial password for creation or reset.
    """

    action: Literal["create", "grant", "disable", "enable", "password", "revoke"]
    confirmation: str = Field(default="", repr=False)
    password: str = Field(default="", repr=False)


def mount_accounts(app: FastAPI, sessions: WebSessions) -> None:
    """Mount administrative routes before the static browser fallback.

    :param app: Management API.
    :param sessions: Account and session journal.
    :returns: None.
    :raises ProtocolError: A registered route receives an unauthorized request.
    """
    db = sessions.db
    review_key = secrets.token_bytes(32)

    @app.get("/v1/one-off-folders")
    async def list_destinations(request: Request) -> dict[str, str]:
        """List folders where this operator can create temporary tasks.

        :param request: Current authenticated request.
        :returns: Authorized IDs and display paths.
        :raises ProtocolError: The operator cannot create temporary tasks.
        """
        user = sessions.check_request(request)
        user.require_access("one_off_task_execute")
        names = {
            "": "Task Group Root",
            **dict(db.execute("SELECT folder_id,name FROM template_folders")),
        }
        return {
            key: " / ".join(names[i] for i in path)
            for key in names
            if user.allows_access("one_off_task_execute", path := folder_path(db, key))
        }

    @app.get("/v1/accounts")
    async def list_accounts(request: Request) -> dict[str, object]:
        """Expose public identity fields to the administrator and auditor.

        :param request: Authenticated read request.
        :returns: Grants, credential presence, versions and directory choices.
        :raises ProtocolError: Account administration is unavailable.
        """
        with db:
            db.execute("BEGIN")
            actor = sessions.check_request(request)
            if actor.principal != "admin":
                actor.require_access("audit")
            scope = FolderSnapshot(db)
            rows = db.execute(ACCOUNT_QUERY + " WHERE p.name!='admin' ORDER BY p.name")
            return dict(
                accounts=[scope.read_account(row).model_dump(mode="json") for row in rows],
                folders=scope.folders,
            )

    def require_admin(request: Request) -> DeskIdentity:
        """Restrict grant simulations and edits to the built-in account.

        :param request: Caller within the current database transaction.
        :returns: Verified administrator.
        :raises ProtocolError: A caller has no administrative authority.
        """
        actor = sessions.check_request(request)
        if actor.principal != "admin":
            raise ProtocolError("permission_denied", 403)
        return actor

    @app.post("/v1/accounts/preview")
    async def preview_account(request: Request) -> dict[str, object]:
        """Explain every changed capability before an administrator replaces grants.

        :param request: Bound administrator tab and proposed grants.
        :returns: Directory comparison and proof of the reviewed replacement.
        :raises ProtocolError: Actor, target or scope validation failed.
        :raises ValueError: Invalid proposal.
        """
        body = await request.body()
        with db:
            db.execute("BEGIN")
            require_admin(request)
            item = GrantProposal.model_validate_json(body)
            name = item.user.principal
            if name == "admin":
                raise ProtocolError("protected_account", 403)
            row = db.execute(ACCOUNT_QUERY + " WHERE p.name=?", (name,)).fetchone()
            if not row:
                raise ProtocolError("unknown_account", 404)
            scope = FolderSnapshot(db)
            result = scope.compare_grants(scope.read_account(row), item)
            result["confirmation"] = item.sign_review(review_key, request.headers[TAB_HEADER])
            return result

    @app.post("/v1/accounts")
    async def update_account(request: Request) -> dict[str, bool]:
        """Apply one action after checking the target inside the write transaction.

        :param request: Protected browser session and selected account.
        :returns: Whether the requested change was applied.
        :raises ProtocolError: The account is protected or the confirmation has expired.
        :raises ValueError: The submitted identity is invalid.
        """
        body = await request.body()
        with db:
            db.execute("BEGIN IMMEDIATE")
            actor = require_admin(request)
            item = AccountUpdate.model_validate_json(body)
            user = item.user
            name = user.principal
            if name == "admin":
                raise ProtocolError("protected_account", 403)
            before = db.execute(ACCOUNT_QUERY + " WHERE p.name=?", (name,)).fetchone()
            if item.action == "create":
                if before:
                    raise ProtocolError("account_exists", 409)
            elif not before:
                raise ProtocolError("unknown_account", 404)
            elif item.action != "grant" and item.revision:
                if FolderSnapshot(db).read_account(before).revision != item.revision:
                    raise ProtocolError("account_changed")
            if item.action == "grant":
                scope = FolderSnapshot(db)
                scope.check_scope(scope.read_account(before), item)
                expected = item.sign_review(review_key, request.headers[TAB_HEADER])
                if not secrets.compare_digest(expected.encode(), item.confirmation.encode()):
                    raise ProtocolError("preview_required")
                sessions.replace_grants(user)
            elif item.action in ("create", "password"):
                sessions.set_password(name, item.password)
            elif item.action == "revoke":
                sessions.store.set_access(DeskIdentity(principal=name, rights=frozenset()))
            else:
                sessions.set_enabled(name, item.action == "enable")
        with db:
            sessions.store.write_event(
                actor.principal,
                "account_" + item.action,
                "applied",
                context=f"{name} previous grants: {before['rights'] if before else 'new account'}"
                + (f" new grants: {user.model_dump_json()}" if item.action == "grant" else ""),
            )
        return {"applied": True}
