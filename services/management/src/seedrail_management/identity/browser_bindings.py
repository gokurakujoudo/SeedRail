"""Pair a document's opaque reference with one authenticated profile cookie."""

import hashlib
import secrets
import sqlite3
import time

from fastapi import Request, Response
from seedrail_contracts.rpc_transport import ProtocolError

from .access_store import DeskIdentity
from .account_records import AccountRecords

TAB_HEADER = "x-seedrail-tab"
CSRF_HEADER = "x-seedrail-csrf"


def digest_reference(value: str) -> str:
    """Keep a digest of an opaque cookie or tab reference.

    :param value: Random token supplied by a browser or generated at sign-in.
    :returns: Stable lookup key without retaining the token.
    """
    return hashlib.sha256(value.encode()).hexdigest()


class BrowserBindings(AccountRecords):
    """Resolve each document independently of the other accounts in the cookie jar."""

    def check_origin(self, request: Request) -> None:
        """Confine browser calls to the configured loopback address.

        :param request: Browser request.
        :returns: None.
        :raises ProtocolError: Foreign host or origin, mixed credentials or missing write origin.
        """
        host = f"127.0.0.1:{self.config.port}"
        if request.headers.get("host") != host or "authorization" in request.headers:
            raise ProtocolError("invalid_browser_identity", 403)
        # Same-origin GET requests can omit Origin. Reject foreign or ambiguous origins.
        origins = request.headers.getlist("origin")
        if (origins or request.method != "GET") and origins != [f"{request.url.scheme}://{host}"]:
            raise ProtocolError("invalid_origin", 403)

    def get_expiry_time(self, row: sqlite3.Row) -> float:
        """Calculate the earlier of the two lock deadlines.

        :param row: Account session with the original creation time.
        :returns: Unix time in seconds.
        """
        return min(
            float(row["active"]) + self.config.idle_seconds,
            float(row["created"]) + self.config.lifetime_seconds,
        )

    def read_cookies(self, request: Request) -> dict[str, str]:
        """Index cookies from this Management endpoint without trusting their names.

        :param request: A profile can send credentials for several local ports.
        :returns: Credential digest to public, random notification scope.
        """
        return {
            digest_reference(key + ":" + raw): key[len(self.cookie_prefix) :]
            for key, raw in request.cookies.items()
            if key.startswith(self.cookie_prefix)
        }

    def read_profiles(self, request: Request, response: Response) -> list[sqlite3.Row]:
        """List accounts with a valid credential in this browser only.

        :param request: Same-origin request.
        :param response: Carrier for stale cookie removals.
        :returns: Unexpired account sessions and their notification scopes.
        :raises ProtocolError: Untrusted request origin.
        """
        self.check_origin(request)
        rows: list[sqlite3.Row] = []
        for digest, channel in self.read_cookies(request).items():
            row = self.db.execute(
                """SELECT s.*,p.rights,a.reset,? AS channel FROM sessions s
                   JOIN accounts a ON a.name=s.principal JOIN principals p ON p.name=a.name
                   WHERE s.digest=? AND a.enabled=1""",
                (channel, digest),
            ).fetchone()
            if row and time.time() < self.get_expiry_time(row):
                rows.append(row)
            else:
                response.delete_cookie(self.cookie_prefix + channel, path="/v1")
        return rows

    def read_session(self, request: Request, *, restoring: bool = False) -> sqlite3.Row:
        """Validate a tab and its cookie against live account grants.

        :param request: The original request, including the document binding.
        :param restoring: A new document can inherit an existing tab on reload or duplication.
        :returns: Exactly one verified session. Never fall back to another account.
        :raises ProtocolError: Missing binding, wrong browser, expired session or invalid CSRF.
        """
        self.check_origin(request)
        tab = digest_reference(request.headers.get(TAB_HEADER, ""))
        cookies = self.read_cookies(request)
        row: sqlite3.Row | None = self.db.execute(
            """SELECT s.*,p.rights,a.reset,b.csrf,b.tab FROM session_tabs b
            JOIN sessions s ON b.digest=s.digest
            JOIN accounts a ON a.name=s.principal JOIN principals p ON p.name=a.name
            WHERE b.tab=? AND a.enabled=1""",
            (tab,),
        ).fetchone()
        if not row or row["digest"] not in cookies:
            raise ProtocolError("login_required", 401)
        if time.time() >= self.get_expiry_time(row):
            with self.db:
                self.db.execute("DELETE FROM sessions WHERE digest=?", (row["digest"],))
                self.store.write_event(row["principal"], "session", "expired")
            raise ProtocolError("session_expired", 401)
        token = request.headers.get(CSRF_HEADER)
        if (token is not None or not restoring) and not secrets.compare_digest(
            (token or "").encode(), row["csrf"].encode()
        ):
            raise ProtocolError("invalid_csrf", 403)
        return row

    def check_request(self, request: Request) -> DeskIdentity:
        """Resolve exactly one login mechanism for each business call.

        :param request: User or automation request.
        :returns: Server-selected identity and current permissions.
        :raises ProtocolError: Invalid credentials or mandatory password change.
        """
        request.state.browser = bool(
            self.read_cookies(request)
            or TAB_HEADER in request.headers
            or CSRF_HEADER in request.headers
        )
        if not request.state.browser:
            return self.store.check_identity(request.headers.get("authorization", ""))
        row = self.read_session(request)
        if row["reset"]:
            raise ProtocolError("change_password_required", 403)
        return DeskIdentity.model_validate_json(row["rights"])

    def describe_session(
        self, row: sqlite3.Row, channel: str, tab: str, csrf: str
    ) -> dict[str, object]:
        """Describe one binding to the document that owns it.

        :param row: Active account and current rights.
        :param channel: Non-secret account notification scope.
        :param tab: Browser-bound document reference.
        :param csrf: Per-document guard for reads and writes.
        :returns: Current grants, expiry and binding metadata.
        """
        return dict(
            **DeskIdentity.model_validate_json(row["rights"]).model_dump(),
            tab=tab,
            channel=channel,
            csrf=csrf,
            must_change=bool(row["reset"]),
            expires_at=self.get_expiry_time(row),
        )

    def create_binding(self, row: sqlite3.Row, channel: str) -> dict[str, object]:
        """Mint a fresh binding without disturbing the copied document.

        :param row: Account session validated in this transaction.
        :param channel: Non-secret identifier shared only by this browser account.
        :returns: Fresh tab metadata.
        :raises ProtocolError: The account session no longer exists.
        """
        tab, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        if not self.db.execute(
            """INSERT INTO session_tabs(tab,digest,csrf)
               SELECT ?,digest,? FROM sessions WHERE digest=?""",
            (digest_reference(tab), csrf, row["digest"]),
        ).rowcount:
            raise ProtocolError("login_changed", 401)
        return self.describe_session(row, channel, tab, csrf)
