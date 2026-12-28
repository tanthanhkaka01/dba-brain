"""A login a server refused is offered a stated number of times, then left alone until what is stored for it changes.

``INSTANCE_STATUS`` runs every 30 seconds, and each run signs in. With a password somebody had changed on the server and not here, that
was ten refused sign-ins in five minutes: Oracle's default profile locks the account at the tenth, and whatever else uses it with it.

What counts as refused is :mod:`dbabrain.lib.login_refusal`'s to say, by the engine's code: a server that is down or starting is asked
again as before. The refusals are kept in the store (``refused_logins``), so both nodes and every process of a pass know them.

**What it costs a pass is one read of a table that is empty on most days.** Nothing is asked of a server whose login works; where one
was refused, its stored password is compared once, and a server left alone is not waited for at all.

A login is offered again when the name or the password stored for it is another one, when somebody says so (``collect --force``), or
in a trial (``--test-run``), which keeps nothing. Metrics alone: a SQL task and a backup sign in by themselves.
"""

from __future__ import annotations

import threading
from typing import Any

from dbabrain.db.metric_store import MetricStore
from dbabrain.lib import login_refusal, sql_access
from dbabrain.lib.login_refusal import password_check
from dbabrain.metrics.executor import connection_block
from dbabrain.metrics.models import MetricTarget

__all__ = ["RefusedLogins"]


def _server(target: MetricTarget) -> str:
    return str(target.server_id or target.target_id)


class RefusedLogins:
    """The open refusals as a pass read them at its start, and what it adds to them."""

    def __init__(self, store: MetricStore, *, sign_ins: int, ask_again: bool = False) -> None:
        self._store = store
        self._limit = int(sign_ins)
        self._ask_again = bool(ask_again)
        self._lock = threading.Lock()
        self._open = {(row["server_id"], row["login_name"]): row for row in store.open_refused_logins()}
        self._servers = {server for server, _login in self._open}
        self._checked: dict[tuple[str, str], str] = {}

    @staticmethod
    def _login(target: MetricTarget, secrets: dict[str, str]) -> tuple[str, str]:
        """``(name, password)`` this target is signed in with; two empty texts where none resolves."""
        if sql_access.is_legacy(target.sql_access):
            credential = target.credential if isinstance(target.credential, dict) else {}
            ref = str(credential.get("password_ref") or "")
            return str(credential.get("username") or ""), str(credential.get("password") or secrets.get(ref) or "")
        block = connection_block(target, secrets)
        return str(block.get("username") or ""), str(block.get("password") or "")

    def left_alone(self, target: MetricTarget, secrets: dict[str, str]) -> str:
        """Why this server is not signed in to in this pass, as the message of its one row; ``""`` when it is.

        A server with no refusal is answered from a set. Another password stored for the login ends the record; the record of
        a login that this target does not use may be another target's of the same server, and is left."""
        server = _server(target)
        if server not in self._servers or self._ask_again:
            return ""
        with self._lock:
            name, password = self._login(target, secrets)
            row = self._open.get((server, name))
            if (server, name) in self._checked:
                return self._checked[server, name]
            if row is None:
                return ""
            if not password_check(password, salt=row["password_salt"], mark=row["password_mark"]):
                self._end(row, "another password is stored for this login")
                return ""
            said = "" if int(row["sign_ins"]) < self._limit else (
                f"Connection failed: not tried. The server refused the login {name} {row['sign_ins']} time(s) up to {row['last_refused_at']}: "
                f"its name or its password is wrong (an engine does not say which). It is left alone so that the account is not locked, "
                f"until another password or name is stored for it, or `dbabrain metrics collect --force --target-id {target.target_id}` is "
                f"run. The server said: {row['answer']}")
            self._checked[server, name] = said
            return said

    def answered(self, target: MetricTarget, secrets: dict[str, str], messages: list[str], *, signed_in: bool) -> None:
        """What a server's SQL metrics met: ``messages`` of those whose connect failed, and whether one was signed in."""
        refusals = [found for found in (login_refusal.refusal(sql_access.normalize_db_type(target.db_type), text) for text in messages) if found]
        server = _server(target)
        if refusals and not signed_in:
            name, password = self._login(target, secrets)
            if name:
                self._store.note_refused_login(server_id=server, db_type=str(target.db_type or ""), login_name=name, password=password,
                                               sign_ins=sum(found.sign_ins for found in refusals), answer=messages[0][:1000])
        elif signed_in and server in self._servers:
            with self._lock:
                name, _password = self._login(target, secrets)
                row = self._open.get((server, name))
                if row is not None:
                    self._end(row, "signed in")

    def _end(self, row: dict[str, Any], because: str) -> None:
        self._store.end_refused_login(int(row["refused_login_id"]), because=because)
        self._open.pop((row["server_id"], row["login_name"]), None)
        self._servers = {server for server, _login in self._open}
