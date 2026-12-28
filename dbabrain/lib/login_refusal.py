"""Did the server refuse this login's name or password - that, and nothing else?

A wrong password offered every half minute locks the account: Oracle's default profile does it after ten. So a refused login is
offered a stated number of times and then left alone until what is stored for it changes. That is right for one answer of a server
only, and wrong for every other - a server that is down, starting, being upgraded, or that lets the login in and not into the
database has to be asked again.

**By the engine's own code, never by its words.** The words are the same: on 2026-12-20 a SQL Server in the middle of an upgrade
answered *Login failed for user 'dbabrain'. Reason: Server is in script upgrade mode* (18401), nine times, and was read as a wrong
password. The codes:

| Engine | Refused | Not this, though a login failed |
| --- | --- | --- |
| SQL Server | 18456 | 18401 upgrade, 18451 / 18461 admin or single user only, 18452 domain not trusted, 18470 disabled, 18486 locked, 18487 / 18488 password expired or to be changed, 4060 / 4064 the database, 17892 a logon trigger |
| PostgreSQL | ``28P01`` | ``28000`` (``pg_hba.conf``, a role that may not log in), ``3D000`` no such database, ``53300`` too many connections, ``57P03`` starting |
| Oracle | ORA-01017 | ORA-28000 locked, ORA-28001 expired, ORA-01045 no ``CREATE SESSION``, ORA-01033 / 01034 starting or down; ORA-02063: another server's answer over a database link |
| MySQL | 1045 | 3118 locked, 1862 expired, 1044 the database, 1130 the host is not let in, 1040 too many connections |

**A wrong name reads as a wrong password, on purpose of the engines**: each answers the same for both, so that nobody can try out
which names exist. No client can tell them apart, and the sentence made from this says *the name or the password*, with the name.

Pure text: no connection, no store. The caller asks this only of a failure to **connect** - a statement that failed may carry the same
code from a linked server.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass

__all__ = ["Refusal", "password_check", "password_mark", "refusal"]

_REFUSED = {
    # pymssql: (18456, b"Login failed ...; ODBC: ... (18456) (SQLDriverConnect)
    "sqlserver": re.compile(r"\(18456[,)]"),
    # pg8000 answers the error's fields: 'C': '28P01'
    "postgresql": re.compile(r"(?<![0-9A-Z])28P01(?![0-9A-Z])"),
    "oracle": re.compile(r"\bORA-0*1017\b", re.IGNORECASE),
    # pymysql: (1045, "Access denied ...; mysql.connector: 1045 (28000): Access denied
    "mysql": re.compile(r"\(1045,|\b1045 \(28000\)"),
}
_ANOTHER_REASON = {
    "sqlserver": re.compile(r"\((?:4060|4064|17892|18401|18451|18452|18461|18470|18486|18487|18488)[,)]"),
    "postgresql": re.compile(r"(?!)"),
    "oracle": re.compile(r"\bORA-(?:28000|28001|0*1045|0*1033|0*1034|0*2063)\b", re.IGNORECASE),
    "mysql": re.compile(r"\((?:3118|1862|1044|1130|1040),"),
}
#: SQL Server is asked twice where its driver is not stated: over ODBC, then with pymssql. The message holds both answers.
_SECOND_ANSWER = "ODBC error:"


@dataclass(frozen=True)
class Refusal:
    """What a refused connect came to."""

    #: How many sign-ins the server counted for it: 2 where both drivers were refused.
    sign_ins: int


def refusal(db_type: str, message: object) -> Refusal | None:
    """The :class:`Refusal` in the message of a failed connect, or ``None``: it failed for another reason, or for one not known."""
    engine, text = str(db_type or "").strip().lower(), str(message or "")
    refused = _REFUSED.get(engine)
    if refused is None or not refused.search(text) or _ANOTHER_REASON[engine].search(text):
        return None
    first, _, second = text.partition(_SECOND_ANSWER)
    return Refusal(sign_ins=2 if engine == "sqlserver" and refused.search(first) and refused.search(second) else 1)


# scrypt, so that what is kept says whether a stored password is still the refused one, and nothing about the password itself.
_COST = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32}


def password_mark(password: str, salt: str) -> str:
    """What is kept of a refused password. ``salt`` is hexadecimal, one a record."""
    return hashlib.scrypt(str(password).encode("utf-8"), salt=bytes.fromhex(salt), **_COST).hex()


def password_check(password: str, *, salt: str, mark: str) -> bool:
    """Is ``password`` the one ``mark`` was made of? A record that cannot be read is of no password."""
    try:
        return hmac.compare_digest(password_mark(password, salt), str(mark))
    except ValueError:
        return False
