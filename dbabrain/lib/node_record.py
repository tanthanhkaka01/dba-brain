"""This dbabrain node's own record - the ``dbabrain_node`` block of ``db_instances.json`` (2.3, item 2.3.0.1, step A2).

The operator, 2026-12-17: a tool that reaches no server - the store, the target list - is granted like any other, on
``server_id`` ``0``; *not a default: it is added into the instances file*; *a record of its own for the node, naming
the store's record - no metrics collected, it is only there so that server_id 0 exists*. It is a **block beside the
``db_instances`` list, not a row of it**: some ninety modules read that list (metrics, reports, SLA, backup and
restore loaders, the bot's server list, the pages), and a row there would reach every one of them; the block reaches
none, so nothing collects it - by construction, not by a rule each reader must keep.

What the code never knows is the id itself: ``0`` is the file's word, read from ``server_id``. What is held here:

* the block is its declared model (strict, every field stated - ``lib.models``' ``dbabrain_node``);
* ``store_server_id`` and ``host_server_id`` name records of the list;
* no record of the list carries the node's id - one id, one record (*server_id is the only key*).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from dbabrain.lib import errors

#: The block's key in ``db_instances.json``, as the reference's ``dbabrain_node`` entry places it (``used_in``).
BLOCK = "dbabrain_node"


class NodeRecordError(errors.ConfigError):
    """The node's block of ``db_instances.json`` breaks its model or names what is not in the inventory."""


@dataclass(frozen=True)
class NodeRecord:
    server_id: str
    store_server_id: str
    host_server_id: str
    note: str


def parse_node_record(document: Any) -> NodeRecord | None:
    """The node's record from the whole ``db_instances.json`` document; None where the file states none (a node
    that grants nothing on it). Every way it is wrong is refused by name - never read past."""
    from dbabrain.lib import model_rules

    if not isinstance(document, dict) or BLOCK not in document:
        return None
    try:
        model = model_rules.validated(BLOCK, document[BLOCK], where=f"db_instances.json {BLOCK}", side="input")
    except model_rules.DeclarationError as exc:
        raise NodeRecordError(str(exc)) from None
    record = NodeRecord(server_id=model.server_id, store_server_id=model.store_server_id,
                        host_server_id=model.host_server_id, note=model.note)
    ids = [str(item.get("server_id") or "") for item in document.get("db_instances") or [] if isinstance(item, dict)]
    if record.server_id in ids:
        raise NodeRecordError(f"db_instances.json: {record.server_id!r} is the node's own id ({BLOCK}.server_id) and "
                              "also a record of db_instances - one id, one record.")
    for field in ("store_server_id", "host_server_id"):
        named = getattr(record, field)
        if named not in ids:
            raise NodeRecordError(f"db_instances.json: {BLOCK}.{field} {named!r} is no record of db_instances.")
    return record
