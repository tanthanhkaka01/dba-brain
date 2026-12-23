"""What the assistant's tests share since 2.7.0.75: a node whose people are MCP users, as its files and its store hold
them - ``data/mcp_tools.json``, ``data/db_instances.json``, and the users, roles and ties written by the store's own
functions. Nothing of the decision is stood in for: a test that passes here passes the check a call over MCP passes.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dbabrain.db import mcp_requests as R
from dbabrain.db.node_users import UsersOfNode
from dbabrain.db.store import DbaBrainStore
from dbabrain.lib import mcp_tools as M
from dbabrain.telegram import ai_tools as T
from dbabrain.telegram.ai_asker import Asker, NodeFacts

#: The shipped MCP settings - a node states its own (2.3: none is refused, never read from the shipped file).
SHIPPED_MCP = Path(M.__file__).resolve().parents[1] / "mcp" / "catalogue" / M.FILE_NAME
#: The admin every set has, and who the command line runs as.
ADMIN = "boss"

#: Two SQL Servers, a PostgreSQL, the node's own host and its store - and the node's own record.
INVENTORY = {
    "db_instances": [
        {"server_id": server_id, "db_type": db_type, "platform": platform, "environment": "prod", "site": "ACME",
         "ip": f"192.0.2.{index + 10}", "active": True}
        for index, (server_id, db_type, platform) in enumerate((
            ("SQL-A", "sqlserver", "windows"), ("SQL-B", "sqlserver", "windows"), ("PG-A", "postgresql", "linux"),
            ("NODE-HOST", "host", "linux"), ("STORE", "postgresql", "linux")))
    ],
    "dbabrain_node": {"server_id": "0", "store_server_id": "STORE", "host_server_id": "NODE-HOST",
                      "note": "the node of these tests"},
}


def grant(tools: list[str], *server_ids: str) -> dict[str, Any]:
    return {"servers": {"server_id": list(server_ids)}, "tools": tools}


def person(user_id: str, level: int, *grants: dict[str, Any], active: bool = True) -> dict[str, Any]:
    """A user as ``dbabrain mcp user-set`` takes one. ``allowed_apps`` names claude.ai alone: the assistant is not in it."""
    return {"user_id": user_id, "level": level, "roles": [], "grants": list(grants), "allowed_apps": ["claude.ai"],
            "tunnel_key_seconds": None, "active": active, "added_by": ADMIN, "note": f"{user_id} of the tests"}


def state_users(data: Path, store: Any, *people: dict[str, Any], local_user_id: str | None = ADMIN,
                mcp_changes: dict[str, Any] | None = None, untied: tuple[str, ...] = ()) -> DbaBrainStore:
    """The node's MCP settings, inventory and users: :data:`ADMIN` and ``people``, each tied to an email but ``untied``."""
    data.mkdir(parents=True, exist_ok=True)
    settings = json.loads(SHIPPED_MCP.read_text(encoding="utf-8"))
    settings.update({"local_user_id": local_user_id, **(mcp_changes or {})})
    (data / M.FILE_NAME).write_text(json.dumps(settings), encoding="utf-8")
    (data / "db_instances.json").write_text(json.dumps(INVENTORY), encoding="utf-8")
    store = store if isinstance(store, DbaBrainStore) else DbaBrainStore(str(store))
    store.initialize()
    R.user_upsert_tied(store, person(ADMIN, 100), f"{ADMIN}@example.org", by="test")
    for one in people:
        R.user_upsert(store, one, by="test")
        if one["user_id"] not in untied:
            R.tie_account(store, one["user_id"], f"{one['user_id']}@example.org", by="test",
                          now=datetime.now(timezone.utc) - timedelta(days=2))
    return store


def asker_named(data: Path, store: DbaBrainStore, mcp_user_id: str | None, *, asker_id: str = "100",
                tools: T.McpReadTools | None = None) -> Asker:
    tools = tools or T.mcp_read_tools(data)
    return Asker(users=UsersOfNode(NodeFacts(data, tools.reference, tools.operations), store_=store), asker_id=asker_id,
                 who="Op", named_in=f"the users[] entry of telegram_user_id {asker_id} in data/ai_assist.json",
                 mcp_user_id=mcp_user_id)


def rows(store: DbaBrainStore) -> list[dict[str, Any]]:
    """The ``mcp_requests`` rows, oldest first."""
    with store.connect() as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM mcp_requests ORDER BY received_at, rowid").fetchall()]
