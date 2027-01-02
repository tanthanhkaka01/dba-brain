"""What PostgreSQL keeps of a password, made here, so that the password itself is in no statement.

``ALTER USER x WITH PASSWORD 'y'`` is DDL: a server with ``log_statement = ddl`` writes it into its log as it came, and
``pg_stat_activity`` shows it while it runs. PostgreSQL takes the verifier in the same place - what it would have made of the password -
and ``psql``'s ``\\password`` has always sent that. The form is the server's own setting (``password_encryption``): a server set to ``md5``
for the sake of clients that know nothing newer is given that.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from dbabrain.lib import errors

__all__ = ["SETTINGS", "VerifierError", "md5", "scram_sha_256", "verifier"]

#: One row: how this server keeps a password, and how many rounds of SCRAM (``scram_iterations``, 16 and later; NULL before).
SETTINGS = "SELECT current_setting('password_encryption') AS encryption, current_setting('scram_iterations', true) AS iterations"

#: PostgreSQL's own number before it had a setting for it.
_ITERATIONS = 4096


class VerifierError(errors.Refused):
    """A password whose verifier would not be the one the server makes."""


def md5(password: str, user: str) -> str:
    return "md5" + hashlib.md5((password + user).encode("utf-8"), usedforsecurity=False).hexdigest()


def scram_sha_256(password: str, *, iterations: int = _ITERATIONS, salt: bytes | None = None) -> str:
    """``SCRAM-SHA-256$<iterations>:<salt>$<StoredKey>:<ServerKey>`` (RFC 5802, 7677)."""
    if not password.isascii() or not password.isprintable():
        # The server puts such a password through SASLprep first, and one letter read otherwise locks the login out.
        raise VerifierError("a PostgreSQL password is set here in printable ASCII letters alone; choose another")
    salt = secrets.token_bytes(16) if salt is None else salt
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("ascii"), salt, iterations)
    stored = hashlib.sha256(hmac.digest(salted, b"Client Key", "sha256")).digest()
    server = hmac.digest(salted, b"Server Key", "sha256")
    salt_text, stored_text, server_text = (base64.b64encode(part).decode("ascii") for part in (salt, stored, server))
    return f"SCRAM-SHA-256${iterations}:{salt_text}${stored_text}:{server_text}"


def verifier(password: str, user: str, *, encryption: str, iterations: object = None) -> str:
    """The verifier of ``password`` in the form the server keeps, as :data:`SETTINGS` answered."""
    form = str(encryption or "").strip().lower()
    if form == "scram-sha-256":
        return scram_sha_256(password, iterations=int(str(iterations or _ITERATIONS)))
    if form in ("md5", "on", "true", "yes", "1"):  # before 10 a switch, and on was md5
        return md5(password, user)
    raise VerifierError(f"password_encryption is {encryption!r} on this server, which is no form known here - nothing was changed")
