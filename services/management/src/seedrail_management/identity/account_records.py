"""Manage browser access without changing a principal's automation credential."""

import time

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from seedrail_contracts.rpc_transport import ProtocolError

from .access_store import AccessStore, DeskIdentity, ManagementSettings

PASSWORDS = PasswordHasher()
DUMMY_HASH = PASSWORDS.hash("Unregistered account")


class AccountRecords:
    """Separate account lifecycle events from token issuance."""

    def __init__(self, store: AccessStore, config: ManagementSettings) -> None:
        """Attach to the single Management journal.

        :param store: Owner of the current connection.
        :param config: Local endpoint and timeout limits.
        :returns: None.
        """
        self.store = store
        self.db = store.db
        self.config = config
        self.cookie_prefix = f"seedrail_{config.port}_"

    def set_password(
        self, name: str, password: str, *, reset: bool = True, previous: str | None = None
    ) -> None:
        """Set a password and invalidate every browser session for the account.

        :param name: Permanent owner, reused for pre-existing API principals.
        :param password: Secret received from interactive input.
        :param reset: Require a change after an administrative reset.
        :param previous: Hash verified before a self-service edit. An administrator can reset without it.
        :returns: None.
        :raises ValueError: The account name is invalid.
        :raises ProtocolError: The password is outside the length limits or was replaced during verification.
        """
        if name == "admin":
            if previous is not None:
                raise ProtocolError("protected_account", 403)
            reset = False
        if not 12 <= len(password) <= 256:
            raise ProtocolError("password_length", 422)
        user = DeskIdentity(principal=name, rights=frozenset())
        digest = PASSWORDS.hash(password)
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO principals VALUES(?,NULL,?)", (name, user.model_dump_json())
            )
            if (
                previous is not None
                and not self.db.execute(
                    "SELECT 1 FROM accounts WHERE name=? AND password=? AND enabled=1",
                    (name, previous),
                ).fetchone()
            ):
                raise ProtocolError("login_changed", 401)
            self.db.execute(
                """INSERT INTO accounts(name,password,reset) VALUES(?,?,?)
            ON CONFLICT(name) DO UPDATE SET password=excluded.password,reset=excluded.reset""",
                (name, digest, reset),
            )
            self.db.execute("DELETE FROM sessions WHERE principal=?", (name,))
            self.db.execute("DELETE FROM login_failures WHERE name=?", (name,))
            self.store.write_event(name, "password", "reset" if reset else "changed")

    def set_enabled(self, name: str, enabled: bool) -> None:
        """Disable both ways to sign in without removing ownership records.

        :param name: Principal to update.
        :param enabled: Whether new logins may be accepted.
        :returns: None.
        :raises ProtocolError: No such principal exists.
        """
        with self.db:
            if not self.db.execute("SELECT 1 FROM principals WHERE name=?", (name,)).fetchone():
                raise ProtocolError("unknown_principal", 404)
            self.db.execute(
                """INSERT INTO accounts(name,enabled) VALUES(?,?)
              ON CONFLICT(name) DO UPDATE SET enabled=excluded.enabled""",
                (name, enabled),
            )
            if not enabled:
                self.db.execute("UPDATE principals SET digest=NULL WHERE name=?", (name,))
                self.db.execute("DELETE FROM sessions WHERE principal=?", (name,))
            self.store.write_event(name, "account", "enabled" if enabled else "disabled")

    def replace_grants(self, user: DeskIdentity) -> None:
        """Change the current grants while preserving both credentials.

        :param user: Stable name and complete replacement grants.
        :returns: None.
        :raises ProtocolError: No account or API principal was registered.
        """
        with self.db:
            if not self.db.execute(
                "UPDATE principals SET rights=? WHERE name=?",
                (user.model_dump_json(), user.principal),
            ).rowcount:
                raise ProtocolError("unknown_principal", 404)
            self.store.write_event(
                user.principal, "grants", "updated", context=user.model_dump_json()
            )

    def verify_password(self, name: str, password: str) -> str:
        """Check a secret and count recent failures without revealing unknown users.

        :param name: Claimed account name.
        :param password: Candidate secret.
        :returns: Verified hash for a conditional login.
        :raises ProtocolError: Password mismatch, disabled principal or too many attempts.
        """
        now = time.time()
        with self.db:
            self.db.execute("DELETE FROM login_failures WHERE at<=?", (now - 60,))
            count = self.db.execute(
                "SELECT count(*) FROM login_failures WHERE name=?", (name,)
            ).fetchone()[0]
        if count >= 5:
            with self.db:
                self.store.write_event(None, "login", "throttled")
            raise ProtocolError("login_throttled", 429)
        row = self.db.execute(
            "SELECT password FROM accounts WHERE name=? AND enabled=1", (name,)
        ).fetchone()
        digest = row[0] if row else None
        try:
            valid: bool = PASSWORDS.verify(digest or DUMMY_HASH, password)
        except VerifyMismatchError:
            valid = False
        if not valid or not digest:
            with self.db:
                self.db.execute("INSERT INTO login_failures VALUES(?,?)", (name, now))
                self.store.write_event(None, "login", "denied")
            raise ProtocolError("invalid_login", 401)
        with self.db:
            self.db.execute("DELETE FROM login_failures WHERE name=?", (name,))
        return str(digest)
