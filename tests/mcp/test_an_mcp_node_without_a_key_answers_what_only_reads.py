"""An MCP node without a valid registration certificate answers the tools that only read, and nothing that changes.

1.1.0 (1.425) wrote this for the dbabrain key; since 2.3 the node's registration certificate decides a tool marked
destructive (the operator, 2026-12-17: *a node not registered does not run them at all*) - for a local call and a
relayed one alike, on top of a relayed user's own rights. The key only links the node (``connect``).

The operator, 2026-11-25 (translated): *make MCP let a few tools be called without signing in*. In 1.0.0 the whole
server refused to start without a key. Now the line is the one the client already shows beside each tool:

* too tight is the old way - an agent pointed at a fresh install, or a directory reading what a server offers, got
  nothing at all, so ``serve`` starts with no key and a tool marked ``readOnlyHint`` answers;
* too loose would give the certificate's work away - a tool marked destructive (``run-sql`` among them: its check
  reads text, and the login's rights are what bound it) is refused before any of it runs, with the sentence that
  says how to register; with a certificate it runs as before, and a valid dbabrain key alone opens none of it;
* linking the node to dbabrain.dev's connector (``connect``) still needs the key up front.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import run_locally_as_an_admin

from answer_samples import command_answer
from run_sql_answer import run_select_answer

from dbabrain.lib import dbabrain_key as dk
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import secret_text, shared_objects
from dbabrain.mcp import cli
from dbabrain.mcp import server as S
from tests.lib.test_a_node_certificate_opens_the_premium_features import registered_node
from tests.lib.test_dbabrain_key import Signer

pytestmark = pytest.mark.real_key_gate

REPO = Path(__file__).resolve().parents[2]
PASSPHRASE = "a-throwaway-passphrase-for-this-test-only"


def _operations():
    catalogue = json.loads((REPO / "dbabrain/common/catalogue/emergency_operations.json").read_text(encoding="utf-8"))
    return M.operation_commands(catalogue)


@pytest.fixture
def node(tmp_path, monkeypatch):
    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, PASSPHRASE)
    data = tmp_path / "data"
    data.mkdir()
    node = S.Node(data_dir=data, config_path=None, settings=M.parse_mcp_tools(dict(M.DEFAULTS)),
                  reference=shared_objects.load(REPO / "data"), operations=_operations())
    run_locally_as_an_admin(node)
    return node


#: What read-store query answers for a SELECT that matched nothing (db.read_only_query.store_query).
STORE_ROWS = {"columns": ["n"], "rows": [], "row_count": 0, "truncated": False}
#: What read-store schema answers for one table (db.read_only_query.store_schema).
STORE_COLUMNS = {"table": "job_runs", "columns": [{"name": "log_id", "type": "integer"}]}


def ANSWERED(command):
    """What a command answers here: its least whole answer - each is held to its model before it is sent."""
    if command == "run-sql":
        # As lib.mcp_calls.command_call answers it for run-select.
        return run_select_answer({"server_id": "SRV-1", "sql_text": "select 1"})
    return command_answer(command)


@pytest.fixture
def ran(monkeypatch):
    """What reached the command or the store - nothing runs for real here."""
    calls = []
    monkeypatch.setattr(S, "_command_tool", lambda node, tool, request, *, admin: (calls.append(tool), (ANSWERED(tool), True))[1])
    monkeypatch.setattr(S, "_store_tool", lambda node, tool, arguments, **_k: (calls.append(tool), STORE_ROWS)[1])
    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    return calls


def _with_key(node, monkeypatch):
    signer = Signer()
    monkeypatch.setattr(dk, "SIGNING_PUBLIC_KEYS", signer.keys)
    from datetime import datetime, timezone

    secret_text.set_secret_text(node.data_dir, dk.KEY_REF, signer.token(issued=datetime.now(timezone.utc)),
                                key=PASSPHRASE)


def _registered(node, monkeypatch):
    from datetime import datetime, timezone

    registered_node(node.data_dir, monkeypatch, passphrase=PASSPHRASE, issued=datetime.now(timezone.utc))


def test_a_tool_needs_a_key_exactly_when_the_client_is_told_it_changes_something(node):
    tools = S.tool_list(node)
    assert tools, "the shipped settings offer tools"
    for tool in tools:
        assert tool["needs_key"] is (not tool["read_only"]), tool["name"]
    by_name = {tool["name"]: tool for tool in tools}
    assert not by_name["list-objects"]["needs_key"] and not by_name["read-store"]["needs_key"]
    assert by_name["run-select"]["needs_key"] and by_name["run-sql-write"]["needs_key"]
    assert by_name["run-cmd"]["needs_key"] and by_name["run-backup"]["needs_key"]


def test_without_a_certificate_a_tool_that_only_reads_answers(node, ran):
    answer = json.loads(S.call_tool(node, "list-objects", {"request": {"server_id": "SRV-1", "view": "databases"}}))
    assert answer["success"] is True
    assert json.loads(S.call_tool(node, "read-store", {"view": "query", "sql": "select 1"})) \
        == {M.UNTRUSTED_FIELD: M.UNTRUSTED_NOTE, **STORE_ROWS}
    assert ran == ["list-databases", "store-query"]


@pytest.mark.parametrize("tool,chosen", [("run-select", {}), ("run-sql-write", {}), ("run-cmd", {}),
                                         ("run-backup", {"operation": "start"})])
def test_without_a_certificate_a_tool_marked_destructive_is_refused_before_it_runs(node, ran, tool, chosen):
    answer = json.loads(S.call_tool(node, tool, {"request": {"server_id": "SRV-1", **chosen}}))
    assert answer["success"] is False
    assert "needs this node's registration certificate" in answer["error"]
    assert "dbabrain mcp register" in answer["error"]
    assert ran == []


def test_with_a_certificate_the_same_tool_runs(node, ran, monkeypatch):
    _registered(node, monkeypatch)
    answer = json.loads(S.call_tool(node, "run-select", {"request": {"server_id": "SRV-1", "sql_text": "select 1"}}))
    assert answer["success"] is True
    assert ran == ["run-sql"]


def test_the_certificate_is_asked_on_every_call_never_kept(node, ran, monkeypatch):
    # Until 2.3 the answer was kept for a minute: a certificate revoked mid-run still opened the tools that long.
    from dbabrain.db import node_certificate

    asked: list[str] = []
    answers = iter([True, False])
    monkeypatch.setattr(node_certificate, "gate_here", lambda feature, **_k: asked.append(feature) or type(
        "D", (), {"allowed": next(answers), "sentence": "revoked - `dbabrain mcp register`", "state": "revoked"})())
    call = {"request": {"server_id": "SRV-1", "sql_text": "select 1"}}

    first = json.loads(S.call_tool(node, "run-select", call))
    second = json.loads(S.call_tool(node, "run-select", call))

    assert first["success"] is True and second["success"] is False
    assert asked == ["mcp", "mcp"] and ran == ["run-sql"]


def test_a_valid_dbabrain_key_alone_runs_no_tool_marked_destructive(node, ran, monkeypatch):
    _with_key(node, monkeypatch)
    answer = json.loads(S.call_tool(node, "run-select", {"request": {"server_id": "SRV-1", "sql_text": "select 1"}}))
    assert answer["success"] is False and "registration certificate" in answer["error"]
    assert ran == []


def test_serve_starts_without_a_certificate_and_says_so_once(node, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_node", lambda home: node)
    started = []

    class _Server:
        def run(self, transport):
            started.append(transport)

    monkeypatch.setattr(S, "build_server", lambda _node: _Server())
    assert cli.main(["serve"]) == 0
    assert started == ["stdio"]
    said = capsys.readouterr()
    assert said.out == "", "a stdio server's stdout is the protocol's"
    assert "dbabrain mcp register" in said.err and "the tools that only read answer" in said.err


def test_call_on_a_node_without_a_certificate_reaches_the_tool_and_the_tool_decides(node, ran, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_node", lambda home: node)
    assert cli.main(["call", "list-objects", '{"request": {"server_id": "SRV-1", "view": "databases"}}']) == 0
    assert ran == ["list-databases"]
    capsys.readouterr()
    # Refused: the answer says why, and since ORD 535 P09 the exit says it too (1), so a script stops there.
    assert cli.main(["call", "run-select", '{"request": {"server_id": "SRV-1", "sql_text": "select 1"}}']) == 1
    assert "needs this node's registration certificate" in capsys.readouterr().out
    assert ran == ["list-databases"]


def test_mcp_tools_marks_each_tool_by_the_certificate_never_by_the_key(node, monkeypatch, capsys):
    # 2.7.0.30: until then each line said `needs key` / `no key` - the door the key stopped holding at 2.3, so a
    # reader renewed a key to get a tool back (agent E's note on dbabrain.dev's pages, 2026-12-21).
    monkeypatch.setattr(cli, "_node", lambda home: node)
    assert cli.main(["tools"]) == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line and not line[0].isspace()][:-1]
    by_name = {line.split()[0]: line for line in lines if line.split()[0] in M.TOOLS}
    assert by_name and not any("needs key" in line or "no key" in line for line in lines)
    assert "needs certificate" in by_name["run-select"] or "needs certificate" in by_name["run-sql-write"]
    assert "no certificate" in by_name["list-targets"]


def test_connect_still_needs_the_key_up_front(node, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_node", lambda home: node)
    import dbabrain.mcp.relay as relay

    monkeypatch.setattr(relay, "connect_node", lambda *a, **k: pytest.fail("connect ran without a key"))
    assert cli.main(["connect"]) == 3  # never had a key: said, and no success - it linked nothing (0 until 2.11)
    assert "dbabrain key-request" in capsys.readouterr().err


def test_read_store_takes_its_fields_flat_or_wrapped_as_every_other_tool(node, monkeypatch, capsys):
    """ORD 535 P09 (a first-install run): `mcp call read-store '{"request": {"view": "schema"}}'` - the form the
    help shows for every other tool - answered `got None`. Wrapped or flat, the store tool now reads the same view."""
    seen = []
    monkeypatch.setattr(S, "_store_tool", lambda node, tool, arguments, **_k: (seen.append((tool, arguments)), STORE_COLUMNS)[1])
    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    monkeypatch.setattr(cli, "_node", lambda home: node)
    assert cli.main(["call", "read-store", '{"request": {"view": "schema", "table": "job_runs"}}']) == 0
    assert cli.main(["call", "read-store", '{"view": "schema", "table": "job_runs"}']) == 0
    assert seen[0] == seen[1] and seen[0][0] == "store-schema" and seen[0][1]["table"] == "job_runs"
    assert '"success":false' not in capsys.readouterr().out.replace(" ", "")


def test_a_refused_store_call_exits_1(node, monkeypatch, capsys):
    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    monkeypatch.setattr(cli, "_node", lambda home: node)
    assert cli.main(["call", "read-store", '{"view": "no-such-view"}']) == 1
    assert '"success":false' in capsys.readouterr().out.replace(" ", "")
