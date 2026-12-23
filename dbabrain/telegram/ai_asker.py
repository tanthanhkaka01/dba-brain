"""The person who asks the assistant, as the MCP user of this node their tools run as (2.7.0.75, ORD 572, N-05).

Until 2.7.0.75 the assistant ran any tool that reads, on any server and on the node itself, for whoever may ask it: the
asker's level decided what ``read-store`` showed, and nothing else. The operator, 2026-12-23: *the AI assistant runs by the
user of the person asking*. So each person **states** the MCP user they are, and their questions reach what that user
reaches over MCP - decided at every call by the same function (``lib.mcp_held``), and recorded under that user:

* a Telegram user - ``mcp_user_id`` on their entry of ``users[]`` in ``data/ai_assist.json``;
* a reader of the report pages' box - their console account's entry in its ``web_users[]``;
* whoever runs the node's command line (``dbabrain telegram ai-ask``) - ``local_user_id`` of ``data/mcp_tools.json``, as
  every MCP call made on the node itself.

**Nobody named is nobody**: no tool is offered and none runs, and the answer says why and what an administrator sets -
never a default user, never the node's own. A question that needs no tool is answered as before.

**The assistant is an app**, :data:`~dbabrain.lib.ai_assist.MCP_APP`, and a user calls only from the apps they are
allowed. Naming the person in ``ai_assist.json`` *is* that permission (:func:`as_the_assistants`), given in the file an
administrator changes; ``allowed_apps`` stays the list of the apps that come through dbabrain.dev, and a user nobody names
there cannot be asked for through the assistant.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from dbabrain.db.node_users import Snapshot, UsersOfNode
from dbabrain.lib import ai_assist as A
from dbabrain.lib import errors
from dbabrain.lib.mcp_users import McpUser, McpUsersError

#: Where an administrator reads who the users are, and why a set of them does not hold.
USER_LIST = "`dbabrain mcp user-list`"


class NoMcpUser(errors.Refused):
    """No tool runs for this person now: why, and what an administrator sets - said in the answer they read."""


@dataclass(frozen=True)
class NodeFacts:
    """What ``db.node_users.UsersOfNode`` reads a node's users against."""

    data_dir: Path
    reference: list[dict[str, Any]]
    operations: frozenset[str]


def as_the_assistants(user: McpUser) -> McpUser:
    """``user`` with the assistant among the apps they may call from: they are named in ``ai_assist.json`` (or are the
    node's own local user), which is the permission. For the decision of one call, never written anywhere."""
    return replace(user, allowed_apps=(*user.allowed_apps, A.MCP_APP))


@dataclass
class Asker:
    """One person's question. ``asker_id``: who asks as ``ai_requests`` keeps them - a Telegram id, ``web:<username>``,
    ``cli``. ``mcp_user_id``: the user they are named as, None for nobody; not read when ``local`` - the command line
    runs as the node's ``local_user_id``. ``named_in``: where an administrator names them."""

    users: UsersOfNode
    asker_id: str
    who: str
    named_in: str
    mcp_user_id: str | None = None
    local: bool = False
    #: The user :meth:`standing` found them to be - for the line the model is told, not for a decision.
    known_as: str = ""
    #: Why a call of this question ran no tool for who its asker is - what the answer ends with. A refusal of their
    #: user's rights is not one: the model reads it, and says what it could not read.
    stopped: str = ""

    def user_id(self) -> str:
        """The MCP user, read now - :class:`NoMcpUser` when nobody is named."""
        if self.local:
            try:
                return self.users.local_user_id()
            except McpUsersError as exc:
                raise NoMcpUser(f"{exc}.") from None
            except Exception as exc:  # noqa: BLE001 - said to whoever runs the command line
                raise NoMcpUser(f"this node's mcp_tools.json cannot be read ({type(exc).__name__}).") from None
        if not self.mcp_user_id:
            raise NoMcpUser(f"{self.who} is named as no MCP user of this node - an administrator sets "
                            f"{A.MCP_USER_FIELD} on {self.named_in} to the user they are ({USER_LIST}).")
        return self.mcp_user_id

    def snapshot(self) -> Snapshot:
        """The node's users as they are now - :class:`NoMcpUser` when they, or the settings a call's row is stored
        under, cannot be read. Its own why names other users, so it goes to the node's log and not into a chat."""
        try:
            snapshot = self.users.snapshot()
        except Exception as exc:  # noqa: BLE001 - whatever stops the read, no tool runs
            print(f"dbabrain assistant: the MCP users cannot be read - {type(exc).__name__}: {str(exc)[:300]}",
                  file=sys.stderr)
            raise NoMcpUser(f"this node's MCP users cannot be read ({type(exc).__name__}) - an administrator sees why "
                            f"with {USER_LIST}.") from None
        if snapshot.users is None:
            print(f"dbabrain assistant: the MCP users do not hold - {snapshot.error}", file=sys.stderr)
        return snapshot

    def why_none(self, snapshot: Snapshot, user_id: str) -> str:
        """Why no tool runs for ``user_id`` in ``snapshot``, whatever is asked - "" when a call may be decided."""
        if snapshot.users is None:
            return ("this node's MCP users do not hold together, so no call runs as one of them - an administrator puts "
                    f"right what {USER_LIST} says.")
        user = snapshot.users.user_by_id(user_id)
        if user is None:
            return (f"{user_id}, the user {self.who} is named as, is no MCP user of this node - an administrator sets "
                    f"{A.MCP_USER_FIELD} on {self.named_in} to one that is ({USER_LIST}), or adds the user "
                    "(`dbabrain mcp user-set`).")
        if not user.active:
            return (f"the MCP user {user_id} is switched off - an administrator switches it on (`dbabrain mcp user-set`, "
                    f"\"active\": true) or names another on {self.named_in}.")
        if user.account is None:
            return (f"the MCP user {user_id} is tied to no email, and a call is stored under its user's tie - an "
                    f"administrator invites the person (`dbabrain mcp invite --user {user_id}`) or ties them "
                    "(`dbabrain mcp tie`).")
        return ""

    def standing(self) -> tuple[McpUser, Snapshot]:
        """Who the asker is now, before the question is asked - or :class:`NoMcpUser`."""
        user_id, snapshot = self.user_id(), self.snapshot()
        why = self.why_none(snapshot, user_id)
        if why:
            raise NoMcpUser(why)
        self.known_as = user_id
        return snapshot.users.user_by_id(user_id), snapshot


__all__ = ["Asker", "NoMcpUser", "NodeFacts", "as_the_assistants"]
