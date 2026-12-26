"""Below the admin level a call reaches nothing on the machine the node runs on but its output folders (2.7.0.59, ORD 572).

The node holds every server's login, so what runs, is written or is read there is worth more than any one server. The rule
of 2.3 (T07) asked which *server* a request names - and a request reached the node without naming it: at level 50 one tool
started a program there, one replaced any file, one read an SSH key into a table. Found by the review of 2026-12-22 (M-01,
N-01, N-04). Those three are off MCP since - nobody had called one - and ``run-sql-write``, which people do use, had the same
hole twice: its ``sql_file`` read any file of the node and its ``output_path`` wrote one. So the reference marks each such
field (``on_node``), one place reads the marks, and the guard at the end fails on a path-like field nobody has judged - a
list of the fields somebody remembered is what let these through.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from dbabrain.lib import mcp_access as A
from dbabrain.lib import mcp_calls as C
from dbabrain.lib import mcp_rights as R
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import mcp_users as U
from dbabrain.lib import shared_objects

PACKAGE = Path(A.__file__).resolve().parents[1]
REFERENCE = shared_objects.load(PACKAGE / "common" / "catalogue")
OBJECTS = {str(item.get("object")): item for item in REFERENCE}
LEVELS = R.parse_tool_levels(json.loads(R.shipped_path().read_text(encoding="utf-8")))
OPERATIONS = M.operation_commands(json.loads(
    (PACKAGE / "common" / "catalogue" / "emergency_operations.json").read_text(encoding="utf-8")))
APP = "claude.ai"
SETTINGS = U.RelaySettings(security_level="account", tunnel_key_seconds=1209600, invite_seconds=86400,
                           certificate_warn_days=3, pass_clock_slack_seconds=300, local_user_id=None,
                           redirect_hosts=("claude.ai",), redirect_host_required=True, unsigned_tools=("run-select",),
                           signed_call_seconds=120, notice_level="critical",
                           notice_tools=(), store_admin_only=True)
INVENTORY = {
    "db_instances": [
        {"server_id": "SQL-A", "db_type": "sqlserver", "platform": "windows", "environment": "prod"},
        {"server_id": "PG-A", "db_type": "postgresql", "platform": "linux", "environment": "prod"},
        {"server_id": "NODE-HOST", "db_type": "host", "platform": "linux", "environment": "prod"},
        {"server_id": "STORE", "db_type": "postgresql", "platform": "linux", "environment": "prod"},
    ],
    "dbabrain_node": {"server_id": "0", "store_server_id": "STORE", "host_server_id": "NODE-HOST", "note": "tests"},
}


def user(user_id: str, level: int, *tools: str) -> dict:
    grants = [{"servers": {"server_id": ["PG-A"]}, "tools": list(tools)}] if tools else []
    return {"user_id": user_id, "account": f"{user_id}@example.org", "active": True, "level": level, "roles": [],
            "grants": grants, "allowed_apps": [APP], "tunnel_key_seconds": None, "added_by": "boss", "note": "tests"}


USERS = U.parse_mcp_users(
    {"roles": [], "users": [
        user("boss", 100),
        user("files", 50, "run-select", "run-sql-write", "copy-instance-metadata", "check-instance", "read-host"),
        user("sender", 80, "send-file")]},
    settings=SETTINGS, inventory_document=INVENTORY, levels=LEVELS, reference=REFERENCE, operations=OPERATIONS)


def called(user_id: str, tool: str, operation: str, request: dict) -> A.Verdict:
    """The decision the node makes of a relayed call: what it resolved to, the servers and machines it names."""
    held = M.TOOLS[tool].operations[operation]
    return A.decide_request(
        USERS, USERS.user_by_id(user_id), tool=tool, operation=held, request=request, reference=REFERENCE,
        server_ids=A.servers_named(held.command, request, reference=REFERENCE, node_server_id="0"),
        machines=A.machines_stated(held.command, request, reference=REFERENCE),
        inventory_document=INVENTORY, levels=LEVELS, app=APP)


# --------------------------------------------------------------------------- #
# A file of the node
# --------------------------------------------------------------------------- #
WRITES_AND_READS = [
    ("files", "run-select", "", {"server_id": "PG-A"}, "sql_file"),
    ("files", "run-select", "", {"server_id": "PG-A", "sql_text": "SELECT 1", "format": "xlsx"}, "output_path"),
    ("files", "run-sql-write", "", {"server_id": "PG-A"}, "sql_file"),
    ("files", "run-sql-write", "", {"server_id": "PG-A", "sql_text": "SELECT 1", "format": "xlsx"}, "output_path"),
    ("files", "copy-instance-metadata", "export", {"server_id": "PG-A"}, "output_dir"),
    ("files", "check-instance", "metadata", {"server_id": "PG-A"}, "bundle_dir"),
    ("files", "read-host", "facts", {"server_id": "PG-A"}, "evidence"),
    ("sender", "send-file", "file", {"server_id": "PG-A", "remote_path": "/tmp/a"}, "local_path"),
]
NAMED = [f"{tool} {field}" for _who, tool, _operation, _request, field in WRITES_AND_READS]


@pytest.mark.parametrize("who, tool, operation, request_, field", WRITES_AND_READS, ids=NAMED)
def test_a_file_of_the_node_is_named_under_its_output_folders(who, tool, operation, request_, field):
    assert called(who, tool, operation, {**request_, field: "runtime/output/a.txt"}).verdict == A.ALLOWED
    refused = called(who, tool, operation, {**request_, field: "data/mcp_tools.json"})

    assert refused.verdict == A.REFUSED_NODE_HOST and f"{field} names a file of the machine" in refused.detail
    assert "data/mcp_tools.json" not in refused.detail
    assert called("boss", tool, operation, {**request_, field: "data/mcp_tools.json"}).verdict == A.ALLOWED


@pytest.mark.parametrize("path", [
    "/app/data/mcp_tools.json", "C:/dbabrain/data/mcp_tools.json", "runtime/output/../../data/mcp_tools.json",
    "runtime\\output\\..\\..\\data\\users.json", "./runtime/output/a.txt", "runtime/output/", "runtime/output//a.txt",
    "runtime/outputs/a.txt", "/runtime/output/a.txt", "runtime/output/C:/a.txt", " runtime/output/a.txt",
])
def test_no_spelling_of_another_place_passes_for_an_output_folder(path):
    assert called("files", "run-sql-write", "", {"server_id": "PG-A", "sql_file": path}).verdict == A.REFUSED_NODE_HOST


def test_the_usual_folder_of_the_evidence_names_no_file():
    assert called("files", "read-host", "facts", {"server_id": "PG-A", "evidence": True}).verdict == A.ALLOWED


@pytest.mark.parametrize("folder", ["SQL-A", "sql-a", "PG-A2", "PG-A.old"])
def test_a_servers_bundle_is_written_only_by_a_call_that_names_the_server(folder):
    """A restore replays a server's bundle with the node's own login: whoever could export one server wrote what ran on
    another (the review of 2026-12-22, R-01)."""
    export = {"server_id": "PG-A"}
    refused = called("files", "copy-instance-metadata", "export", {**export, "output_dir": f"runtime/instance_bundles/{folder}"})

    assert refused.verdict == A.REFUSED_NODE_HOST and "a server this call does not name" in refused.detail
    for own in ("runtime/instance_bundles/PG-A", "runtime/instance_bundles/PG-A/again", "runtime/output/any"):
        assert called("files", "copy-instance-metadata", "export", {**export, "output_dir": own}).verdict == A.ALLOWED, own
    assert called("boss", "copy-instance-metadata", "export", {**export, "output_dir": "runtime/instance_bundles/SQL-A"}).verdict == A.ALLOWED


# --------------------------------------------------------------------------- #
# A secret file of the node: nobody's, over MCP
# --------------------------------------------------------------------------- #
def _command_call(command, request, tmp_path, spawn):
    settings = M.parse_mcp_tools(json.loads((PACKAGE / "mcp" / "catalogue" / "mcp_tools.json").read_text("utf-8")))
    return C.command_call(settings, M.command_entries(REFERENCE), OPERATIONS, command, request, data_dir=tmp_path, secrets=dict, spawn=spawn)


@pytest.mark.parametrize("side", ["source", "destination"])
@pytest.mark.parametrize("path", ["/home/oracle/.ssh/id_ed25519", "C:\\Users\\a\\.ssh\\id_rsa", "/etc/shadow", "/srv/tls/server.key"])
def test_a_secret_file_is_not_carried_to_another_name(side, path, tmp_path):
    """read-file refuses a private key by its path - and copy-files gave it another one first (R-03)."""
    request = {"source": {"target": "PG-A", "path": "/tmp/a"}, "destination": {"target": "SQL-A", "path": "/tmp/k"}}
    request[side] = {**request[side], "path": path}
    started = []

    with pytest.raises(C.McpToolError, match="no secret file is moved"):
        _command_call("relay-file", request, tmp_path, lambda *a, **k: started.append(a))
    assert started == []


def _pem(label):
    """The first line of a PEM file. Built here: written out, two of them read as a whole key to a secret scanner."""
    return f"-----BEGIN {label}-----"


@pytest.mark.parametrize("begins", [_pem("OPENSSH PRIVATE KEY"), _pem("RSA PRIVATE KEY"), _pem("PRIVATE KEY"), _pem("PGP PRIVATE KEY BLOCK"),
                                    "PuTTY-User-Key-File-3: ssh-ed25519", "AGE-SECRET-KEY-1QQQ"])
@pytest.mark.parametrize("coding", ["utf-8", "utf-16"])
def test_a_private_key_is_not_read_whatever_its_file_is_called(begins, coding):
    import base64

    def answer(text):
        return {"data": {"base64": base64.b64encode(text.encode(coding)).decode()}}

    assert C.answers_a_secret(answer(f"some text\n{begins}\nabc\n"), {})
    assert not C.answers_a_secret(answer("-----BEGIN CERTIFICATE-----\nssh-ed25519 AAAA a public key\n"), {})


@pytest.mark.parametrize("command, request_", [
    (M.SQL_WRITE_TOOL, {"server_id": "PG-A", "sql_file": "/app/data/ssh_keys/worker"}),
    ("send-file", {"server_id": "PG-A", "remote_path": "/tmp/a", "local_path": "data/encrypted_secret_text.json"}),
], ids=["run-sql-write", "send-file"])
def test_a_secret_file_is_refused_to_an_admin_too_before_anything_starts(command, request_, tmp_path):
    settings = M.parse_mcp_tools(json.loads((PACKAGE / "mcp" / "catalogue" / "mcp_tools.json").read_text("utf-8")))
    started = []

    with pytest.raises(C.McpToolError, match="no secret file of the node"):
        C.command_call(settings, M.command_entries(REFERENCE), OPERATIONS, command, dict(request_), data_dir=tmp_path,
                       secrets=dict, spawn=lambda *a, **k: started.append(a))
    assert started == []


# --------------------------------------------------------------------------- #
# The marks
# --------------------------------------------------------------------------- #
def test_every_mark_is_one_this_build_reads():
    marks = {str(field[M.ON_NODE]) for item in REFERENCE for field in item.get("fields") or [] if M.ON_NODE in field}

    assert marks == set(M.ON_NODE_VALUES)


def test_a_mark_this_build_does_not_know_refuses():
    reference = copy.deepcopy(REFERENCE)
    entry = next(item for item in reference if item.get("object") == "input_run_sql")
    next(field for field in entry["fields"] if field["field"] == "sql_file")[M.ON_NODE] = "socket"

    assert A.on_the_node("run-sql", {"sql_file": "runtime/output/a.sql"}, reference=reference).programs == ("sql_file",)


def test_a_mark_inside_a_list_of_objects_is_read():
    found = A.on_the_node("metric-batch", {"items": [{"kind": "sql", "sql": "SELECT 1"}, {"kind": "local", "argv": ["id"]}]},
                          reference=REFERENCE)

    assert found.programs == ("items[1].argv",) and found.files == ()


def test_a_program_of_the_node_is_the_admins():
    # run-sql-script names its client's program; below admin it states no server either, so this is the rule by itself.
    held = M.TOOLS["run-sql-script"].operations[""]
    request = {"sql": "SELECT 1", "client_path": "/tmp/psql"}

    assert A.on_the_node(held.command, request, reference=REFERENCE).programs == ("client_path",)
    assert called("boss", "run-sql-script", "", request).verdict == A.ALLOWED


#: A field named like something on a machine and not marked, each with why it reaches nothing on the node.
NOT_ON_THE_NODE = {
    "remote_path": "a file of the server the request names",
    "archive_path": "the archive on the server the request names; with none named the call is refused",
    "folder": "a folder of the server the request names, or of the node's record for a tool that only reads",
    "folders": "folders of the server the request names",
    "backup_dir": "a folder of the server the backups are on",
    "oracle_client_mode": "thin or thick",
    "with_folders": "a yes or no",
    "files": "files of the server the request names",
    "checksum_files": "a yes or no",
    "make_dirs": "a yes or no",
    "file_name": "the name the encrypted copy is given, beside the file on its server",
    "file_base64": "the file itself, in the request",
    "max_files": "a number",
    "script": "run on the server the request names - run-cmd's and a batch's script item, each at run-cmd's level",
    "command": "run on the server the request names, at run-cmd's level",
    "shell": "which shell of that server reads the script",
    "env": "variables of a script run on the server the request names; a local item's are the admin's with it",
    "host": "a machine: marked names_server where it reaches one; in a batch's item the name a result is filed under",
    "require_local_host": "a yes or no",
    "profile": "what the server is",
    "staging_marker": "a file name in a folder of the server the request names",
    "source_dir": "a folder of the server the request names",
    "target_dir": "a folder of the server the request names",
    "secret_prefix": "the start of the names an export gives the secrets it leaves out",
    "map_filegroups": "a yes or no",
    "key_file": "in a host's login, which a request below admin never states (a machine)",
}
#: A path a tool reads on the server it names, or on the node's own record where only what reads is granted.
READS_WHERE_IT_IS_GRANTED = {("input_read_file", "path"), ("input_file_checksum", "paths"), ("input_file_encrypt", "path"),
                             ("input_file_delete", "path"), ("input_file_delete", "paths"), ("input_smb", "path"),
                             ("input_smb", "paths"), ("input_backup_files", "path"), ("input_share", "path"),
                             ("input_copy_file", "source"), ("input_empty_folder", "path"), ("input_incoming_file", "path"),
                             ("input_staged_file", "path"), ("input_verified_file", "path")}
LIKE_A_PLACE = re.compile(r"path|file|dir|folder|root|script|argv|program|command|shell|env|evidence|^output$|^source$|"
                          r"client_|^host$|marker|prefix", re.IGNORECASE)


def unjudged_fields() -> set[str]:
    """``object.field`` of every field an operation below the admin level takes, at any depth, that is named like a file, a
    program or a folder and is neither marked nor said why not."""
    found, seen = set(), set()

    def walk(entry: dict) -> None:
        name = str(entry.get("object"))
        if name in seen:
            return
        seen.add(name)
        base = str(entry.get("narrows") or name)
        for field in entry.get("fields") or []:
            key = str(field.get("field"))
            constraint = field.get("constraint") or {}
            if (LIKE_A_PLACE.search(key) and not field.get(M.ON_NODE) and not field.get(A.MARKER)
                    and key not in NOT_ON_THE_NODE and (base, key) not in READS_WHERE_IT_IS_GRANTED
                    and key not in {spec.field for spec in M.TOOLS.values()}):
                found.add(f"{base}.{key}")
            child = OBJECTS.get(str(constraint.get("object") or constraint.get("item_object") or ""))
            if child is not None and not field.get(A.MARKER):
                walk(child)

    own = M.tool_entries(REFERENCE)
    for tool, spec in M.TOOLS.items():
        for value in spec.operations:
            if (LEVELS.levels.get((tool, value)) or LEVELS.levels.get((tool, "")) or LEVELS.admin_level) < LEVELS.admin_level:
                walk(own.get(M.operation_key(tool, value)) or {})
    return found


def test_every_path_like_field_below_the_admin_level_is_judged():
    assert unjudged_fields() == set(), ("mark these with on_node in the reference (three copies), or say in "
                                        "NOT_ON_THE_NODE why each reaches nothing on the node")


def test_the_guard_sees_a_field_whose_mark_was_taken_away(monkeypatch):
    stripped = copy.deepcopy(REFERENCE)
    for item in stripped:
        for field in item.get("fields") or []:
            if item.get("object") == "input_mcp_run_sql_write" and field.get("field") == "sql_file":
                field.pop(M.ON_NODE, None)
    monkeypatch.setitem(globals(), "REFERENCE", stripped)
    monkeypatch.setitem(globals(), "OBJECTS", {str(item.get("object")): item for item in stripped})

    assert unjudged_fields() == {"input_run_sql.sql_file"}
