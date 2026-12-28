"""Resolve loopback browser sessions and protect requests across account changes."""

import secrets
import time

from fastapi import FastAPI, Request, Response
from pydantic import Field
from seedrail_contracts.management_messages import RequestKey
from seedrail_contracts.rpc_messages import WireRecord
from seedrail_contracts.rpc_transport import ProtocolError

from .browser_bindings import TAB_HEADER, BrowserBindings, digest_reference


class LoginInput(WireRecord):
    """Accept a user name and password without an authorization claim."""

    principal: RequestKey
    password: str = Field(max_length=256, repr=False)


class PasswordChange(WireRecord):
    """Require the current secret before updating the account."""

    current_password: str = Field(max_length=256, repr=False)
    new_password: str = Field(max_length=256, repr=False)


class WebSessions(BrowserBindings):
    """Manage browser accounts independently of each open document."""

    def mount_routes(self, app: FastAPI) -> None:
        """Register session endpoints on the Management origin.

        :param app: Management HTTP application.
        :returns: None.
        """
        app.post("/v1/session/login")(self.start_session)
        app.post("/v1/session/bind")(self.bind_document)
        app.get("/v1/session/accounts")(self.list_accounts)
        app.get("/v1/session")(self.inspect_session)
        app.post("/v1/session/activity")(self.refresh_activity)
        app.post("/v1/session/logout")(self.end_session)
        app.post("/v1/account/password")(self.change_password)

    async def list_accounts(self, request: Request, response: Response) -> dict[str, object]:
        """List only account names already signed in to this browser.

        :param request: Local browser request.
        :param response: Carrier for stale cookie removals.
        :returns: Available names without privileges or credentials.
        :raises ProtocolError: Untrusted origin.
        """
        rows = self.read_profiles(request, response)
        return {"accounts": sorted({r["principal"] for r in rows})}

    async def bind_document(self, request: Request, response: Response) -> dict[str, object]:
        """Restore a tab or select the sole active account for a brand-new tab.

        :param request: A copied tab includes its predecessor's opaque reference.
        :param response: Carrier for stale cookie removals.
        :returns: Fresh binding, or account names for the sign-in screen.
        :raises ProtocolError: Missing, revoked or expired predecessor.
        """
        with self.db:
            if TAB_HEADER in request.headers:
                row = self.read_session(request, restoring=True)
                return self.create_binding(row, self.read_cookies(request)[row["digest"]])
            rows = self.read_profiles(request, response)
            names = sorted({r["principal"] for r in rows})
            if len(names) != 1:
                return {"accounts": names}
            return self.create_binding(rows[0], rows[0]["channel"])

    async def start_session(self, request: Request, response: Response) -> dict[str, object]:
        """Authenticate an account without replacing other accounts in the profile.

        :param request: Password login or a switch from a currently verified document.
        :param response: Carrier of the new HttpOnly cookie on first sign-in.
        :returns: New document binding with the original absolute deadline if still signed in.
        :raises ProtocolError: Invalid login, revoked source or concurrent password reset.
        :raises ValueError: Invalid login fields.
        """
        self.check_origin(request)
        item = LoginInput.model_validate_json(await request.body(), extra="forbid")
        name = item.principal
        prior = self.read_session(request) if TAB_HEADER in request.headers else None
        try:
            password = self.verify_password(name, item.password)
        except ProtocolError:
            if prior:
                with self.db:
                    self.store.write_event(prior["principal"], "switch", "denied", context=name)
            raise
        now = time.time()
        with self.db:
            self.db.execute(
                "DELETE FROM sessions WHERE created<=? OR active<=?",
                (now - self.config.lifetime_seconds, now - self.config.idle_seconds),
            )
            if prior:
                self.read_session(request)
            if not self.db.execute(
                "SELECT 1 FROM accounts WHERE name=? AND password=? AND enabled=1",
                (name, password),
            ).fetchone():
                raise ProtocolError("login_changed", 401)
            active = next(
                (r for r in self.read_profiles(request, response) if r["principal"] == name), None
            )
            if active:
                channel, digest = active["channel"], active["digest"]
                self.db.execute("UPDATE sessions SET active=? WHERE digest=?", (now, digest))
            else:
                channel, raw = secrets.token_hex(16), secrets.token_urlsafe(32)
                key = self.cookie_prefix + channel
                digest = digest_reference(key + ":" + raw)
                self.db.execute(
                    "INSERT INTO sessions(digest,principal,created,active) VALUES(?,?,?,?)",
                    (digest, name, now, now),
                )
                response.set_cookie(
                    key,
                    raw,
                    httponly=True,
                    secure=request.url.scheme == "https",
                    samesite="strict",
                    path="/v1",
                )
            if prior:
                self.db.execute("DELETE FROM session_tabs WHERE tab=?", (prior["tab"],))
                self.store.write_event(prior["principal"], "switch", "accepted", context=name)
            self.store.write_event(name, "session", "signed_in")
            row = self.db.execute(
                """SELECT s.*,p.rights,a.reset FROM sessions s
                JOIN accounts a ON a.name=s.principal JOIN principals p ON p.name=s.principal
                WHERE s.digest=?""",
                (digest,),
            ).fetchone()
            return self.create_binding(row, channel)

    async def inspect_session(self, request: Request) -> dict[str, object]:
        """Refresh grants without renewing an idle lease.

        :param request: Bound document request.
        :returns: Session metadata.
        :raises ProtocolError: Invalid browser session.
        """
        row = self.read_session(request)
        channel = self.read_cookies(request)[row["digest"]]
        return self.describe_session(row, channel, request.headers[TAB_HEADER], row["csrf"])

    async def refresh_activity(self, request: Request, response: Response) -> dict[str, object]:
        """Record an explicit foreground interaction for this account only.

        :param request: CSRF-protected activity report.
        :param response: Carrier for stale cookie removals.
        :returns: Current expiry capped at the original lifetime.
        :raises ProtocolError: Expired or revoked binding.
        """
        row = self.read_session(request)
        with self.db:
            for account in self.read_profiles(request, response):
                if account["principal"] == row["principal"]:
                    self.db.execute(
                        "UPDATE sessions SET active=? WHERE digest=?",
                        (time.time(), account["digest"]),
                    )
        return await self.inspect_session(request)

    async def end_session(self, request: Request, response: Response) -> dict[str, bool]:
        """Sign out all copies of this account in the requesting browser.

        :param request: Bound logout request.
        :param response: Carrier for cookie removals.
        :returns: Logout result.
        :raises ProtocolError: Invalid binding or request origin.
        """
        row = self.read_session(request)
        with self.db:
            for account in self.read_profiles(request, response):
                if account["principal"] == row["principal"]:
                    self.db.execute("DELETE FROM sessions WHERE digest=?", (account["digest"],))
                    response.delete_cookie(self.cookie_prefix + account["channel"], path="/v1")
            self.store.write_event(row["principal"], "session", "signed_out")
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
        self.read_profiles(request, response)
        return {"changed": True}
