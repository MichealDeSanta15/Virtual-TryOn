"""Local accounts: who is asking, and what belongs to them.

A shared bearer token is fine for one person on their own laptop. It is not fine
the moment the studio is reachable by anyone else: every upload, render and saved
look would belong to everybody, and one leaked string would hand over the whole
machine.

So the operator token stays (it is the machine owner's own credential, and it is
what the terminal prints), and on top of it this module adds real accounts:

* Passwords are hashed with `hashlib.scrypt` from the standard library. No new
  dependency, no service to call, nothing that can phone home.
* Session tokens are 32 bytes from `secrets` and are stored only as a SHA-256
  digest, so a copy of the database is not a set of live credentials.
* Every account gets its own asset directory and its own looks and favourites.
* Login answers are deliberately generic and constant-time, so the endpoint
  cannot be used to test whether an address is registered.

This is a small, local, single-file store. It is not a replacement for a
managed identity provider, and it does not pretend to be.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
import uuid
from pathlib import Path

logger = logging.getLogger(__name__)

# scrypt cost. n=2**14 with r=8 needs ~16 MB and a few milliseconds, which is
# cheap enough for a login on this machine and expensive enough to make offline
# guessing impractical for a password that is not already terrible.
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_DKLEN = 32
_SALT_BYTES = 16

MIN_PASSWORD = 10
MAX_PASSWORD = 200
SESSION_DAYS = 30

_EMAIL = re.compile(r"^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    name          TEXT,
    password_hash TEXT NOT NULL,
    created_at    REAL NOT NULL,
    disabled      INTEGER NOT NULL DEFAULT 0,
    google_sub    TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    label      TEXT,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    last_seen  REAL NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

-- A single-use, short-lived code that carries a finished sign-in from the OAuth
-- callback back to the app. It is not a session token: it is hashed at rest, it
-- dies after one use, and it lives for a minute.
CREATE TABLE IF NOT EXISTS login_codes (
    code_hash  TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
"""

# Same tables, Postgres types. Emails are stored lower-cased by normalise_email,
# so the UNIQUE constraint is case-insensitive in practice without needing
# COLLATE NOCASE (which Postgres spells differently).
POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    name          TEXT,
    password_hash TEXT NOT NULL,
    created_at    DOUBLE PRECISION NOT NULL,
    disabled      INTEGER NOT NULL DEFAULT 0,
    google_sub    TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label      TEXT,
    created_at DOUBLE PRECISION NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    last_seen  DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS login_codes (
    code_hash  TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at DOUBLE PRECISION NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL
);
"""

LOGIN_CODE_SECONDS = 60


class AccountError(ValueError):
    """A refusal a person can read. Never carries a hash or a token."""


def _now() -> float:
    return time.time()


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(_SALT_BYTES)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N,
                             r=_SCRYPT_R, p=_SCRYPT_P, dklen=_DKLEN)
    return "$".join(["scrypt", str(_SCRYPT_N), str(_SCRYPT_R), str(_SCRYPT_P),
                     salt.hex(), derived.hex()])


def _verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, digest_hex = encoded.split("$")
        if scheme != "scrypt":
            return False
        derived = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex),
                                 n=int(n), r=int(r), p=int(p), dklen=len(digest_hex) // 2)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(derived.hex(), digest_hex)


def _no_password() -> str:
    """The stored value for an account that only signs in with Google.

    Empty, rather than a random hash: the login path can then tell "no password
    set" apart from "wrong password" without a sentinel that a hash comparison
    might accidentally accept.
    """
    return ""


def _token_digest(token: str) -> str:
    # A plain digest is right here: the token is 256 bits of entropy, so there is
    # no dictionary to attack, and looking a session up must stay cheap.
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalise_email(raw: str) -> str:
    email = (raw or "").strip().lower()
    if len(email) > 254 or not _EMAIL.match(email):
        raise AccountError("Enter a valid email address")
    return email


def check_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise AccountError(f"Use a password of at least {MIN_PASSWORD} characters")
    if len(password) > MAX_PASSWORD:
        raise AccountError("That password is too long")
    return password


class Accounts:
    """Accounts and sessions, on SQLite locally or Postgres when deployed.

    One connection is held open and every method takes the same lock: session
    checks are tiny, and a free-tier Postgres eats the round trip if you open a
    connection per request. The lock is what makes one shared connection safe
    across the thread pool FastAPI runs synchronous handlers in.
    """

    def __init__(self, path=None, database=None):
        from .db import Database
        self.db = database or Database(path)
        self.path = None if self.db.is_postgres else Path(self.db.dsn)
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = self.db.connection()
        with self.lock:
            self.conn.executescript(POSTGRES_SCHEMA if self.db.is_postgres else SCHEMA)
            self._ensure_column("users", "google_sub", "TEXT")
            # Partial unique index: many accounts may have no Google identity, but
            # a Google subject may only ever point at one account.
            self.conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_google"
                " ON users(google_sub) WHERE google_sub IS NOT NULL")
            self.conn.commit()

    def _ensure_column(self, table, column, kind):
        """Additive migration for databases created before this column existed.

        Both engines can answer "does this column exist" without a migration
        framework, and an additive nullable column is the only kind of change this
        store has ever needed.
        """
        if self.db.is_postgres:
            self.conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {kind}")
        else:
            existing = {row[1] for row in self.conn.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

    @property
    def is_postgres(self) -> bool:
        return self.db.is_postgres

    # ── rows ─────────────────────────────────────────────────────────────
    @staticmethod
    def _public(row) -> dict:
        return {"id": row["id"], "email": row["email"], "name": row["name"],
                "created_at": row["created_at"],
                # Which methods this account can sign in with. The browser shows
                # "connected to Google" from this, and never sees the subject id.
                "google": bool(row["google_sub"])}

    def _user(self, email: str):
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM users WHERE email = ?", (email,)).fetchone()

    def user(self, user_id: str) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return self._public(row) if row else None

    def count(self) -> int:
        with self.lock:
            return self.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    # ── lifecycle ────────────────────────────────────────────────────────
    def register(self, email: str, password: str, name: str | None = None,
                 label: str | None = None) -> dict:
        address = normalise_email(email)
        check_password(password)
        clean_name = (name or "").strip()[:80] or address.split("@")[0]
        user_id = uuid.uuid4().hex
        with self.lock:
            if self._user(address) is not None:
                raise AccountError("That email is already registered")
            self.conn.execute(
                "INSERT INTO users (id, email, name, password_hash, created_at) VALUES (?,?,?,?,?)",
                (user_id, address, clean_name, _hash_password(password), _now()))
            self.conn.commit()
        token = self._issue(user_id, label)
        logger.info("Registered account %s", address)
        return {"user": self.user(user_id), "token": token}

    def login(self, email: str, password: str, label: str | None = None) -> dict:
        try:
            address = normalise_email(email)
        except AccountError:
            # Spend the same work as a real check so a missing row and a wrong
            # password are not distinguishable by timing.
            _verify_password(password or "", _hash_password("decoy-password"))
            raise AccountError("Email or password is incorrect") from None
        row = self._user(address)
        if row is None:
            _verify_password(password or "", _hash_password("decoy-password"))
            raise AccountError("Email or password is incorrect")
        if not row["password_hash"]:
            # A Google-only account. Same message as a wrong password: this is an
            # unauthenticated endpoint and it must not confirm which addresses exist.
            _verify_password(password or "", _hash_password("decoy-password"))
            raise AccountError("Email or password is incorrect")
        if not _verify_password(password or "", row["password_hash"]):
            raise AccountError("Email or password is incorrect")
        if row["disabled"]:
            raise AccountError("This account is disabled")
        return {"user": self._public(row), "token": self._issue(row["id"], label)}

    # ── Google ───────────────────────────────────────────────────────────
    def login_google(self, subject: str, email: str, name: str | None = None,
                     email_verified: bool = False, allow_create: bool = True,
                     label: str | None = None) -> dict:
        """Sign in with a Google identity, linking or creating the account.

        The three cases, in order:

        * the Google subject is already known — sign that account in;
        * the address belongs to an existing account — link it, but only if Google
          says the address is verified, otherwise someone could claim an address
          they do not control by creating a Google account that says so;
        * neither — create the account, when this server allows sign-up.
        """
        address = normalise_email(email)
        if not subject:
            raise AccountError("Google did not identify the account")
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM users WHERE google_sub = ?", (subject,)).fetchone()
            if row is not None:
                if row["disabled"]:
                    raise AccountError("This account is disabled")
                return {"user": self._public(row), "token": self._issue(row["id"], label),
                        "linked": False, "created": False}

            existing = self._user(address)
            if existing is not None:
                if existing["disabled"]:
                    raise AccountError("This account is disabled")
                if not email_verified:
                    raise AccountError("Google has not verified this email address, "
                                       "so it cannot be linked to an existing account")
                if existing["google_sub"] and existing["google_sub"] != subject:
                    raise AccountError("That email is already linked to a different "
                                       "Google account")
                self.conn.execute("UPDATE users SET google_sub = ? WHERE id = ?",
                                  (subject, existing["id"]))
                self.conn.commit()
                logger.info("Linked Google identity to %s", address)
                return {"user": self.user(existing["id"]),
                        "token": self._issue(existing["id"], label),
                        "linked": True, "created": False}

            if not allow_create:
                raise AccountError("Sign-up is closed on this server. Ask the operator "
                                   "for the pairing token.")
            if not email_verified:
                raise AccountError("Google has not verified this email address")
            user_id = uuid.uuid4().hex
            clean_name = (name or "").strip()[:80] or address.split("@")[0]
            self.conn.execute(
                "INSERT INTO users (id, email, name, password_hash, created_at, google_sub)"
                " VALUES (?,?,?,?,?,?)",
                (user_id, address, clean_name, _no_password(), _now(), subject))
            self.conn.commit()
            logger.info("Created account %s from Google", address)
            return {"user": self.user(user_id), "token": self._issue(user_id, label),
                    "linked": False, "created": True}

    # ── One-time handoff codes ───────────────────────────────────────────
    # The OAuth callback is a browser redirect, so the session token cannot be
    # returned in its body. It is also never put in a URL. Instead the callback
    # mints a 60-second, single-use code and the app exchanges it over POST.
    def issue_login_code(self, user_id: str) -> str:
        code = secrets.token_urlsafe(32)
        now = _now()
        with self.lock:
            self.conn.execute("DELETE FROM login_codes WHERE expires_at < ?", (now,))
            self.conn.execute(
                "INSERT INTO login_codes (code_hash, user_id, created_at, expires_at)"
                " VALUES (?,?,?,?)",
                (_token_digest(code), user_id, now, now + LOGIN_CODE_SECONDS))
            self.conn.commit()
        return code

    def redeem_login_code(self, code: str, label: str | None = None) -> dict | None:
        """Consume a handoff code. Second use, or a late one, returns None."""
        if not code or len(code) < 20:
            return None
        digest = _token_digest(code)
        with self.lock:
            row = self.conn.execute(
                "SELECT user_id, expires_at FROM login_codes WHERE code_hash = ?",
                (digest,)).fetchone()
            if row is None:
                return None
            # Delete first: the code is spent whether or not the caller succeeds,
            # so a replayed request can never race a second session out of it.
            self.conn.execute("DELETE FROM login_codes WHERE code_hash = ?", (digest,))
            self.conn.commit()
            if row["expires_at"] < _now():
                return None
            user = self.conn.execute(
                "SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone()
            if user is None or user["disabled"]:
                return None
            return {"user": self._public(user), "token": self._issue(row["user_id"], label)}

    def change_password(self, user_id: str, current: str, new: str) -> None:
        check_password(new)
        with self.lock:
            row = self.conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                raise AccountError("Current password is incorrect")
            if not row["password_hash"]:
                # Signed in with Google: there is nothing to confirm against, and
                # setting a first password is a separate flow this build has no UI
                # for. Say so rather than failing opaquely.
                raise AccountError("This account signs in with Google, so it has no "
                                   "password to change")
            if not _verify_password(current or "", row["password_hash"]):
                raise AccountError("Current password is incorrect")
            self.conn.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                              (_hash_password(new), user_id))
            # Every other browser is now holding a credential that no longer
            # reflects what the person knows, so drop them.
            self.conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            self.conn.commit()

    # ── sessions ─────────────────────────────────────────────────────────
    def _issue(self, user_id: str, label: str | None) -> str:
        token = secrets.token_urlsafe(32)
        now = _now()
        with self.lock:
            self.conn.execute(
                "INSERT INTO sessions (token_hash, user_id, label, created_at, expires_at, last_seen)"
                " VALUES (?,?,?,?,?,?)",
                (_token_digest(token), user_id, (label or "")[:60], now,
                 now + SESSION_DAYS * 86400, now))
            self.conn.commit()
        return token

    def authenticate(self, token: str) -> dict | None:
        """Resolve a bearer token to a user, or None. Refreshes last_seen."""
        if not token or len(token) < 20:
            return None
        digest = _token_digest(token)
        now = _now()
        with self.lock:
            row = self.conn.execute(
                "SELECT s.expires_at, u.* FROM sessions s JOIN users u ON u.id = s.user_id"
                " WHERE s.token_hash = ?", (digest,)).fetchone()
            if row is None:
                return None
            if row["expires_at"] < now or row["disabled"]:
                self.conn.execute("DELETE FROM sessions WHERE token_hash = ?", (digest,))
                self.conn.commit()
                return None
            self.conn.execute("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (now, digest))
            self.conn.commit()
        return self._public(row)

    def logout(self, token: str) -> bool:
        with self.lock:
            cursor = self.conn.execute("DELETE FROM sessions WHERE token_hash = ?",
                                       (_token_digest(token or ""),))
            self.conn.commit()
        return cursor.rowcount > 0

    def list_sessions(self, user_id: str) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT token_hash, label, created_at, expires_at, last_seen FROM sessions"
                " WHERE user_id = ? ORDER BY last_seen DESC", (user_id,)).fetchall()
        # The hash identifies a session for revocation; the token itself is
        # unrecoverable by design, so this is safe to show to its owner.
        return [{"id": r["token_hash"][:16], "label": r["label"],
                 "created_at": r["created_at"], "expires_at": r["expires_at"],
                 "last_seen": r["last_seen"]} for r in rows]

    def revoke_session(self, user_id: str, session_id: str) -> bool:
        with self.lock:
            cursor = self.conn.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token_hash LIKE ?",
                (user_id, f"{session_id}%"))
            self.conn.commit()
        return cursor.rowcount > 0

    def purge_expired(self) -> int:
        with self.lock:
            cursor = self.conn.execute("DELETE FROM sessions WHERE expires_at < ?", (_now(),))
            self.conn.commit()
        return cursor.rowcount

    def close(self) -> None:
        with self.lock:
            self.conn.close()
