"""Resolve loopback browser sessions and protect requests across account changes."""

import hashlib
import secrets
import sqlite3
import time
from typing import cast

from fastapi import FastAPI, Request, Response
from pydantic import Field
from seedrail_contracts.management_messages import RequestKey
from seedrail_contracts.rpc_messages import WireRecord
from seedrail_contracts.rpc_transport import ProtocolError

from .access_store import DeskIdentity
from .account_records import AccountRecords


class LoginInput(WireRecord):
    """Accept a user name and password without an authorization claim."""

    principal: RequestKey
    password: str = Field(max_length=256, repr=False)


class PasswordChange(WireRecord):
    """Require the current secret before updating the account."""

    current_password: str = Field(max_length=256, repr=False)
    new_password: str = Field(max_length=256, repr=False)


def hash_session(token: str) -> str:
    """Identify a browser without retaining its bearer secret.

    :param token: Random browser cookie.
    :returns: Database lookup key.
    """
    return hashlib.sha256(token.encode()).hexdigest()


class WebSessions(AccountRecords):
    """Manage server-side expiry independently of background polling."""

    def mount_routes(self, app: FastAPI) -> None:
        """Register session endpoints on the Management origin.

        :param app: Management HTTP application.
        :returns: None.
        """
        app.post("/v1/session/login")(self.start_session)
        app.get("/v1/session")(self.inspect_session)
        app.post("/v1/session/activity")(self.refresh_activity)
        app.post("/v1/session/logout")(self.end_session)
        app.post("/v1/account/password")(self.change_password)

    def check_origin(self, request: Request) -> None:
        """Confine browser calls to the configured loopback address.

        :param request: Browser request.
        :returns: None.
        :raises ProtocolError: Foreign host, ambiguous credentials or missing write origin.
        """
        host = f"127.0.0.1:{self.config.port}"
        if request.headers.get("host") != host or "authorization" in request.headers:
            raise ProtocolError("invalid_browser_identity", 403)
        if (
            request.method != "GET"
            and request.headers.get("origin") != f"{request.url.scheme}://{host}"
        ):
            raise ProtocolError("invalid_origin", 403)

    def read_session(self, request: Request) -> sqlite3.Row:
        """Validate the cookie, terminal limits and the write token.

        :param request: Browser call including the session cookie.
        :returns: Current account grants and lifetime metadata.
        :raises ProtocolError: Invalid identity, expired session or wrong CSRF token.
        """
        self.check_origin(request)
        digest = hash_session(request.cookies.get(self.cookie, ""))
        row = self.db.execute(
            """SELECT s.*,p.rights,a.reset FROM sessions s
        JOIN accounts a ON a.name=s.principal JOIN principals p ON p.name=s.principal
        WHERE s.digest=? AND a.enabled=1""",
            (digest,),
        ).fetchone()
        if not row:
            raise ProtocolError("login_required", 401)
        if time.time() >= self.expiry_time(row):
            with self.db:
                self.db.execute("DELETE FROM sessions WHERE digest=?", (digest,))
                self.store.write_event(row["principal"], "session", "expired")
            raise ProtocolError("session_expired", 401)
        if (
            request.method != "GET" or "x-seedrail-csrf" in request.headers
        ) and not secrets.compare_digest(
            request.headers.get("x-seedrail-csrf", "").encode(), row["csrf"].encode()
        ):
            raise ProtocolError("invalid_csrf", 403)
        return cast(sqlite3.Row, row)

    def expiry_time(self, row: sqlite3.Row) -> float:
        """Calculate the first applicable lock deadline.

        :param row: Stored login and last user interaction.
        :returns: Unix time in seconds.
        """
        return min(
            float(row["active"]) + self.config.idle_seconds,
            float(row["created"]) + self.config.lifetime_seconds,
        )

    def check_request(self, request: Request) -> DeskIdentity:
        """Resolve exactly one login mechanism for each business call.

        :param request: User or automation request.
        :returns: Current identity and permissions.
        :raises ProtocolError: The user must sign in or change a temporary password.
        """
        if self.cookie not in request.cookies:
            return self.store.check_identity(request.headers.get("authorization", ""))
        row = self.read_session(request)
        if row["reset"]:
            raise ProtocolError("change_password_required", 403)
        return DeskIdentity.model_validate_json(row["rights"])

    def describe_session(self, row: sqlite3.Row) -> dict[str, object]:
        """Project browser metadata without returning a credential digest.

        :param row: Validated session.
        :returns: Principal, current rights, CSRF token and expiry.
        """
        return dict(
            **DeskIdentity.model_validate_json(row["rights"]).model_dump(),
            csrf=row["csrf"],
            must_change=bool(row["reset"]),
            expires_at=self.expiry_time(row),
        )

    async def start_session(self, request: Request, response: Response) -> dict[str, object]:
        """Rotate the cookie after successful password authentication.

        :param request: Same-origin login.
        :param response: Carrier of the HttpOnly cookie.
        :returns: Session metadata.
        :raises ProtocolError: A credential changed before the session was created.
        :raises ValueError: Invalid login fields.
        """
        self.check_origin(request)
        item = LoginInput.model_validate_json(await request.body(), extra="forbid")
        name = item.principal
        password = self.verify_password(name, item.password)
        raw = secrets.token_urlsafe(32)
        digest = hash_session(raw)
        now = time.time()
        with self.db:
            self.db.execute(
                "DELETE FROM sessions WHERE digest=? OR created<=? OR active<=?",
                (
                    hash_session(request.cookies.get(self.cookie, "")),
                    now - self.config.lifetime_seconds,
                    now - self.config.idle_seconds,
                ),
            )
            if not self.db.execute(
                """INSERT INTO sessions SELECT ?,name,?,?,? FROM accounts
            WHERE name=? AND password=? AND enabled=1""",
                (digest, now, now, secrets.token_hex(24), name, password),
            ).rowcount:
                raise ProtocolError("login_changed", 401)
            self.store.write_event(name, "session", "signed_in")
            session = self.db.execute(
                """SELECT s.*,p.rights,a.reset FROM sessions s
          JOIN accounts a ON a.name=s.principal JOIN principals p ON p.name=s.principal WHERE s.digest=?""",
                (digest,),
            ).fetchone()
        response.set_cookie(
            self.cookie,
            raw,
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="strict",
            path="/v1",
        )
        return self.describe_session(session)

    async def inspect_session(self, request: Request) -> dict[str, object]:
        """Restore browser state without renewing the lease.

        :param request: Browser refresh.
        :returns: Current grants and deadlines.
        :raises ProtocolError: Session unavailable.
        """
        return self.describe_session(self.read_session(request))

    async def refresh_activity(self, request: Request) -> dict[str, object]:
        """Record an explicit foreground interaction only.

        :param request: CSRF-protected activity report.
        :returns: Recomputed expiry, capped at the original lifetime.
        :raises ProtocolError: Expired or revoked session.
        """
        row = self.read_session(request)
        with self.db:
            self.db.execute(
                "UPDATE sessions SET active=? WHERE digest=?", (time.time(), row["digest"])
            )
        return await self.inspect_session(request)

    async def end_session(self, request: Request, response: Response) -> dict[str, bool]:
        """Invalidate only the current browser session.

        :param request: CSRF-protected logout.
        :param response: Carrier of the expired cookie.
        :returns: Logout result.
        :raises ProtocolError: Invalid session or origin.
        """
        row = self.read_session(request)
        with self.db:
            self.db.execute("DELETE FROM sessions WHERE digest=?", (row["digest"],))
            self.store.write_event(row["principal"], "session", "signed_out")
        response.delete_cookie(self.cookie, path="/v1")
        return {"signed_out": True}

    async def change_password(self, request: Request, response: Response) -> dict[str, bool]:
        """Reauthenticate and end all existing browser sessions.

        :param request: Current and replacement passwords.
        :param response: Removes the current cookie.
        :returns: Password update result.
        :raises ValueError: Invalid input.
        :raises ProtocolError: Current password invalid or unchanged.
        """
        body = PasswordChange.model_validate_json(await request.body(), extra="forbid")
        row = self.read_session(request)
        name = row["principal"]
        previous = self.verify_password(name, body.current_password)
        if body.current_password == body.new_password:
            raise ProtocolError("unchanged_password", 422)
        self.set_password(name, body.new_password, reset=False, previous=previous)
        response.delete_cookie(self.cookie, path="/v1")
        return {"changed": True}
