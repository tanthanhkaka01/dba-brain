"""Whether a record declaring a ``node_role`` runs on a node with a given role.

Three readers asked this question with three copies of the answer: the daemon (which app commands
run here), the Telegram command processor (which support commands this node answers) and, from
0.22.0, ``self-status`` (which app commands this node would run). The copies had already drifted in
the one place that matters — what an EMPTY role means — so the rule lives here once and each caller
states its own default rather than re-deriving the rest.
"""

from __future__ import annotations

import os
from typing import Mapping

from dbabrain.lib.errors import ConfigError

#: Spellings meaning "every node". ``both`` and ``any`` are legacy and still in configs.
EVERY_NODE = frozenset({"all", "both", "any"})

#: The variable that declares this node's role, and the two roles it may name.
NODE_ROLE_ENV = "DBABRAIN_NODE_ROLE"
NODE_ROLES = ("master", "worker")

#: What an EMPTY ``node_role`` passed to :func:`runs_on` compares as. A process's own role is no
#: longer defaulted (:func:`declared_node_role`); this only reads a caller that hands none.
DEFAULT_NODE_ROLE = "master"


class NodeRoleNotDeclared(ConfigError):
    """``DBABRAIN_NODE_ROLE`` holds a word that is not a role."""


def declared_node_role(environ: Mapping[str, str] | None = None) -> str:
    """This node's role: ``DBABRAIN_NODE_ROLE``, and ``master`` when it is not set.

    The one reader of the variable - the configuration, the Telegram processor (which used to
    assume ``worker``) and the daemon all ask here. Unset means ``master``, as before 2.0.0 (the
    operator, 2026-12-02: *if it is not declared, master as before* - for a while that day it was
    required). A worker declares ``worker`` in its compose file; a worker that forgot would call
    itself master, and still have no clear file to run and no passphrase to open the sealed ones
    (plan ``audits/20261202_plan_worker_sealed_at_rest.md`` 1.1). A word that is not a role -
    ``both``, a typo - is refused rather than read as master.
    """
    raw = (os.environ if environ is None else environ).get(NODE_ROLE_ENV, "")
    role = str(raw or "").strip().lower()
    if not role:
        return DEFAULT_NODE_ROLE
    if role in NODE_ROLES:
        return role
    raise NodeRoleNotDeclared(
        f"{NODE_ROLE_ENV} must be master or worker (or unset, which means master); it is {raw!r}.")


def runs_on(command_role: str | None, node_role: str | None, *, default: str = "all") -> bool:
    """True when a record with ``command_role`` runs on a node whose role is ``node_role``.

    ``default`` is what an empty ``command_role`` means, and it differs per caller on purpose: an
    app command with no role runs everywhere (``all``), a Telegram support command with none stays
    on the worker, where ``APP-TELEGRAM`` has always run it.
    """
    role = str(command_role or "").strip().lower() or str(default).strip().lower()
    if role in EVERY_NODE:
        return True
    return role == (str(node_role or "").strip().lower() or DEFAULT_NODE_ROLE)
