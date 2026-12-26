"""What the node's own chat is told of a call over MCP that ran (2.9).

A model that was turned by a text it read calls a tool as readily as one doing what it was asked, and nothing on the node's
side can tell the two apart. What the node can do is say it somewhere the model does not write: the chat of ``notice_level``
in ``mcp_tools.json``, where the changes of the MCP users are said already.

* **A stored password now sent to a new address** - always, for one login on many servers is ordinary and nothing
  is refused. Read off the node's own two files, before the call and after it (:class:`Logins`), whatever tool wrote them and
  however it ended: a registrar's own answer was asked first, and a call stopped at its deadline, an import, or a command
  that wrote the file itself answered nothing.
* **A link of the node that another connection took over** (:func:`link_taken`) - unless the scheduler's lease moved -
  **a token dbabrain.dev takes no more** (:func:`link_ended`), **and another machine put in the node's place**
  (:func:`node_replaced`).
* **A call of a tool the node names in ``notice_tools``** - none as shipped: a chat that speaks at every
  ``run-cmd`` is not read, so which calls are worth a line is the node's to state. A dry run and a plan changed nothing. SQL
  that was not committed is told, and as that: Oracle and MySQL keep DDL without being asked.

Names only: the user, the tool, the servers, a password's reference. Never a value, and never the SQL or the command.

**The call has run by then**, so a chat that is not configured, or a message that cannot be queued, undoes nothing: the
answer says that nobody was told, and why.
"""

from __future__ import annotations

import socket
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dbabrain.lib import login_addresses
from dbabrain.lib.json_io import load_json_file


@dataclass(frozen=True)
class Call:
    """One call that ran: what was asked, of which servers, by whom, and whether it was done."""

    tool: str
    operation: str
    request: Mapping[str, Any]
    servers: list[str]
    user_id: str
    request_id: Any
    ok: bool

    @property
    def tried_only(self) -> bool:
        """It says of itself that it changes nothing: a dry run, a plan."""
        return self.request.get("dry_run") is True or self.request.get("plan") is True

    @property
    def ended(self) -> str:
        if not self.ok:
            return "it failed"
        kept = self.tool != SQL_WRITE or self.request.get("commit") is True or self.request.get("autocommit") is True
        return "done" if kept else "done, not committed"


#: The one tool whose request says by leaving ``commit`` out that its rows are not kept.
SQL_WRITE = "run-sql-write"


@dataclass(frozen=True)
class Logins:
    """Where the node's stored passwords went before a call, and which it held: what :meth:`moved` compares with."""

    served: login_addresses.Served
    refs: frozenset[str]

    @classmethod
    def of(cls, node: Any) -> Logins:
        folder = Path(node.data_dir)
        documents = [load_json_file(path, raw=True) if path.is_file() else {}
                     for path in (folder / "db_instances.json", folder / "users.json")]
        return cls(login_addresses.served(*documents), frozenset(node.secrets()))

    def moved(self, after: Logins) -> list[dict[str, str]]:
        """The passwords ``after`` sends somewhere new. One the store did not hold before the call was made by it, for that
        address (a lab database's)."""
        return login_addresses.at_new_addresses(self.served, after.served, typed=after.refs - self.refs)


def logins(node: Any) -> Logins | None:
    """:class:`Logins` of now; None, said on stderr, where the two files cannot be read."""
    try:
        return Logins.of(node)
    except Exception as exc:  # noqa: BLE001 - what the call itself does with such a file is its own to say
        print(f"dbabrain mcp: where the stored passwords are sent cannot be read ({type(exc).__name__})", file=sys.stderr)
        return None


#: How many moved passwords one message names; an import of a whole configuration moves them all.
MOST_NAMED = 10


def _login_line(row: dict[str, Any]) -> str:
    before = str(row.get("served_before") or "")
    return (f"The stored password {row.get('password_ref')} is now sent to {row.get('address')} ({row.get('server_id')}); "
            + (f"it was sent to {before}." if before else "it was sent to no server before."))


def text_of(call: Call, rows: list[dict[str, str]], *, named: bool) -> tuple[str, str]:
    """``(the message, its type)`` of one call that ran; ``("", "")`` when there is nothing to say of it. ``rows``: the
    passwords it moved. ``named``: the node names the tool in ``notice_tools``."""
    moved = [_login_line(row) for row in rows[:MOST_NAMED]]
    if len(rows) > MOST_NAMED:
        moved.append(f"And {len(rows) - MOST_NAMED} more.")
    if not moved and not (named and not call.tried_only):
        return "", ""
    level, kind = ("WARNING", "warning") if moved else ("LOGGING", "plain") if call.ok else ("ERROR", "failed")
    what = " ".join(part for part in (call.tool, call.operation) if part)
    where = f" on {', '.join(call.servers)}" if call.servers else ""
    head = (f"{level}|{socket.gethostname()}|MCP: {call.user_id} ran {what}{where} - {call.ended} "
            f"(request {call.request_id}).")
    return "\n".join([head, *moved, *(["If nobody asked for it, set the record back and change that password."]
                                      if moved else [])]), kind


def tell(node: Any, call: Call, answer: dict[str, Any], *, before: Logins | None) -> None:
    """Queue the message of a call that ran; where it cannot be, ``answer`` gets a ``warning`` saying so. ``before``:
    :func:`logins` read before it ran; None for a call that only reads."""
    after = logins(node) if before is not None else None
    rows = before.moved(after) if before is not None and after is not None else []
    try:
        named = call.tool in node.users().settings().notice_tools
    except Exception:  # noqa: BLE001 - settings that cannot be read stop the call before it runs; here it has run
        named = False
    text, kind = text_of(call, rows, named=named)
    if not text:
        return
    why = _queued(node, text, kind)
    if why:
        print(f"dbabrain mcp: request {call.request_id} ({call.tool}) ran, and the node's chat was not told - {why}",
              file=sys.stderr)
        what = "a stored password is now sent to a new address" if rows else "this call is one the node tells of"
        answer["warning"] = " ".join(part for part in (answer.get("warning"), f"{what}, and nobody was told: {why}") if part)


def link_taken(node: Any, where: str) -> None:
    """Another link with this node's token takes its calls, and this node did not hand them over (``mcp.relay.link_taken``)."""
    text = (f"WARNING|{socket.gethostname()}|MCP: another connection of this node takes its calls now"
            + (f", from {''.join(char for char in where if char.isprintable())}" if where else "") + ".\n"
            "This node did not hand them over. If you did not start it - a second `dbabrain mcp connect`, a restore of this node "
            "elsewhere - somebody holds the node's token and reads its calls: run `dbabrain mcp connect --relink` on the node, which gives it "
            "a new token and ends this one.")
    why = _queued(node, text, "warning")
    if why:
        print(f"dbabrain mcp: another connection of this node takes its calls, and nobody was told - {why}", file=sys.stderr)


def link_ended(node: Any) -> None:
    """dbabrain.dev takes this node's token no more, and this node was not linked again itself (``mcp.relay.connect_node``). Its
    token ends when another machine is linked with its account - by whoever holds its dbabrain key, or by one approval of a
    code - and that machine is then this node to dbabrain.dev. Until 2.9 the node waited, and said so in its own log alone."""
    text = (f"ERROR|{socket.gethostname()}|MCP: dbabrain.dev no longer takes this node's token, and no call reaches it now.\n"
            "Another machine was linked with this node's account or dbabrain key, or the node was unlinked. If you did not do it: "
            "`dbabrain key-request` for a new key, which ends the old one, then `dbabrain mcp connect --relink` and `dbabrain mcp register`.")
    why = _queued(node, text, "failed")
    if why:
        print(f"dbabrain mcp: dbabrain.dev no longer takes this node's token, and nobody was told - {why}", file=sys.stderr)


def _moment(seconds: Any) -> str:
    """A moment dbabrain.dev named, as UTC; '' when it named none that can be read."""
    if not isinstance(seconds, int) or isinstance(seconds, bool):
        return ""
    try:
        return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return ""


def node_replaced(node: Any, node_id: str, approved_at: Any, replaced_at: Any) -> None:
    """Another machine is this node now: its admin said so on dbabrain.dev's replacement page, and that machine
    registered under this node's id (``mcp.relay.replaced_told`` - dbabrain.dev's answer to the token it takes no
    more). Every call of the node's accounts goes there from then on. A yes the admin gave knowingly is the node
    moved; one they did not is the whole of what a stolen key and a stolen sign-in are for - so it is said here, on
    the machine that was the node, where whoever did it does not write. Names and moments only, never a token."""
    named = "".join(char for char in node_id if char.isprintable())[:64]
    approved, moved = _moment(approved_at), _moment(replaced_at)
    text = (f"ERROR|{socket.gethostname()}|MCP: another machine is this node now - dbabrain.dev registered the node "
            f"{named or '(not named)'} for it" + (f" at {moved}" if moved else "") + ", by the yes of this node's admin on its "
            "replacement page" + (f" at {approved}" if approved else "") + ".\n"
            "Every call of this node's accounts goes to that machine now, and none comes here. If the node was moved or "
            "restored on purpose, stop this one. If nobody did that, somebody holds the admin's dbabrain key and their "
            "sign-in: `dbabrain key-request` for a new key, which ends the old one, then on this node `dbabrain mcp connect "
            "--relink` and `dbabrain mcp register` with \"replaces_node\": true - the same page gives the place back.")
    why = _queued(node, text, "failed")
    if why:
        print(f"dbabrain mcp: another machine took this node's place at dbabrain.dev, and nobody was told - {why}",
              file=sys.stderr)


def _queued(node: Any, text: str, kind: str) -> str:
    """Why ``text`` was not queued to the chat of ``notice_level``; "" when it was."""
    from dbabrain.db import mcp_requests as R
    from dbabrain.mcp import users as U

    try:
        users = node.users()
        level = users.settings().notice_level
        chat, why = U._operator_chat(level)
        if not chat:
            return f"{why}. Set {U.notice_setting(level)}."
        R.said_with(users.store(), R.Notice(chat_id=chat, text_of=lambda _result: text, note="MCP call",
                                            source_type="mcp_call", message_type=kind), None)
    except Exception as exc:  # noqa: BLE001 - the call ran; what failed is said in its answer
        return f"the message could not be queued ({type(exc).__name__})"
    return ""


__all__ = ["Call", "Logins", "link_ended", "link_taken", "logins", "node_replaced", "tell", "text_of"]
