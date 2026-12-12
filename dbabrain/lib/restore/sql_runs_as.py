"""Who a SQL Server restore's SQL runs as - stated on the entry, never assumed (1.510, 2026-12-08).

The operator, 2026-12-08 (translated): *the config must say clearly whether the restore's SQL (mssql) runs
as an OS user or a SQL Server user, and as which user.* Until then a SQL Server restore entry said it in
two environment variables a reader had to know about - ``env.MSSQL_USER`` and
``env_secrets.MSSQL_PASSWORD`` - and that was the only way: every statement went over TCP from the node
as that SQL Server login. APP-DB (ORD 504) has no SQL login with the rights to restore, only its
Windows administrator, so SALESDB_STG was restored by hand with ``sqlcmd -E`` over WinRM.

``sql_runs_as`` is one object, and every SQL statement of the restore runs as what it says:

* ``{"login": "sql", "username": "tanthanh_dba", "password_ref": "MSSQL_..."}`` - the SQL Server login,
  over TCP from the node to the instance's port (what every entry ran as before; ``upgrade-config``
  writes it from ``env.MSSQL_USER`` / ``env_secrets.MSSQL_PASSWORD``, and the two must agree with it);
* ``{"login": "os", "username": "Administrator", "credential_name": "remote_winos_..."}`` - the target
  host's OS account, by Windows authentication: each statement is run on the host itself, through a
  session opened as that account (``cmd_access`` of the target - WinRM or Windows OpenSSH), by .NET's
  SqlClient. ``credential_name`` names the remote credential the session logs in with, and ``username``
  says its user in the entry - the two are held to each other where the credential is read.

Pure values and rules: the app reads the entry and the credentials, ``common`` runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from dbabrain.lib.errors import ConfigError

#: The two answers.
SQL_LOGIN = "sql"
OS_LOGIN = "os"
LOGINS = (SQL_LOGIN, OS_LOGIN)

#: The fields each answer takes - every one required, nothing else allowed.
FIELDS = {SQL_LOGIN: ("login", "username", "password_ref"), OS_LOGIN: ("login", "username", "credential_name")}


class SqlRunsAsError(ConfigError):
    """``sql_runs_as`` is missing, malformed, or disagrees with what else the entry states."""


@dataclass(frozen=True)
class SqlRunsAs:
    login: str
    username: str
    password_ref: str = ""
    credential_name: str = ""

    @property
    def is_os(self) -> bool:
        return self.login == OS_LOGIN

    def said(self) -> str:
        """One phrase for a plan or a message: who the SQL runs as."""
        if self.is_os:
            return f"the OS account {self.username} (Windows authentication, on the host; credential {self.credential_name})"
        return f"the SQL Server login {self.username} (over TCP from the node)"


def parse(raw: Any, *, label: str, env: dict[str, Any] | None = None,
          env_secrets: dict[str, Any] | None = None) -> SqlRunsAs:
    """``raw`` read strictly - or :class:`SqlRunsAsError` naming what is wrong.

    ``env`` / ``env_secrets``: the entry's, held to a ``sql`` answer - two statements of one login that
    disagree are refused rather than one of them picked."""
    where = f"{label}.sql_runs_as"
    if not isinstance(raw, dict):
        raise SqlRunsAsError(
            f"{where} is not stated - say who the restore's SQL runs as: "
            '{"login": "sql", "username", "password_ref"} (a SQL Server login) or '
            '{"login": "os", "username", "credential_name"} (the target host\'s OS account, Windows authentication).')
    login = str(raw.get("login") or "").strip().lower()
    if login not in LOGINS:
        raise SqlRunsAsError(f'{where}.login must be "sql" or "os"; got {raw.get("login")!r}.')
    allowed = FIELDS[login]
    extra = sorted(set(raw) - set(allowed))
    if extra:
        raise SqlRunsAsError(f"{where}: {', '.join(extra)} do not belong to a {login!r} login - it takes "
                             f"{', '.join(allowed)}.")
    values = {name: str(raw.get(name) or "").strip() for name in allowed if name != "login"}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise SqlRunsAsError(f"{where}: {', '.join(missing)} must be stated for a {login!r} login.")
    runs_as = SqlRunsAs(login=login, **values)
    if login == SQL_LOGIN:
        stated_user = str((env or {}).get("MSSQL_USER") or "").strip()
        stated_ref = str((env_secrets or {}).get("MSSQL_PASSWORD") or "").strip()
        if stated_user and stated_user != runs_as.username:
            raise SqlRunsAsError(f"{where}.username is {runs_as.username!r} and env.MSSQL_USER is {stated_user!r} - "
                                 "one login, stated twice and differently; make them the same.")
        if stated_ref and stated_ref != runs_as.password_ref:
            raise SqlRunsAsError(f"{where}.password_ref is {runs_as.password_ref!r} and env_secrets.MSSQL_PASSWORD is "
                                 f"{stated_ref!r} - one login, stated twice and differently; make them the same.")
    return runs_as


def ran_on(env: dict[str, Any] | None, env_secrets: dict[str, Any] | None) -> dict[str, str] | None:
    """What an entry that states no ``sql_runs_as`` ran as - the SQL Server login of ``env.MSSQL_USER``;
    ``None`` when the entry does not say that either (it is then refused, never given ``sa``)."""
    username = str((env or {}).get("MSSQL_USER") or "").strip()
    password_ref = str((env_secrets or {}).get("MSSQL_PASSWORD") or "").strip()
    if not username or not password_ref:
        return None
    return {"login": SQL_LOGIN, "username": username, "password_ref": password_ref}


def credential_agrees(runs_as: SqlRunsAs, credential_username: str, *, label: str) -> None:
    """An ``os`` login's ``username`` is the user its credential logs in as - refused when they differ.

    A domain user may be written with or without its domain (``CORP\\dba`` / ``dba``); the user part is
    compared, case-insensitively, as Windows compares it."""
    def user(text: str) -> str:
        text = str(text or "").strip()
        return text.rsplit("\\", 1)[-1].split("@", 1)[0].lower()

    if user(runs_as.username) != user(credential_username):
        raise SqlRunsAsError(f"{label}.sql_runs_as.username is {runs_as.username!r}, but credential "
                             f"{runs_as.credential_name!r} logs in as {credential_username!r} - the entry must "
                             "name the user its SQL really runs as.")
