"""Claude reaches dbabrain through MCP - every common.cli command and the store, on the CLI's own terms (0.38.0).

Why it matters: the operator, 2026-11-11 (translated): *let MCP run every common cli, SQL included, and
read the dbabrain store.* An MCP server hands a model the same power a person at the terminal has, so
what made the terminal safe must hold here unchanged, and each piece has a test:

* every command the reference describes is a tool - a new command cannot be forgotten;
* every command that takes something away is marked destructive, so the client asks first;
* a request is completed from a ``server_id``, and the password it was completed with never comes back;
* a secret value a command prints is taken out before the model reads it;
* an answer is capped, and says so; a switched-off tool refuses; the store is read, never written;
* ``data/mcp_tools.json`` states every field, and ``upgrade-config`` writes what a node lacks.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import run_locally_as_an_admin
from answer_samples import command_answer
from run_sql_answer import ROWS, run_sql_envelope

from dbabrain.lib import mcp_tools as M
from dbabrain.lib import shared_objects
from dbabrain.mcp import server as S

REPO = Path(__file__).resolve().parents[2]
SECRET = "S3cret-Value-42!"


def _reference():
    return shared_objects.load(REPO / "data")


def _operations():
    catalogue = json.loads((REPO / "dbabrain/common/catalogue/emergency_operations.json").read_text(encoding="utf-8"))
    return M.operation_commands(catalogue)


def _node(tmp_path, **settings):
    document = {**M.DEFAULTS, **settings}
    node = S.Node(data_dir=tmp_path, config_path=None, settings=M.parse_mcp_tools(document),
                  reference=_reference(), operations=_operations())
    node._secrets = {"SQL_PASSWORD": SECRET}
    run_locally_as_an_admin(node)
    return node


@pytest.fixture
def logged(monkeypatch):
    rows = []
    monkeypatch.setattr(S, "_log", lambda node, **row: rows.append(row))
    return rows


# --------------------------------------------------------------------------- #
# The tool list
# --------------------------------------------------------------------------- #
def test_every_command_the_reference_describes_is_offered_and_the_store_is_one_tool(tmp_path):
    node = _node(tmp_path)
    tools = {tool["name"]: tool for tool in S.tool_list(node)}
    entries = M.command_entries(_reference())
    # 0.39.0: a command that over MCP could only be refused - its purpose is a secret, or one it cannot
    # run without - is not offered (no secret enters through MCP); every other one is offered.
    commands = {name for name, entry in entries.items() if not M.takes_a_secret_only(name, entry)}
    # 1.3.0: a command another tool does the same as is not one of its own; ORD 516: due-check is run at the node.
    commands -= set(M.COVERED_TOOLS) | M.TERMINAL_TOOLS | M.NODE_ONLY_TOOLS | M.OFF_MCP_TOOLS | M.ENTRY_ONLY_OVER_MCP
    # ORD 516: one tool per object - a command is an operation of a tool (test_an_mcp_tool_another_does_is_not_offered).
    offered = {M.TOOLS[name].operations[value].command for name, tool in tools.items() for value in tool["operations"]}
    assert commands <= offered, sorted(commands - offered)
    assert set(tools) == set(M.TOOLS)
    assert {"run-select", "read-instance", "list-targets", "read-host", "read-store"} <= set(tools)
    assert tools["read-store"]["operations"] == ["schema", "query"]


def test_every_command_that_takes_something_away_is_marked_destructive(tmp_path):
    tools = {tool["name"]: tool for tool in S.tool_list(_node(tmp_path))}
    must = {name for name in _operations() if name in tools}
    # prune-backup-files only plans since 0.38.0 - its name is the one exception (1.435).
    must |= {name for name in tools if name.startswith(("delete-", "prune-", "kill-", "shrink-", "rotate-"))
             and name not in M.READ_ONLY_COMMANDS}
    must |= {name for name in ("run-cmd", "run-sqlcmd", "copy-backup-dir", "smb-delete") if name in tools}
    assert must, "the catalogue names no command - the check would pass on nothing"
    assert [name for name in sorted(must) if not tools[name]["destructive"]] == []
    assert all(not tools[name]["read_only"] for name in must)
    assert tools["list-objects"]["read_only"] and not tools["list-objects"]["destructive"]
    # That it changes something is the tool's destructive hint; that an emergency operation takes `confirm` and a
    # `reason` is said once, in the server's instructions (test_every_mcp_tool_says_what_it_alone_does.py).
    assert "`confirm`" in S.INSTRUCTIONS


def test_a_switched_off_tool_is_not_offered_and_refuses_when_called_anyway(tmp_path, logged):
    node = _node(tmp_path, disabled_tools=["run-cmd", "store-query"])
    names = {tool["name"] for tool in S.tool_list(node)}
    assert "run-cmd" not in names and "store-query" not in names and "run-select" in names
    answer = json.loads(S.call_tool(node, "run-cmd", {"request": {"server_id": "X"}}))
    assert answer["success"] is False and "switched off" in answer["error"]
    assert S.tool_list(_node(tmp_path, enabled=False)) == []


# --------------------------------------------------------------------------- #
# One call
# --------------------------------------------------------------------------- #
@pytest.fixture
def ran(monkeypatch):
    """The request each command was run with, and what it printed."""
    calls = []
    from dbabrain.lib.data_sources import request_fill

    def fill(command, request, *, data_dir=None, secrets=None):
        filled = dict(request)
        if request_fill.FILLS.get(command):
            filled["connection"] = {"host": "192.0.2.10", "username": "u", "password": SECRET}
        return filled

    def spawn(command, request, *, timeout_seconds=None, **_k):
        calls.append((command, request, timeout_seconds))
        if command == "run-sql":
            # run-sql's whole answer - run-select's is held to its model (2.7.0.25) - with the secret in its words.
            envelope = {**run_sql_envelope(request), "message": f"answered with {SECRET} in it", "request": request}
        else:
            # Its least whole answer (each is held to its model, 2.7.0.27), the secret in its words.
            envelope = {**command_answer(command), "message": f"answered with {SECRET} in it", "request": request}
        return SimpleNamespace(stdout=json.dumps(envelope), stderr="", returncode=0), ""

    monkeypatch.setattr(request_fill, "fill_request", fill)
    # These servers are in no inventory: the engine is stated as the connection is.
    monkeypatch.setattr("dbabrain.lib.mcp_calls.engine_of", lambda _request, **_k: "sqlserver")
    monkeypatch.setattr(S.common_cli, "spawn", spawn)
    return calls


def test_a_request_is_completed_from_its_server_id_and_run_through_transport(tmp_path, ran, logged):
    answer = json.loads(S.call_tool(_node(tmp_path), "run-select", {"request": {"server_id": "SRV", "sql_text": "SELECT 1"}}))
    [(command, request, timeout)] = ran
    assert command == "run-sql" and request["connection"]["password"] == SECRET
    # The node's limit, and the margin a SQL call has beyond its statement's (ORD 526).
    assert timeout == 600 + M.SQL_CALL_MARGIN_SECONDS
    assert answer["success"] is True and answer["data"]["rows"] == ROWS
    assert logged[0]["tool"] == "run-select" and logged[0]["server_id"] == "SRV" and logged[0]["ok"] is True


def test_no_secret_value_and_never_the_filled_request_reaches_the_model(tmp_path, ran, logged):
    text = S.call_tool(_node(tmp_path), "read-instance", {"request": {"view": "status", "server_id": "SRV"}})
    assert SECRET not in text and "***" in text
    assert '"request"' not in text, "the request a command ran holds the password it was completed with"


def test_an_answer_past_the_cap_is_cut_and_says_how_much_more_there_was(tmp_path, monkeypatch, logged):
    monkeypatch.setattr(S.common_cli, "spawn", lambda *_a, **_k: (SimpleNamespace(
        stdout=json.dumps({**command_answer("list-targets"), "message": "x" * 5000}), stderr="", returncode=0), ""))
    text = S.call_tool(_node(tmp_path, max_chars=1000), "list-targets", {"request": {}})
    assert len(text) < 1200 and "[cut: " in text and "max_chars" in text
    short = S.call_tool(_node(tmp_path, max_chars=100000), "list-targets", {"request": {}})
    assert "[cut: " not in short


def test_an_unknown_tool_or_a_request_that_is_not_an_object_is_an_answer_not_a_crash(tmp_path, logged):
    node = _node(tmp_path)
    assert "not an MCP tool" in json.loads(S.call_tool(node, "drop-everything", {"request": {}}))["error"]
    assert "an object" in json.loads(S.call_tool(node, "run-select", {"request": "SELECT 1"}))["error"]
    assert [row["ok"] for row in logged] == [False, False]


# --------------------------------------------------------------------------- #
# The store: read, never written
# --------------------------------------------------------------------------- #
@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "store.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE job_runs (log_id INTEGER, job_code TEXT)")
        conn.execute("CREATE TABLE web_users (name TEXT, password_hash TEXT)")
        conn.executemany("INSERT INTO job_runs VALUES (?, ?)", [(i, f"JOB{i}") for i in range(10)])

    class _Target:
        is_sqlite = True

        def connect(self):
            conn = sqlite3.connect(path)
            conn.row_factory = sqlite3.Row
            return conn

    from dbabrain.db import backend

    monkeypatch.setattr(backend.StoreTarget, "from_config", classmethod(lambda cls, _c, **_k: _Target()))
    monkeypatch.setattr(S.Node, "config", lambda self: object())
    return path


def test_the_store_is_read_capped_and_never_written(tmp_path, store, logged):
    node = _node(tmp_path, store_query_max_rows=3)
    answer = json.loads(S.call_tool(node, "read-store", {"view": "query", "max_rows": 50,
                                                        "sql": "SELECT job_code FROM job_runs ORDER BY log_id"}))
    assert answer["rows"] == [["JOB0"], ["JOB1"], ["JOB2"]] and answer["truncated"] is True
    refused = json.loads(S.call_tool(node, "read-store", {"view": "query", "sql": "DELETE FROM job_runs"}))
    assert refused["success"] is False and "ReadOnlyRefusal" in refused["error"]
    with sqlite3.connect(store) as conn:
        assert conn.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0] == 10


def test_a_blocked_table_is_neither_listed_nor_read(tmp_path, store, logged):
    node = _node(tmp_path)
    tables = json.loads(S.call_tool(node, "read-store", {"view": "schema"}))["tables"]
    assert "job_runs" in tables and "web_users" not in tables
    assert "not readable" in json.loads(S.call_tool(node, "read-store", {"view": "query",
                                                                        "sql": "SELECT * FROM web_users"}))["error"]


# --------------------------------------------------------------------------- #
# The settings file
# --------------------------------------------------------------------------- #
def test_every_field_is_stated_and_a_missing_or_unknown_one_is_refused_by_name():
    assert M.parse_mcp_tools(dict(M.DEFAULTS)).enabled is True
    with pytest.raises(M.McpToolsError, match="max_chars"):
        M.parse_mcp_tools({k: v for k, v in M.DEFAULTS.items() if k != "max_chars"})
    with pytest.raises(M.McpToolsError, match="unknown"):
        M.parse_mcp_tools({**M.DEFAULTS, "allow_everything": True})
    with pytest.raises(M.McpToolsError, match="1000 or more"):
        M.parse_mcp_tools({**M.DEFAULTS, "max_chars": 10})


def test_the_shipped_file_the_masters_file_and_the_example_state_every_field():
    for path in ("dbabrain/mcp/catalogue/mcp_tools.json", "data/mcp_tools.json", "data/mcp_tools.example.json"):
        if path == "data/mcp_tools.json" and not (REPO / path).is_file():
            continue  # the master's own file: a public checkout has only the example
        M.parse_mcp_tools(json.loads((REPO / path).read_text(encoding="utf-8")))


def test_upgrade_config_gives_a_node_the_file_and_fills_what_one_lacks(tmp_path):
    from dbabrain.common import config_upgrade

    assert config_upgrade._stated_mcp_tools(tmp_path, dry_run=False, before_write=lambda _p: None)["files"]
    M.parse_mcp_tools(json.loads((tmp_path / M.FILE_NAME).read_text(encoding="utf-8")))
    (tmp_path / M.FILE_NAME).write_text(json.dumps({"enabled": False}), encoding="utf-8")
    config_upgrade._stated_mcp_tools(tmp_path, dry_run=False, before_write=lambda _p: None)
    settings = M.parse_mcp_tools(json.loads((tmp_path / M.FILE_NAME).read_text(encoding="utf-8")))
    assert settings.enabled is False, "what a node states is left as it is"


# --------------------------------------------------------------------------- #
# The SDK's server
# --------------------------------------------------------------------------- #
def test_the_sdk_server_offers_each_tool_with_its_hints_and_only_its_own_parameters(tmp_path):
    pytest.importorskip("mcp.server")
    server = S.build_server(_node(tmp_path))
    tools = {tool.name: tool for tool in asyncio.run(server.list_tools())}
    assert tools["kill-session"].annotations.destructive_hint is True
    assert tools["list-objects"].annotations.read_only_hint is True
    assert set(tools["run-select"].input_schema["properties"]) == {"request"}
    assert set(tools["read-store"].input_schema["properties"]) == {"view", "table", "sql", "max_rows"}


# --------------------------------------------------------------------------- #
# Over HTTP - way 2's origin: nothing passes without the Worker's token
# --------------------------------------------------------------------------- #
def _asgi(app, path, headers=()):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app({"type": "http", "path": path, "method": "POST", "headers": list(headers)}, receive, send))
    return sent[0]["status"], b"".join(m.get("body", b"") for m in sent[1:])


def test_the_http_origin_answers_nothing_without_its_token_and_only_ok_to_a_health_check():
    reached = []

    async def inner(scope, receive, send):
        reached.append(scope["path"])
        await S._plain(send, 200, b"mcp")

    token = "t" * 40
    gate = S._BearerOnly(inner, token)
    assert _asgi(gate, "/mcp") == (401, b"unauthorized")
    assert _asgi(gate, "/mcp", [(b"authorization", b"Bearer " + b"x" * 40)]) == (401, b"unauthorized")
    assert _asgi(gate, "/healthz") == (200, b"ok")
    assert reached == [], "the server is never reached without the token"
    assert _asgi(gate, "/mcp", [(b"authorization", f"Bearer {token}".encode())]) == (200, b"mcp")


def test_the_http_origin_refuses_to_start_with_a_short_token(tmp_path):
    with pytest.raises(S.McpToolError, match=str(S.HTTP_TOKEN_MIN_CHARS)):
        S.http_app(_node(tmp_path), token="short")


# --------------------------------------------------------------------------- #
# A user's own node: frames over one outbound WebSocket, answered by the SDK's server in-process
# --------------------------------------------------------------------------- #
class _Socket:
    """A WebSocket as the node sees it: the Worker's frames in, the node's replies out."""

    def __init__(self, frames):
        self.frames, self.sent = list(frames), []
        # The frames that are answered (each relayed frame carries an id): the socket closes once every one is, not
        # after a fixed pause - 0.2 s lost tools/list's answer when the machine was busy (2.7.0.29).
        self.expected = {json.loads(frame).get("id") for frame in self.frames
                         if isinstance(frame, str) and frame.startswith("{")} - {None}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.frames:
            # The replies of the last frames go out first: wait for each, never longer than a test may take.
            deadline = asyncio.get_running_loop().time() + 10
            while (self.expected - {reply.get("id") for reply in self.sent}
                   and asyncio.get_running_loop().time() < deadline):
                await asyncio.sleep(0.05)
            raise StopAsyncIteration
        return self.frames.pop(0)

    async def send(self, text):
        self.sent.append(json.loads(text))


class _PassSigner:
    """dbabrain.dev's frame pass, signed here (connector/worker/src/key-token.ts signPass - ORD 535)."""

    def __init__(self):
        import base64
        import time

        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        from dbabrain.lib import dbabrain_key

        self._b64 = lambda data: base64.urlsafe_b64encode(data).rstrip(b"=").decode()
        self._time = time.time
        self.private = Ed25519PrivateKey.generate()
        x = self._b64(self.private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
        self.skid = dbabrain_key.skid_of(x)
        self.keys = {self.skid: x}

    def frame(self, rid, body, *, user="person@example.com", token="t"):
        from dbabrain.lib.frame_pass import sha256_hex

        text = json.dumps(body)
        now = int(self._time())
        # A 2.3 Worker signs the app that asked and the tunnel key it came with too: a node stores each request under
        # its key, so a pass without them is refused before any tool runs.
        payload = {"v": 1, "id": rid, "user": user, "account": user, "node": sha256_hex(token),
                   "body": sha256_hex(text), "iat": now, "exp": now + 120, "skid": self.skid,
                   "client_id": "client-of-the-test", "client_name": PASS_APP, "redirect_host": "claude.ai", "key_id": f"key-of-{user}",
                   "key_iat": now - 60, "key_exp": now + 3600, "node_id": RELAY_NODE_ID,
                   "request_id": relay_request_of(rid), "server": "https://relay.example"}
        head = "dbbf1." + self._b64(json.dumps(payload).encode())
        signed = f"{head}.{self._b64(self.private.sign(head.encode()))}"
        return json.dumps({"id": rid, "headers": {"x-dbabrain-user": user}, "body": text, "pass": signed})


def relay_request_of(rid: str) -> str:
    """dbabrain.dev's DBB_REQUESTS.request_id the test's Worker signs into frame ``rid``'s pass (oracle/0005)."""
    return str(uuid.uuid5(uuid.NAMESPACE_OID, f"dbabrain.dev request {rid}"))


PASS_APP = "claude.ai"
PASSES = _PassSigner()
RELAY_NODE_ID = "33333333-3333-4333-8333-333333333333"


def _serve(node, monkeypatch, socket_or_connect, *, account="person@example.com", term=1209600):
    """``relay.serve`` as a registered node runs it: its node_id and its registration holding are the test's word (the
    relay's own tests hold both), and dbabrain.dev has stated ``account``'s key term - a key is held to it."""
    from dbabrain.mcp import relay

    monkeypatch.setattr(relay, "node_id_of", lambda _node: RELAY_NODE_ID)
    monkeypatch.setattr(relay, "registration_why", lambda _node, **_k: "")
    monkeypatch.setattr(relay, "stored_account", lambda _node: account)
    monkeypatch.setattr(relay, "bound_keys", lambda _node, *, public_keys=None: public_keys)
    node.users().accounts_answered([{"account": account, "tunnel_key_seconds": term}])
    connect = socket_or_connect if callable(socket_or_connect) else (lambda *_a, **_k: socket_or_connect)
    asyncio.run(relay.serve(node, server="https://relay.example", token="t", connect=connect, once=True,
                            public_keys=PASSES.keys, accounts_of=list, accounts_answered=lambda _terms: None))


def _relayed_node(tmp_path, account="person@example.com"):
    """A node whose store ties ``account`` to an admin - since 2.3 a relayed frame runs as the user its email is tied
    to, and an admin reaches every tool."""
    from dbabrain.db import mcp_requests
    from dbabrain.db.store import DbaBrainStore
    from dbabrain.mcp import users

    node = _node(tmp_path)
    # This node is reached only through the relay: no local caller in its store, so mcp_tools.json names none.
    settings_file = tmp_path / M.FILE_NAME
    settings_file.write_text(json.dumps({**json.loads(settings_file.read_text(encoding="utf-8")),
                                         "local_user_id": None}), encoding="utf-8")
    store = DbaBrainStore(tmp_path / "store.sqlite")
    node._users = users.NodeUsers(node, store_=store)
    admin = {"user_id": "person", "level": node._users.levels().admin_level, "roles": [], "grants": [],
             "allowed_apps": [PASS_APP], "tunnel_key_seconds": None, "active": True, "added_by": "person",
             "note": "the linked account of the test"}
    mcp_requests.user_upsert_tied(store, admin, account, by="test")
    return node


def _frame(rid, body, user="person@example.com"):
    return PASSES.frame(rid, body, user=user)


def test_a_node_answers_each_frame_with_the_sdks_own_server_and_says_who_asked(tmp_path, logged, monkeypatch):
    pytest.importorskip("mcp.server")
    from dbabrain.mcp import relay

    # read-store opens the node's config.json before its read-only check; in the operator's checkout
    # that was the operator's own file in the working directory, and a public checkout has none.
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.json").write_bytes((REPO / "config.example.json").read_bytes())
    monkeypatch.chdir(home)

    socket = _Socket([
        _frame("a", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}),
        _frame("b", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        _frame("c", {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                     "params": {"name": "read-store", "arguments": {"view": "query", "sql": "DELETE FROM job_runs"}}}),
        json.dumps({"type": "ping"})])
    node = _relayed_node(tmp_path)
    _serve(node, monkeypatch, socket)
    replies = {reply.get("id"): reply for reply in socket.sent if reply.get("type") != "accounts"}
    assert {"a", "b", "c", None} <= set(replies), socket.sent
    assert replies["a"]["status"] == 200 and '"serverInfo"' in replies["a"]["body"]
    assert len(json.loads(replies["b"]["body"])["result"]["tools"]) == len(M.TOOLS)
    assert "ReadOnlyRefusal" in replies["c"]["body"]
    assert {"type": "pong"} in socket.sent
    assert logged[-1]["tool"] == "read-store" and logged[-1]["command"] == "store-query"
    assert logged[-1]["user_id"] == "person", "the call ran as the user the asking email is tied to"
    with node.users().store().connect() as conn:
        stored = [dict(row) for row in conn.execute("SELECT user_id, account, via, tool_sent, key_id FROM mcp_requests")]
    assert stored == [{"user_id": "person", "account": "person@example.com", "via": "relay", "tool_sent": "read-store",
                       "key_id": "key-of-person@example.com"}], "every relayed request is stored, under its key"


def test_both_ids_of_a_relayed_call_are_kept_on_both_sides(tmp_path, logged, monkeypatch):
    """The operator, 2026-12-17: *store both ids in both places*. The node's row holds dbabrain.dev's request id as its
    verified pass names it, and the node's answer frame names the node's own request id back - beside the MCP answer,
    never inside it; a frame that made no request row names none."""
    pytest.importorskip("mcp.server")
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.json").write_bytes((REPO / "config.example.json").read_bytes())
    monkeypatch.chdir(home)
    socket = _Socket([
        _frame("listed", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
        _frame("called", {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                          "params": {"name": "read-store", "arguments": {"view": "schema"}}})])
    node = _relayed_node(tmp_path)

    _serve(node, monkeypatch, socket)

    replies = {reply.get("id"): reply for reply in socket.sent if reply.get("type") != "accounts"}
    with node.users().store().connect() as conn:
        stored = [dict(row) for row in conn.execute("SELECT request_id, frame_id, relay_request_id FROM mcp_requests")]
    assert stored == [{"request_id": stored[0]["request_id"], "frame_id": "called",
                       "relay_request_id": relay_request_of("called")}], "dbabrain.dev's id, as its pass signed it"
    assert replies["called"]["node_request_id"] == stored[0]["request_id"], "the node's own id goes back with the answer"
    assert replies["listed"]["node_request_id"] is None, "tools/list made no request row"
    assert "node_request_id" not in replies["called"]["body"], "the app never reads it"


def test_a_local_call_has_no_dbabrain_dev_request_id(tmp_path):
    """A call over stdio came through no dbabrain.dev request: its row's relay_request_id and frame_id are NULL."""
    from dbabrain.db import mcp_requests
    from dbabrain.db.store import DbaBrainStore

    store = DbaBrainStore(tmp_path / "store.sqlite")
    admin = {"user_id": "person", "level": 100, "roles": [], "grants": [], "allowed_apps": [PASS_APP],
             "tunnel_key_seconds": None, "active": True, "added_by": "person", "note": "the machine's admin"}
    mcp_requests.user_upsert_tied(store, admin, "person@example.com", by="test")
    request_id = mcp_requests.request_received(store, user_id="person", account="person@example.com", via="local",
                                               security_level="account", tool_sent="read-store", request_json={})
    with store.connect() as conn:
        row = dict(conn.execute("SELECT frame_id, relay_request_id FROM mcp_requests WHERE request_id = ?",
                                (request_id,)).fetchone())
    assert row == {"frame_id": None, "relay_request_id": None}


def test_a_refused_node_token_stops_the_node_with_the_sentence_that_says_so(tmp_path, monkeypatch):
    pytest.importorskip("mcp.server")
    from dbabrain.mcp import relay

    class _Refused(Exception):
        response = SimpleNamespace(status_code=401)

    def connect(*_a, **_k):
        raise _Refused("HTTP 401")

    with pytest.raises(relay.TokenRefused, match="unlinked"):
        _serve(_relayed_node(tmp_path), monkeypatch, connect)


def _refused_with(status: int, body: bytes):
    """The handshake's answer as the websockets client raises it: ``exc.response`` with its status and its body."""

    class _Refused(Exception):
        response = SimpleNamespace(status_code=status, body=body)

    def connect(*_a, **_k):
        raise _Refused(f"server rejected WebSocket connection: HTTP {status}")

    return connect


@pytest.mark.parametrize("status, why", [
    (409, b"node 2d1d608e-62b5-4fd2-8847-a189ff450018's certificate c-1 was revoked - register it again "
          b"(`dbabrain mcp register`)"),
    (409, b"this node token and node_id are not the account's current node"),
    (403, b"this node_id is not registered - run `dbabrain mcp register`"),
], ids=["409 revoked", "409 not current", "403 not registered"])
def test_a_refused_registration_at_connect_ends_the_relay_with_dbabrain_devs_own_why(tmp_path, monkeypatch, status,
                                                                                      why):
    """2026-12-18: a 409 was tried again every minute for ever, each try a request row on dbabrain.dev, though none
    could pass before the node held another certificate; a 403 set the token aside, which a new registration never
    cleared. Both end the relay once, saying what dbabrain.dev said and what to do."""
    pytest.importorskip("mcp.server")
    from dbabrain.mcp import relay

    with pytest.raises(relay.RegistrationRefused) as refused:
        _serve(_relayed_node(tmp_path), monkeypatch, _refused_with(status, why))

    said = str(refused.value)
    assert f"({status})" in said and why.decode()[:40] in said
    assert "dbabrain mcp register" in said
    assert not isinstance(refused.value, relay.TokenRefused), "the token is not what was refused"


def test_a_registry_dbabrain_dev_could_not_read_is_tried_again_not_taken_for_a_refusal(tmp_path, monkeypatch, capsys):
    pytest.importorskip("mcp.server")

    _serve(_relayed_node(tmp_path), monkeypatch, _refused_with(503, b"the registry could not be read"))

    assert "again in 1 s" in capsys.readouterr().err


class _EndsAtOnce:
    """A socket the Worker accepts and closes at once - a node replaced by another relay of its node_id, a 4003."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        raise StopAsyncIteration

    async def send(self, _text):
        return None


def _serve_until_refused(tmp_path, monkeypatch, ends: int) -> list[float]:
    """``serve`` as a service runs it (not ``once``): ``ends`` connections that close at once, then a 401 - the waits
    between them, each of which a word to stop would end at once."""
    from dbabrain.mcp import relay

    tries = iter([*([_EndsAtOnce()] * ends)])

    def connect(*_a, **_k):
        try:
            return next(tries)
        except StopIteration:
            return _refused_with(401, b"unknown node token")()

    waits: list[float] = []

    async def until_set(event, seconds) -> bool:
        waits.append(seconds)
        await asyncio.sleep(0)
        return event.is_set()

    monkeypatch.setattr(relay, "_until_set", until_set)
    node = _relayed_node(tmp_path)
    monkeypatch.setattr(relay, "node_id_of", lambda _node: RELAY_NODE_ID)
    monkeypatch.setattr(relay, "registration_why", lambda _node, **_k: "")
    monkeypatch.setattr(relay, "stored_account", lambda _node: "person@example.com")
    monkeypatch.setattr(relay, "bound_keys", lambda _node, *, public_keys=None: public_keys)
    node.users().accounts_answered([{"account": "person@example.com", "tunnel_key_seconds": 1209600}])
    with pytest.raises(relay.TokenRefused):
        asyncio.run(relay.serve(node, server="https://relay.example", token="t", connect=connect, state_every=999.0,
                                public_keys=PASSES.keys, accounts_of=list, accounts_answered=lambda _terms: None))
    return waits


def test_connections_that_end_at_once_wait_longer_each_time_never_a_loop(tmp_path, monkeypatch):
    """Until 2.3 an accepted socket set the wait back to 1 s: two relays of one node replacing each other, or a 4003
    right after each accept, tried again every second for ever."""
    pytest.importorskip("mcp.server")

    assert _serve_until_refused(tmp_path, monkeypatch, ends=7) == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0]


def test_a_connection_that_stayed_open_starts_the_wait_from_one_second_again(tmp_path, monkeypatch):
    pytest.importorskip("mcp.server")
    from dbabrain.mcp import relay

    monkeypatch.setattr(relay, "BACKOFF_KEPT_SECONDS", 0.0)

    assert _serve_until_refused(tmp_path, monkeypatch, ends=3) == [1.0, 1.0, 1.0]


def test_a_node_links_only_with_its_key_and_never_by_a_device_sign_in():
    # 2.3 (the operator, 2026-12-17: no fallback): the 0.38 device sign-in a service without /node/link/key fell back to
    # is gone - such a service links nothing, and says so.
    from dbabrain.mcp import relay

    assert not hasattr(relay, "link") and not hasattr(relay, "NoKeyRoute")


def test_the_socket_url_is_the_connectors_own_over_tls():
    from dbabrain.mcp import relay

    assert relay.socket_url("https://mcp.dbabrain.dev") == "wss://mcp.dbabrain.dev/node/connect"


# --------------------------------------------------------------------------- #
# The directory's review rules (claude.com/docs/connectors/building/review-criteria)
# --------------------------------------------------------------------------- #
def test_every_tool_says_it_reads_or_it_changes_never_neither_nor_both(tmp_path):
    tools = S.tool_list(_node(tmp_path))
    assert [t["name"] for t in tools if t["read_only"] == t["destructive"]] == []


def test_no_description_tells_claude_how_to_behave(tmp_path):
    for tool in S.tool_list(_node(tmp_path)):
        text = tool["description"].lower()
        assert "ask the person" not in text and "you must" not in text and "always call" not in text, tool["name"]
    assert "ask the person" not in S.INSTRUCTIONS.lower()


def test_run_sql_says_whose_rights_it_runs_with_and_run_sql_write_is_its_other_half(tmp_path, ran, logged):
    """The operator, 2026-11-23: run-sql is not read-only - it runs with the rights of the stored login."""
    tools = {t["name"]: t for t in S.tool_list(_node(tmp_path))}
    assert tools["run-select"]["destructive"] and not tools["run-select"]["read_only"] and tools[M.SQL_WRITE_TOOL]["destructive"]
    assert "rights of the login this node stores" in tools["run-select"]["description"]
    assert "DML and DDL" in tools["run-select"]["description"] and "Read-only" not in tools["run-select"]["description"]
    assert "reads only" not in S.INSTRUCTIONS
    assert "learn.microsoft.com" in tools["run-select"]["description"] and "postgresql.org" in tools["run-select"]["description"]
    node = _node(tmp_path)
    # run-select refuses `commit` by name (ORD 526) - stated false too since 2.7.0.25: its model declares none.
    for commit in (True, False):
        refused = json.loads(S.call_tool(node, "run-select", {"request": {"server_id": "SRV", "sql_text": "SELECT 1",
                                                                          "commit": commit}}))
        assert refused["success"] is False and "run-sql-write" in refused["error"] and ran == []
    S.call_tool(node, "run-select", {"request": {"server_id": "SRV", "sql_text": "SELECT 1"}})
    S.call_tool(node, M.SQL_WRITE_TOOL, {"request": {"server_id": "SRV", "sql_text": "UPDATE t SET a = 1",
                                                     "commit": True}})
    (read_cmd, read_req, _), (write_cmd, write_req, _) = ran
    assert read_cmd == write_cmd == "run-sql"
    assert "commit" not in read_req and read_req["sql_text"] == "SELECT 1"
    assert write_req["commit"] is True and write_req["sql_text"] == "UPDATE t SET a = 1"


def test_the_read_only_run_sql_refuses_a_write_and_a_file_before_anything_runs(tmp_path, ran, logged):
    node = _node(tmp_path)
    for request, words in (({"server_id": "SRV", "sql_text": "DROP TABLE orders"}, "DROP"),
                           ({"server_id": "SRV", "sql_file": "q.sql"}, "sql_text")):
        answer = json.loads(S.call_tool(node, "run-select", {"request": request}))
        assert answer["success"] is False and words in answer["error"]
    assert ran == []

# --------------------------------------------------------------------------- #
# Who asked - the account a call is recorded with (0.38.0, 1.343)
# --------------------------------------------------------------------------- #
# The operator asked on 2026-11-12 whether the connector kept who used it. Every call was a row, and
# the row had a place for the account - but nothing held that place to be filled: the tests above
# replace `_log`, and the 124 rows on the public demo all had it empty (they were this project's own
# checks, sent straight to the origin). These hold the three steps it takes to get there.
def test_the_http_origin_takes_who_asked_from_the_worker_and_only_behind_its_token():
    seen = []

    async def inner(scope, receive, send):
        seen.append(S.ASKED_BY.get())
        await S._plain(send, 200, b"mcp")

    token = "t" * 40
    gate = S._BearerOnly(inner, token)
    bearer = (b"authorization", f"Bearer {token}".encode())

    assert _asgi(gate, "/mcp", [bearer, (b"x-dbabrain-user", b"person@example.com")])[0] == 200
    assert _asgi(gate, "/mcp", [bearer])[0] == 200
    assert _asgi(gate, "/mcp", [bearer, (b"x-dbabrain-user", b"p" * 500)])[0] == 200
    assert seen == ["person@example.com", "", "p" * 200], "stated, absent, and cut to a length a row can hold"

    assert _asgi(gate, "/mcp", [(b"x-dbabrain-user", b"forged@example.com")])[0] == 401
    assert len(seen) == 3, "a caller named without the token never reaches the server"
    assert S.ASKED_BY.get() == "", "and the name does not outlive its request"


def test_a_recorded_call_carries_the_account_that_asked(tmp_path, monkeypatch):
    from dbabrain.db import store as store_module

    rows = []

    class _Store:
        def insert_job_run(self, run):
            rows.append(run)

    monkeypatch.setattr(store_module.DbaBrainStore, "from_config", classmethod(lambda cls, config: _Store()))
    monkeypatch.setattr(S.Node, "config", lambda self: None)
    node = _node(tmp_path)

    asked = S.ASKED_BY.set("person@example.com")
    try:
        S._log(node, tool="run-select", server_id="SRV", ok=True, started_at="2026-11-12T00:00:00Z", duration_ms=12, text="")
    finally:
        S.ASKED_BY.reset(asked)
    S._log(node, tool="list-targets", server_id="", ok=False, started_at="2026-11-12T00:00:01Z", duration_ms=1,
           text="refused: " + SECRET)

    by_hand, local = rows
    assert (by_hand.job_code, by_hand.status) == ("mcp.run-select", "DONE")
    assert by_hand.metadata["asked_by"] == "person@example.com" and by_hand.metadata["server_id"] == "SRV"
    assert local.metadata["asked_by"] == "", "a call from this machine's own Claude has no account to name"
    assert (local.status, local.level) == ("ERROR", "error") and local.error_text.startswith("refused")
    # ORD 516: `command` names which operation of the tool ran - a command name, never what the request held.
    assert set(by_hand.metadata) == {"tool", "command", "server_id", "ok", "user", "via", "asked_by"},         "what was asked is never in the row"


def test_a_call_through_a_node_is_recorded_with_the_account_the_worker_named(tmp_path, monkeypatch):
    pytest.importorskip("mcp.server")
    from dbabrain.mcp import relay

    recorded = []
    monkeypatch.setattr(S, "_log", lambda node, **row: recorded.append((row["tool"], S.ASKED_BY.get())))
    socket = _Socket([
        _frame("a", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
               user="owner@example.com"),
        _frame("b", {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                     "params": {"name": "read-store", "arguments": {"view": "query", "sql": "DELETE FROM job_runs"}}},
               user="owner@example.com")])

    _serve(_relayed_node(tmp_path, account="owner@example.com"), monkeypatch, socket, account="owner@example.com")

    assert recorded == [("read-store", "owner@example.com")]
    assert S.ASKED_BY.get() == ""


def test_the_account_a_node_was_linked_for_is_not_taken_out_as_a_secret():
    """ORD 535 P14 (2026-12-15): the node's account (an email) was a ref of the secret file beside its token, so it was
    taken out of every answer as a secret value and `read-store` gave `"asked_by": "***"` for each call that account
    made. Since 2.3 both live in the node's row of the store, not the secret file the Redactor is made from - so no ref
    is let through by name any more, and a value of the file is still taken out wherever it appears."""
    from dbabrain.lib import redaction
    from dbabrain.lib.redaction import Redactor

    assert not hasattr(redaction, "NOT_SECRET_REFS")
    redact = Redactor({"PROD_DB_PASSWORD": "pw-0123456789"})
    said = redact('{"asked_by": "owner@example.com", "password": "pw-0123456789"}')
    assert '"asked_by": "owner@example.com"' in said and "pw-0123456789" not in said


@pytest.mark.parametrize("name", ["run-cmdd", "restart_host"])
def test_a_switched_off_name_that_is_no_tool_is_said_by_name(name):
    """`run-cmdd` in the file leaves run-cmd offered. Until 2.9 `mcp tools` listed it among the switched-off ones."""
    settings = M.parse_mcp_tools({**M.DEFAULTS, "disabled_tools": ["run-cmd", name]})

    assert settings.switching_off_nothing() == [name]
    assert not settings.offers("run-cmd")


def test_every_name_a_tool_goes_by_switches_something_off():
    names = {name for tool, spec in M.TOOLS.items()
             for name in (tool, *(n for op in spec.operations.values() for n in M.operations_named_by(op)))}

    assert M.parse_mcp_tools({**M.DEFAULTS, "disabled_tools": sorted(names)}).switching_off_nothing() == []
