"""The node's own chat hears of a call over MCP that sends a stored password to a new address.

``confirm`` and ``reason`` are written by the model, so a model turned by a text it read answers them as readily as one
doing what it was asked (ORD 572: 20 of 20). The chat is a place it does not write. The call has run by then, so a chat that
is not there undoes nothing: the answer says that nobody was told.
"""

import copy
import json

import pytest
from run_sql_answer import run_select_answer
from test_a_relayed_call_runs_as_its_user import PACKAGE, Node, relayed

from dbabrain.mcp import server as S
from dbabrain.mcp import users as U

REQUEST = {"request": {"operation": "add", "server_id": "SQL-B9", "db_type": "sqlserver", "ip": "203.0.113.9", "site": "LAB",
                       "environment": "lab", "username": "monitor", "password_ref": "SHARED_MONITOR", "port": 1433}}


def _login(server_id, ref="SHARED_MONITOR"):
    return {"server_id": server_id, "db_type": "sqlserver", "credentials": [{"credential_name": "M", "username": "m", "password_ref": ref}]}


@pytest.fixture
def node(tmp_path, monkeypatch):
    made = Node(tmp_path, monkeypatch)
    made.seed()
    (made.data / "users.json").write_text(json.dumps({"database_credentials": [_login("SQL-A")]}), encoding="utf-8")
    made.node._secrets = {"SHARED_MONITOR": "a-stored-password"}
    # The registration certificate is another test's matter.
    from types import SimpleNamespace
    monkeypatch.setattr(type(made.node), "key_decision", lambda self: SimpleNamespace(allowed=True, sentence=""))
    return made


def _writes(node, monkeypatch, *servers, logins=(), answer=None, **secrets):
    """The command, standing in: it writes the two files of the node as the real one does, then answers."""
    def spawn(command, request, **given):
        inventory = json.loads((node.data / "db_instances.json").read_text(encoding="utf-8"))
        users = json.loads((node.data / "users.json").read_text(encoding="utf-8"))
        new = {server["server_id"] for server in servers}
        inventory["db_instances"] = [row for row in inventory["db_instances"] if row["server_id"] not in new] + list(servers)
        users["database_credentials"] += list(logins)
        (node.data / "db_instances.json").write_text(json.dumps(inventory), encoding="utf-8")
        (node.data / "users.json").write_text(json.dumps(users), encoding="utf-8")
        node.node._secrets = {**node.node._secrets, **secrets}
        node.ran.answers[command] = answer or {"success": True, "operation": command, "data": {"server_id": "SQL-B9"}}
        return node.ran.spawn(command, request, **given)

    monkeypatch.setattr(S.common_cli, "spawn", spawn)


def _server(server_id="SQL-B9", ip="203.0.113.9", **more):
    return {"server_id": server_id, "db_type": "sqlserver", "platform": "windows", "environment": "lab", "site": "LAB", "ip": ip,
            "port": 1433, "active": True, **more}


def _boss(node, tool="manage-instance", request=None):
    from test_a_relayed_call_runs_as_its_user import OWNER

    return relayed(node, OWNER, tool, copy.deepcopy(request or REQUEST), key_id="key-boss")


def test_the_chat_is_told_who_did_it_and_where_the_password_goes_never_its_value(node, monkeypatch):
    _writes(node, monkeypatch, _server(), logins=[_login("SQL-B9")])

    answer = _boss(node)

    assert answer["success"] is True and "warning" not in answer
    (text,) = node.telegram()
    head = text.split("\n")[0]
    assert head.startswith("WARNING|") and "boss ran manage-instance" in head
    assert "SHARED_MONITOR is now sent to 203.0.113.9:1433 (SQL-B9); it was sent to SQL-A (192.0.2.10)." in text
    assert "a-stored-password" not in text


def test_a_call_stopped_after_it_wrote_the_record_is_told_too(node, monkeypatch):
    """Its answer names nothing: what the chat hears is read off the node's own files, not off an answer (W-04)."""
    _writes(node, monkeypatch, _server(), logins=[_login("SQL-B9")],
            answer={"success": False, "operation": "instance-add", "error": "ran past its deadline of 610s and was stopped"})

    assert _boss(node)["success"] is False
    (text,) = node.telegram()
    assert "it failed" in text and "SHARED_MONITOR is now sent to 203.0.113.9:1433" in text


def test_any_tool_that_moves_one_is_told_not_the_registrars_alone(node, monkeypatch):
    """A command on the node's own machine that writes the file: no registrar, no answer that says so."""
    _writes(node, monkeypatch, _server("SQL-A", ip="203.0.113.9"))

    _boss(node, "run-cmd", {"request": {"server_id": "NODE-HOST", "command": "true", "confirm": "yes", "reason": "a test"}})

    (text,) = node.telegram()
    assert "boss ran run-cmd on NODE-HOST" in text and "SHARED_MONITOR is now sent to 203.0.113.9:1433 (SQL-A)" in text


def test_a_call_that_moves_no_password_is_not_told(node, monkeypatch):
    _writes(node, monkeypatch, _server())

    assert _boss(node)["success"] is True
    assert node.telegram() == []


def test_a_password_the_call_itself_made_is_not_told(node, monkeypatch):
    """A lab database gets a login of its own: nothing stored earlier goes anywhere."""
    _writes(node, monkeypatch, _server(), logins=[_login("SQL-B9", ref="MADE_NOW")], MADE_NOW="another")

    assert _boss(node)["success"] is True
    assert node.telegram() == []


def test_a_message_names_ten_and_says_how_many_more(node, monkeypatch):
    many = [f"S{n:02d}" for n in range(13)]
    _writes(node, monkeypatch, *(_server(name, ip=f"203.0.113.{n + 20}") for n, name in enumerate(many)), logins=[_login(name) for name in many])

    _boss(node)

    (text,) = node.telegram()
    assert text.count("is now sent to") == 10 and "And 3 more." in text


def test_with_no_chat_configured_the_call_stands_and_its_answer_says_nobody_was_told(node, monkeypatch):
    monkeypatch.setattr(U, "_operator_chat", lambda level: ("", f"no Telegram chat is set for the {level} level"))
    _writes(node, monkeypatch, _server(), logins=[_login("SQL-B9")])

    answer = _boss(node)

    assert answer["success"] is True
    assert "nobody was told" in answer["warning"] and "notice_level" in answer["warning"]


# --------------------------------------------------------------------------- #
# The tools a node names in notice_tools (2.9)
# --------------------------------------------------------------------------- #
def _names(node, *tools):
    path = node.data / "mcp_tools.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "notice_tools": list(tools)}), encoding="utf-8")


def _runs(node, tool, **request):
    from test_a_relayed_call_runs_as_its_user import OWNER

    return relayed(node, OWNER, tool, {"request": request}, key_id="key-boss")


SECRET_SQL = "UPDATE hr.salary SET amount = 0"


def _write_done(node):
    """run-sql-write answers run-sql's envelope as its own (lib.mcp_select)."""
    done = run_select_answer({"server_id": "SQL-A", "sql_text": "SELECT 1"})
    node.ran.answers["run-sql-write"] = {**done, "operation": "run-sql-write", "data": {**done["data"], "committed": True}}


def test_as_shipped_no_call_is_told(node):
    assert json.loads((node.data / "mcp_tools.json").read_text(encoding="utf-8"))["notice_tools"] == []

    _write_done(node)

    assert _runs(node, "run-sql-write", server_id="SQL-A", sql_text=SECRET_SQL, commit=True)["success"] is True
    assert node.telegram() == []


def test_a_named_tools_call_is_one_line_with_who_what_where_and_never_the_sql(node):
    _names(node, "run-sql-write")
    _write_done(node)

    _runs(node, "run-sql-write", server_id="SQL-A", sql_text=SECRET_SQL, commit=True)

    (text,) = node.telegram()
    assert "\n" not in text and "boss ran run-sql-write on SQL-A - done (request " in text
    assert "salary" not in text and "UPDATE" not in text
    assert str(node.rows()[-1]["request_id"]) in text


def test_a_call_that_failed_is_told_as_one(node):
    _names(node, "run-sql-write")
    node.ran.answers["run-sql-write"] = {"success": False, "operation": "run-sql-write", "error": "SQL failed: hr.salary is away"}

    _runs(node, "run-sql-write", server_id="SQL-A", sql_text=SECRET_SQL, commit=True)

    (text,) = node.telegram()
    assert text.startswith("ERROR|") and "it failed" in text and "salary" not in text


@pytest.mark.parametrize("tool, request_", [
    ("delete-files", {"operation": "stray-file", "server_id": "WIN-HOST", "path": "C:/x/a.bak", "must_be_under": "C:/x",
                      "expected_size_bytes": 1, "dry_run": True}),
])
def test_a_call_that_only_tried_is_not_told(node, tool, request_):
    _names(node, tool)

    _runs(node, tool, **request_)

    assert node.telegram() == []


def test_sql_that_is_not_committed_is_told_as_that(node):
    """Until the review of 2026-12-25 it was not told, as a call that only tried: Oracle and MySQL keep a TRUNCATE whatever the
    request says (W-03)."""
    _names(node, "run-sql-write")
    _write_done(node)

    _runs(node, "run-sql-write", server_id="SQL-A", sql_text=SECRET_SQL)

    (text,) = node.telegram()
    assert "boss ran run-sql-write on SQL-A - done, not committed (request " in text


def test_a_refused_call_is_not_told_for_nothing_ran(node):
    _names(node, "run-sql-write")

    assert _runs(node, "run-sql-write", server_id="SQL-A", sql_text=SECRET_SQL, commit=True, no_such_field=1)["success"] is False
    assert node.ran.commands == [] and node.telegram() == []


def test_a_name_that_is_no_tool_and_a_tool_named_twice_are_refused_when_the_file_is_read():
    from dbabrain.lib.json_io import load_json_file
    from dbabrain.lib import mcp_users

    shipped = load_json_file(PACKAGE / "mcp" / "catalogue" / "mcp_tools.json")
    for wrong, said in ((["run-everything"], "notice_tools names 'run-everything'"), (["run-cmd", "run-cmd"], "notice_tools names one tool twice")):
        with pytest.raises(mcp_users.McpUsersError, match=said):
            mcp_users.parse_relay_settings({**shipped, "notice_tools": wrong})
    without = {name: value for name, value in shipped.items() if name != "notice_tools"}
    assert mcp_users.parse_relay_settings(without).notice_tools == (), "a file from before names none, and stops nothing"


def test_a_message_that_cannot_be_queued_is_said_and_the_answer_is_sent(node, monkeypatch):
    from dbabrain.db import mcp_requests as R

    def broken(*_a, **_k):
        raise RuntimeError("the queue is away")

    monkeypatch.setattr(R, "said_with", broken)
    _writes(node, monkeypatch, _server(), logins=[_login("SQL-B9")])

    answer = _boss(node)

    assert answer["success"] is True and "could not be queued (RuntimeError)" in answer["warning"]
