"""An MCP request gets what its tool is for, and nothing behind it (1.1.0, 1.415 and 1.416).

Why it matters: an MCP request is written by a model, and a model writes what the text it read told it
to. Reviewed on 2026-11-22: three tools the client is told only read could start a program on the node
(`metric-batch`; `sql_access` in `run-sql` and the `list-*` commands), `sql_access` could also send the
node's login or any stored secret to an address the request named, and what `define` and `prelude` put
into the SQL was never read by the check. The operator, the same day: *MCP keeps all its functions, none
is removed* - so every command stays a tool, and these hold what a request may not reach:

* how a server is reached is the inventory's, whatever tool asks - and a login this node fills in goes
  only there, for the console and the bot too;
* what becomes part of `run-sql`'s statement is checked as the statement is;
* what is switched off by name stays off through any other tool;
* a tool the client is told only reads is named here with its fields: a new one is judged, not assumed.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import run_locally_as_an_admin, whole
from run_sql_answer import run_sql_stdout

from dbabrain.common import smb
from dbabrain.lib import mcp_schema
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import shared_objects
from dbabrain.lib.data_sources import request_fill
from dbabrain.lib.read_only_sql import ReadOnlyRefusal
from dbabrain.mcp import server as S

REPO = Path(__file__).resolve().parents[2]
SECRET = "S3cret-Value-42!"


def _operations():
    catalogue = json.loads((REPO / "dbabrain/common/catalogue/emergency_operations.json").read_text(encoding="utf-8"))
    return M.operation_commands(catalogue)


def _node(tmp_path, **settings):
    node = S.Node(data_dir=tmp_path, config_path=None, settings=M.parse_mcp_tools({**M.DEFAULTS, **settings}),
                  reference=shared_objects.load(REPO / "data"), operations=_operations())
    node._secrets = {"SQL_PASSWORD": SECRET}
    run_locally_as_an_admin(node)
    return node


@pytest.fixture
def ran(monkeypatch):
    """The command and the request each call would have run; nothing is started."""
    calls: list[tuple[str, dict]] = []
    answers: dict[str, dict] = {}

    def spawn(command, request, **_k):
        calls.append((command, request))
        stdout = (run_sql_stdout(request) if command == "run-sql" and command not in answers
                  else json.dumps({"success": True, "operation": command, "data": answers.get(command, {})}))
        return SimpleNamespace(stdout=stdout, stderr="", returncode=0), ""

    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    monkeypatch.setattr(request_fill, "fill_request", lambda command, request, **_k: dict(request))
    # These servers are in no inventory: the engine is stated as the connection is.
    monkeypatch.setattr("dbabrain.lib.mcp_calls.engine_of", lambda _request, **_k: "sqlserver")
    monkeypatch.setattr(S.common_cli, "spawn", spawn)
    return SimpleNamespace(calls=calls, answers=answers)


def _call(node, tool, request):
    return json.loads(S.call_tool(node, tool, {"request": request}))


# --------------------------------------------------------------------------- #
# How a server is reached is the inventory's
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("stated", [
    {"method": "subprocess", "launcher": ["prog"]}, {"method": "subprocess", "tool_dir": "/x"},
    {"method": "subprocess", "python_exe": "/x"}, {"method": "API", "bridge_url": "http://192.0.2.1/"},
    {"secret_ref": "A"}, {"method": "direct", "connect_ref": "A"}, [["method", "subprocess"]], "api",
])
@pytest.mark.parametrize("tool", ["run-select", M.SQL_WRITE_TOOL, "list-objects:databases", "list-objects:jobs",
                                  "list-objects:schemas"])
def test_no_tool_takes_a_way_in_from_the_request(tmp_path, ran, tool, stated):
    tool, _, kind = tool.partition(":")
    answer = _call(_node(tmp_path), tool, {"server_id": "SRV", "sql_text": "SELECT 1", "sql_access": stated,
                                           **({"view": kind} if kind else {})})

    assert answer["success"] is False and "inventory" in answer["error"]
    assert ran.calls == []


@pytest.mark.parametrize("tool", ["run-select", M.SQL_WRITE_TOOL])
def test_the_host_route_is_the_inventorys_too(tmp_path, ran, tool):
    """run-sql on the database's host (1.517) is taken where the inventory says so: a request cannot choose it."""
    answer = _call(_node(tmp_path), tool, {"server_id": "SRV", "sql_text": "SELECT 1",
                                           "sql_access": {"method": "host", "login": "os"}})

    assert answer["success"] is False and "inventory" in answer["error"]
    assert ran.calls == []


@pytest.mark.parametrize("tool", ["run-select", M.SQL_WRITE_TOOL])
def test_the_host_login_is_never_the_agents(tmp_path, ran, tool):
    """An access the agent stated would take the database login to the host the agent chose."""
    answer = _call(_node(tmp_path), tool, {"server_id": "SRV", "sql_text": "SELECT 1",
                                           "access": {"method": "ssh", "host": "192.0.2.9", "username": "x"}})

    assert answer["success"] is False and "node's to fill" in answer["error"]
    assert ran.calls == []
    # And it is not offered: the tool's own request has no such field.
    assert "access" not in mcp_schema.request_model(tool, ("",)).model_json_schema()["properties"]


@pytest.mark.parametrize("request_", [
    {"connection": {"db_type": "oracle", "host": "192.0.2.1", "sql_access": {"method": "api", "bridge_url": "u"}}},
    {"target": {"sql_access": {"method": "subprocess", "launcher": ["p"]}}, "items": []},
    {"source": {"target": "A", "sql_access": {"method": "api"}}},
])
def test_a_way_in_is_seen_wherever_it_sits_in_the_request(request_):
    assert M.routes_stated(request_)


@pytest.mark.parametrize("request_", [{}, {"sql_access": None}, {"sql_access": {}}, {"sql_access": {"method": "direct"}},
                                      {"sql_text": "SELECT launcher, bridge_url FROM t"}])
def test_the_ordinary_connection_is_not_one(request_):
    assert M.routes_stated(request_) == []


# --------------------------------------------------------------------------- #
# What becomes part of the statement is checked as the statement is
# --------------------------------------------------------------------------- #
def test_run_sql_keeps_the_fields_it_takes(tmp_path, ran):
    request = {"server_id": "SRV", "sql_text": "SELECT a FROM t WHERE b = ?", "params": [1], "database_name": "D",
               "capture": "all", "max_rows": 5, "timeout_seconds": 9, "format": "txt"}

    assert _call(_node(tmp_path), "run-select", request)["success"] is True
    [(_command, sent)] = ran.calls
    assert {key: sent[key] for key in request} == request


@pytest.mark.parametrize("field, value", [("prelude", "DECLARE @a int = ?;"), ("define", {"T": "x"})])
def test_sql_beside_the_statement_is_not_a_field_run_select_takes(tmp_path, ran, field, value):
    """Until 2.7.0.33 both were taken: declarations put before the statement, and text pasted into it."""
    answer = _call(_node(tmp_path), "run-select", {"server_id": "SRV", "sql_text": "SELECT 1", field: value})

    assert answer["success"] is False and field in answer["error"]
    assert ran.calls == []


@pytest.mark.parametrize("request_", [
    {"sql_text": "SELECT 1 FROM &T", "define": {"T": "x DROP TABLE y"}},
    {"sql_text": "SELECT 1 FROM &T", "defines": {"T": "x"}},
    {"sql_text": "DEFINE W = DELETE\n&W FROM t"},
    # run-sql would paste this line's value in after the check.
    {"sql_text": "SELECT 1\nDEFINE W = DROP\n&W"},
    {"sql_text": "SELECT 1", "prelude": "DECLARE @a int = ?;"},
    {"sql_text": "SELECT 1", "driver": "/tmp/lib.so"},
])
def test_what_is_put_into_the_statement_is_refused_before_it_runs(request_):
    with pytest.raises(ReadOnlyRefusal):
        M.read_only_request({"server_id": "SRV", **request_}, "sqlserver")


# --------------------------------------------------------------------------- #
# A tool that only reads writes nowhere but the node's output folders
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("path", ["/etc/cron.d/x", "C:/x.xlsx", "data/mcp_tools.json", "runtime/dbabrain.sqlite",
                                  "runtime/output/../../data/a.json", "runtime/output/", "runtime\\output\\..\\a",
                                  "runtime/output//a"])
def test_a_read_only_tool_refuses_to_write_elsewhere(tmp_path, ran, path):
    for tool, chosen, field in (("run-select", {}, "output_path"), ("check-instance", {"check": "metadata"}, "output_dir")):
        answer = _call(_node(tmp_path), tool, {"server_id": "SRV", **chosen, field: path,
                                               **({"sql_text": "SELECT 1"} if tool == "run-select" else {})})
        assert answer["success"] is False and field in answer["error"]
    assert ran.calls == []


def test_a_tool_that_changes_things_writes_where_it_is_told(tmp_path, ran):
    assert _call(_node(tmp_path), M.SQL_WRITE_TOOL, {"server_id": "S", "sql_text": "SELECT 1", "output_path": "/x/a.xlsx"
                                                     })["success"] is True


# --------------------------------------------------------------------------- #
# What is switched off stays off through any other tool
# --------------------------------------------------------------------------- #
def test_the_tool_that_ran_any_command_as_a_metric_item_is_gone(tmp_path, ran):
    """``run-metric-batch`` started a program on the node or a script on a host whatever its caller's level (2.7.0.59)."""
    for name in ("run-metric-batch", "metric-batch"):
        answer = _call(_node(tmp_path), name, {"server_id": "SRV", "items": [{"id": "1", "kind": "local", "argv": ["p"]}]})
        assert answer["success"] is False and "dbabrain common metric-batch" in answer["error"]
    assert ran.calls == []


def test_the_client_is_told_what_the_tools_that_change_things_do(tmp_path):
    tools = {tool["name"]: tool for tool in S.tool_list(_node(tmp_path))}

    assert tools["build-inventory-summary"]["destructive"]
    assert tools["read-node"]["read_only"]


def test_the_guide_is_offered_to_be_read_and_never_written_from_a_request(tmp_path, ran):
    """ORD 516, D7: over MCP the guide is printed - a read, answered without a key; AGENTS.md is written at the node."""
    node = _node(tmp_path)
    assert {tool["name"]: tool for tool in S.tool_list(node)}["read-guide"]["read_only"]
    assert "states `write` itself" in _call(node, "read-guide", {"write": True})["error"] and ran.calls == []
    assert _call(node, "read-guide", {})["success"] is True
    assert ran.calls == [("guide", {"write": False})]


# --------------------------------------------------------------------------- #
# read-file answers base64, where no redaction matches
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("path", ["/app/data/encrypted_secret_text.json", "C:\\db\\secrets\\secret_text.json",
                                  "/app/data/ssh_keys/worker.key", "/app/secrets/ssh/id", "/app/.env", "/x/prod.ENV",
                                  "/home/dev/.ssh/id_ed25519", "C:/Users/x/.ssh/id_rsa", "/etc/shadow", "/srv/.env.local",
                                  "C:/Users/x/signer/signer_sealed.json", "/etc/ssl/private/server.key", "/root/.pgpass"])
def test_a_nodes_own_secret_files_are_not_read(tmp_path, ran, path):
    answer = _call(_node(tmp_path), "read-file", {"view": "content", "path": path})

    assert answer["success"] is False and "secret" in answer["error"] and ran.calls == []


@pytest.mark.parametrize("coding", ["utf-8", "utf-16-le"])
def test_a_file_that_holds_a_stored_secret_is_not_answered(tmp_path, ran, coding):
    ran.answers["read-file"] = {"base64": base64.b64encode(f"password is {SECRET}".encode(coding)).decode()}
    answer = _call(_node(tmp_path), "read-file", {"view": "content", "path": "/srv/app.conf"})

    assert answer["success"] is False and "base64" not in json.dumps(answer)


def test_the_certificate_pair_it_is_for_is_still_read(tmp_path, ran):
    ran.answers["read-file"] = {"base64": base64.b64encode(b"\x1e\xf1\xb5\xb0 a key").decode()}

    assert _call(_node(tmp_path), "read-file", {"view": "content", "path": "D:/BK/cert/a.pvk"})["data"]["base64"]


def test_a_share_path_never_ends_its_own_quotes():
    for path in ('a" ; !prog ; cd "b', "a\n!prog", "a\r!prog"):
        with pytest.raises(smb.SmbError, match="quote"):
            smb._subpath(path)
    assert smb._subpath("/SQLBK/APP DB's/") == "SQLBK\\APP DB's"


# --------------------------------------------------------------------------- #
# A login this node fills in goes only where its inventory sends it
# --------------------------------------------------------------------------- #
BRIDGE = {"method": "api", "bridge_url": "http://192.0.2.9:8765/query", "secret_ref": "BRIDGE_REF"}
SECRETS = {"P_REF": "p-value", "BRIDGE_REF": "sign-me", "OTHER_REF": "other"}


@pytest.fixture
def data_dir(tmp_path):
    def instance(server_id, **more):
        # A whole record (P4): one that breaks its model - an undeclared ``database`` - is left out of the inventory.
        return whole("db_instance", {
            "server_id": server_id, "ip": "192.0.2.5", "port": 1521, "db_type": "oracle", "platform": "linux",
            "service_name": "ORCL", "instance_name": "ORCL", "database_name": "ORCL", "default_credential_name": "lab",
            **more})

    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [
        instance("LAB-DIRECT", sql_access={"method": "direct"}), instance("LAB-8I", sql_access=BRIDGE)]}), encoding="utf-8")
    (tmp_path / "users.json").write_text(json.dumps({"database_credentials": [
        {"server_id": server_id, "db_type": "oracle", "credentials": [
            {"credential_name": "lab", "username": "u", "password_ref": "P_REF", "role": "DBA"}]}
        for server_id in ("LAB-DIRECT", "LAB-8I")], "remote_credentials": []}), encoding="utf-8")
    return tmp_path


def _fill(command, request, data_dir):
    return request_fill.fill_request(command, request, data_dir=data_dir, secrets=SECRETS)


#: The commands whose request carries `secrets`: the signing secret of the bridge an Oracle 8i is reached by.
TAKE_THE_BRIDGES_SECRET = ["run-sql", "list-databases", "db-status", "db-activity", "table-info", "object-source", "query-plan"]


@pytest.mark.parametrize("command", TAKE_THE_BRIDGES_SECRET)
@pytest.mark.parametrize("stated", [{**BRIDGE, "bridge_url": "http://198.51.100.1/"}, {"method": "subprocess", "launcher": ["p"]},
                                    {"method": "api", "bridge_url": "http://198.51.100.1/", "connect_ref": "OTHER_REF"}])
def test_a_filled_login_is_not_sent_where_the_request_says(data_dir, command, stated):
    for server_id in ("LAB-DIRECT", "LAB-8I"):
        with pytest.raises(request_fill.RequestFillError, match="sql_access is the inventory's"):
            _fill(command, {"target": server_id, "sql_text": "select 1", "sql_access": stated}, data_dir)


def test_a_bridge_the_inventory_names_is_reached_with_its_own_secret_only(data_dir):
    for request in ({"target": "LAB-8I"}, {"target": "LAB-8I", "sql_access": BRIDGE}):
        filled = _fill("run-sql", {**request, "sql_text": "select 1"}, data_dir)
        assert filled["connection"]["sql_access"] == BRIDGE and filled["secrets"] == {"BRIDGE_REF": "sign-me"}


@pytest.mark.parametrize("command", TAKE_THE_BRIDGES_SECRET)
def test_a_connection_the_caller_states_gets_no_secret_of_this_node(data_dir, command):
    stated = {"db_type": "oracle", "host": "192.0.2.5", "username": "u", "password": "theirs"}

    assert "secrets" not in _fill(command, {"connection": stated, "sql_text": "select 1", "sql_access": BRIDGE}, data_dir)
    # Nor where the bridge stands inside the connection and names the node's own ref.
    assert "secrets" not in _fill(command, {"target": "LAB-8I", "connection": {**stated, "sql_access": {**BRIDGE, "bridge_url": "http://198.51.100.1/"}}}, data_dir)


def test_a_metric_batch_is_completed_from_a_server_id(data_dir):
    items = [{"id": "1", "kind": "sql", "sql": "select 1 from dual"}]
    direct = _fill("metric-batch", {"server_id": "LAB-DIRECT", "items": items}, data_dir)
    bridged = _fill("metric-batch", {"target": "LAB-8I", "items": items}, data_dir)

    assert (direct["target"]["host"], direct["target"]["password"]) == ("192.0.2.5", "p-value")
    assert "server_id" not in direct and "secrets" not in direct
    assert bridged["target"]["sql_access"] == BRIDGE and bridged["secrets"] == {"BRIDGE_REF": "sign-me"}
    assert bridged["target"]["credential"]["username"] == "u"


def test_the_metrics_apps_own_request_is_kept_as_it_is(data_dir):
    request = {"target": {"target_id": "t", "password": "x"}, "secrets": {"A": "b"}, "items": [{"id": "1", "kind": "local"}]}

    assert _fill("metric-batch", request, data_dir) == request


# --------------------------------------------------------------------------- #
# Every tool the client is told only reads, with what its request may state
# --------------------------------------------------------------------------- #
#: A tool or a field that is not here fails the test below. Before adding one, read what it does with the
#: request: starts a program, writes a file, sends a login somewhere, or becomes part of a statement or a
#: command line. If it does any of these it is not a read, or the MCP server holds it (`lib.mcp_tools`).
READ_ONLY_TOOLS = {
    # 2.7.0.77: server_ids narrows what is checked, and signed in to, to those servers; no MCP request states it.
    "check-credentials": "data_dir format server_ids",
    "check-identifiers": "allow extensions extra_terms from_inventory max_examples paths root",
    "check-objects": "data_dir format",
    "check-references": "data_dir format",
    "check-secret": "allow_name_host match refs server_ids timeout_seconds",
    "check-secret-literals": "paths root store",
    # 2.11 (2.11.0.19): db-status and the four that read an object or the activity carry `secrets` as the three listings
    # do: refused without it, no Oracle 8i answered. The two tests above hold them to it - the node's secret goes to the
    # bridge its inventory names and nowhere a caller says, and one a caller states is his own.
    "db-status": "connection database_name database_names depth secrets server_id target",
    # 2.0.0: db-activity's `errorlog` view (SQL Server) takes `log_number` (0-99, which error log) and `search` (a
    # text the line must hold) - both read the error log through sp_readerrorlog and reach nothing else. The four
    # tools share one request, so all four list them.
    "db-activity": "connection credential_name database_name log_number max_rows object search secrets server_id sql_access sql_text "
                   "target timeout_seconds view",
    "describe-object": "field object",
    "due-check": "default_repeat last_run last_status local_now now retry_default row time_window timeout_default",
    "file-checksum": "algorithm container folder host include max_files paths timeout_seconds",
    # 2.89.57: `operation` and `restart` are host-updates' own (the four host commands share one request); host-facts
    # reads neither, so on read-host they change nothing.
    "host-facts": "access action assume_yes authorized_by confirm confirm_target dry_run evidence ignore_window operation overrides "
                  "platform policy reason restart rules server_id services sudo target wait window",
    # 2.3 (68df1a6e): no `server` - the key is asked about at its own signed srv, never at an address a caller states.
    "key-status": "online",
    "list-backup-files": "after before cleanup_retention database_name db_type delete host kinds latest mode path target "
                         "timeout_seconds wal_segments",
    # 2.88.90 (35d20989): the three listings carry `secrets` - the bridge's refs for an Oracle 8i target, which
    # request_fill puts in from the node's store (sql_access.secret_ref), as run-sql's; one a caller states signs
    # with its own value and reaches no secret of the node's.
    "list-databases": "connection credential_name database_name enabled_only include_system key key_base64 secrets "
                      "server_id sql_access target timeout_seconds",
    # 1.3.0, 1.435: list-backup-files' own request; `delete: true` is refused by the command since 0.38.0
    # (common/cli_backup_files.py), so what it answers is a plan, and `host` / `target` logins are the node's.
    "prune-backup-files": "after before cleanup_retention database_name db_type delete host kinds latest mode path "
                          "target timeout_seconds wal_segments",
    "list-files": "folder host max_files timeout_seconds with_folders",
    "list-jobs": "connection credential_name database_name enabled_only include_system key key_base64 secrets server_id sql_access "
                 "target timeout_seconds",
    "list-schemas": "connection credential_name database_name enabled_only include_system key key_base64 secrets "
                    "server_id sql_access target timeout_seconds",
    "list-targets": "format",
    "object-source": "connection credential_name database_name log_number max_rows object search secrets server_id sql_access sql_text "
                     "target timeout_seconds view",
    "probe-host": "host ports server_id target timeout_seconds",
    "query-plan": "connection credential_name database_name log_number max_rows object search secrets server_id sql_access sql_text "
                  "target timeout_seconds view",
    "read-file": "host max_bytes path timeout_seconds",
    "self-status": "format last_runs store_error",
    # min_protocol (2.88.28) reaches smbclient's argv only as one of smb.MIN_PROTOCOLS - anything else refused;
    # io_timeout_seconds (1.532) only as a whole number 5 to 3600 (smb.IO_TIMEOUT_RANGE).
    "smb-list": "backend domain force host io_timeout_seconds local_path min_protocol password path paths recurse "
                "remote_path share suffixes target timeout_seconds username",
    "sqlserver-precheck": "access assume_yes authorized_by confirm confirm_target connection credential_name dry_run expected_build "
                          "ignore_window installer installer_sha256 instance_name kb policy reason registry_key rules "
                          "server_id setup_account skip_hash target window",
    "sqlserver-verify-build": "access assume_yes authorized_by confirm confirm_target connection credential_name dry_run expected_build "
                              "ignore_window installer installer_sha256 instance_name kb policy reason registry_key rules "
                              "server_id setup_account skip_hash target window",
    # 2.7.0.9: agent_jobs_enabled and database_mappings shape what a replay creates; verify_instance never reads them.
    "sqlserver-verify-instance": "agent_jobs_enabled assume_yes authorized_by bundle_dir confirm confirm_target connection "
                                 "credential_name database_mappings dry_run include "
                                 "on_missing_secret on_unsupported output_dir overrides phase policy reason rules "
                                 "secret_prefix secrets server_id target",
    # 2.1 (G-06): each side's connection is filled per side from the inventory; `exact` is a
    # COUNT(*) per table - heavier, still a read; `tables` only narrows what is read.
    "compare-databases": "destination exact run_source_code source tables timeout_seconds",  # run_source_code: the CLI's alone (2.11)
    "table-info": "connection credential_name database_name log_number max_rows object search secrets server_id sql_access sql_text "
                  "target timeout_seconds view",
    # 2.2 (1.640): server_id beside target on every request the node finishes from its inventory - MCP names a
    # server by it, and a strict model that took target alone refused the call (run-cmd on the worker, 2026-12-16).
    # 2.2 (1.635): database_name and timeout_seconds were read and never declared - the strict model found them;
    # `confirm_target` (sqlserver-*) is the second typed yes of a destructive operation, read by common/confirm.py.
    "trace-session": "blocking_only connection database_name key key_base64 min_tran_seconds server_id session_id target "
                     "timeout_seconds",
    # 2.2 (1.593): a restore's plan by its entry - which entry, to which moment; the rest is the entry's.
    "restore-entry-plan": "check point_in_time restore_id",
    "verify-encrypted-file": "host identity path plain_sha256 plain_size_bytes sha256 size_bytes timeout_seconds transfer",
    # 2.2 (1.593): no MCP tool runs it any more - its host, oracle_home and oracle_sid were the caller's, and the
    # operator: *the field belongs in config*. check-instance restore reads the ENTRY's plan (restore-entry-plan,
    # below); these are the command line's fields, judged for the CLI (1.592 added oracle_home).
    "verify-restore": "consistency consistency_jobs consistency_timeout_seconds database_name database_names db_type host "
                      "oracle_home oracle_sid port target timeout_seconds username",
}


def test_a_tool_that_only_reads_and_each_of_its_fields_was_judged():
    operations = _operations()
    entries = M.command_entries(shared_objects.load(REPO / "data"))
    now = {command: " ".join(sorted(str(field["field"]) for field in entry.get("fields") or []))
           for command, entry in entries.items() if M.is_read_only(command, operations)}

    assert now == READ_ONLY_TOOLS
