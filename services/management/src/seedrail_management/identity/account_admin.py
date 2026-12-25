"""Manage other accounts without exposing secret hashes or granting desk privileges."""

from typing import Any, Literal

from fastapi import FastAPI, Request
from seedrail_contracts.rpc_messages import WireRecord
from seedrail_contracts.rpc_transport import ProtocolError

from .folder_access import DeskIdentity, folder_path
from .web_sessions import WebSessions


class AccountUpdate(WireRecord):
    """Select one operation and its complete replacement grants."""

    action: Literal["create", "grant", "disable", "enable", "password", "revoke"]
    user: DeskIdentity
    password: str = ""


def mount_accounts(app: FastAPI, sessions: WebSessions) -> None:
    """Mount administrative routes before the static browser fallback.

    :param app: Management API.
    :param sessions: Account and session journal.
    :returns: None.
    :raises ProtocolError: A registered route receives an unauthorized request.
    """
    db = sessions.db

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
    async def list_accounts(request: Request) -> dict[str, Any]:
        """Expose public identity fields to the administrator and auditor.

        :param request: Authenticated read request.
        :returns: Grants and directory choices without credential material.
        :raises ProtocolError: Account administration is unavailable.
        """
        actor = sessions.check_request(request)
        if actor.principal != "admin":
            actor.require_access("audit")
        return dict(
            accounts=[
                dict(**DeskIdentity.model_validate_json(row[0]).model_dump(), enabled=bool(row[1]))
                for row in db.execute(
                    "SELECT rights,coalesce(enabled,1) FROM principals LEFT JOIN accounts USING(name) WHERE name!='admin' ORDER BY name"
                )
            ],
            folders=[
                dict(row)
                for row in db.execute("SELECT folder_id,parent_id,name FROM template_folders")
            ],
        )

    @app.post("/v1/accounts")
    async def update_account(request: Request) -> dict[str, bool]:
        """Apply an explicit account change to another principal only.

        :param request: Protected browser session and selected account.
        :returns: Whether the requested change was applied.
        :raises ProtocolError: The account is protected, the requested operation no longer
            matches its existence, or a grant would add rights to an unknown folder.
        :raises ValueError: The submitted identity is invalid.
        """
        body = await request.body()
        actor = sessions.check_request(request)
        if actor.principal != "admin":
            raise ProtocolError("permission_denied", 403)
        item = AccountUpdate.model_validate_json(body)
        user = item.user
        name = user.principal
        if name == "admin":
            raise ProtocolError("protected_account", 403)
        with db:
            # Serialize the existence check with CLI provisioning and grant changes.
            db.execute("BEGIN IMMEDIATE")
            before = db.execute("SELECT rights FROM principals WHERE name=?", (name,)).fetchone()
            if item.action == "create":
                if before:
                    raise ProtocolError("account_exists", 409)
            elif not before:
                raise ProtocolError("unknown_account", 404)
            if item.action == "grant":
                previous = DeskIdentity.model_validate_json(before[0]).folders
                for key, rights in user.folders.items():
                    # Retired folders retain history. Only existing grants may survive.
                    if key not in previous or not rights.issubset(previous[key]):
                        folder_path(db, key)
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
                context=f"{name} previous grants: {before[0] if before else 'new account'}"
                + (f" new grants: {user.model_dump_json()}" if item.action == "grant" else ""),
            )
        return {"applied": True}
