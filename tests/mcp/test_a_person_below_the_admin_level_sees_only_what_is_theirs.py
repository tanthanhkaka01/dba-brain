"""Below the admin level a person reads what their grants name, and no secret file's name, size or hash (2.7.0.77, ORD 572).

Three reads of the review of 2026-12-22 named no server, so they were judged on the node's own record and answered for the
whole estate: ``check-instance`` ``restore`` printed the plan of any entry (N-10), ``check-config`` ``secrets`` signed in to
every server and said which logins hold (R-09). And the secret-file rule compared what was typed: ``read-file`` ``sha256``
and ``list-files`` never asked it (N-12), and on Windows ``id_rsa.`` or ``ID_ED2~1`` is the same file by another name
(N-11). An admin's calls go on as they did.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from answer_samples import command_answer
from conftest import whole
from test_a_relayed_call_runs_as_its_user import Node, grant, relayed, user

from dbabrain.db import mcp_requests as R
from dbabrain.lib import mcp_calls
from dbabrain.lib import mcp_tools as M
from dbabrain.mcp import entry_restore
from dbabrain.mcp import server as S

COMMAND_CALL = mcp_calls.command_call
ENTRIES = {"backup_restore": {"backups": [], "restores": [
    whole("restore_entry", {"restore_id": restore_id, "db_type": "sqlserver", "server_id": source, "target_server_id": target})
    for restore_id, source, target in (("A_TO_PG", "SQL-A", "PG-A"), ("A_TO_B", "SQL-A", "SQL-B"), ("NO_TARGET", "SQL-A", ""),
                                       ("TWICE", "SQL-A", "PG-A"), ("TWICE", "SQL-B", "PG-A"))]}}


@pytest.fixture
def node(tmp_path, monkeypatch):
    """A node whose command tools run for real up to the process - ``sent`` holds what the process would be given."""
    made = Node(tmp_path, monkeypatch)
    (made.data / "restore_config.json").write_text(json.dumps(ENTRIES), encoding="utf-8")
    made.seed(user("dba", 10, grants=[grant(["check-instance"], server_id=["0", "SQL-A", "PG-A"])]),
              user("both", 10, grants=[grant(["check-instance"], server_id=["SQL-A", "PG-A"])]),
              user("files", 50, grants=[grant(["read-file", "list-files", "check-config"], server_id=["0"]),
                                        grant(["read-file", "list-files", "run-select"], server_id=["SQL-A"])]))
    made.sent, made.plans, made.answers = [], [], {}

    def spawn(command, request, timeout_seconds=0):
        made.sent.append((command, request))
        answer = made.answers.get(command) or command_answer(command)
        return SimpleNamespace(stdout=json.dumps(answer), stderr="", returncode=0), ""

    def wait(argv, **_kw):
        made.plans.append(argv[argv.index("--restore-id") + 1])
        return SimpleNamespace(returncode=0, stdout="plan: full + 3 logs onto SQL-B at 192.0.2.11\n", stderr="")

    run = entry_restore.run
    monkeypatch.setattr(entry_restore, "run", lambda *a, **k: run(*a, **{**k, "wait": wait}))
    monkeypatch.setattr(S.mcp_calls, "command_call", COMMAND_CALL)
    monkeypatch.setattr(S.common_cli, "spawn", spawn)
    monkeypatch.setattr(made.node, "secrets", dict)
    return made


def plan(node, who: str, restore_id: str) -> dict:
    return relayed(node, who, "check-instance", {"request": {"check": "restore", "restore_id": restore_id}})


def checked(node, who: str, check: str, **fields) -> dict:
    return relayed(node, who, "check-config", {"request": {"check": check, **fields}})


# --------------------------------------------------------------------------- #
# A restore entry is its two servers' (N-10)
# --------------------------------------------------------------------------- #
def test_the_plan_of_an_entry_is_read_by_who_is_granted_both_its_servers(node):
    answer = plan(node, "dba", "A_TO_PG")

    assert answer["success"] is True, answer
    assert node.plans == ["A_TO_PG"]


def test_the_plan_of_an_entry_onto_another_server_is_refused_and_names_neither(node):
    answer = plan(node, "dba", "A_TO_B")

    assert (answer["success"], answer["refused"]) == (False, "refused_grant") and node.plans == []
    assert "SQL-B" not in answer["error"] and "SQL-A" not in answer["error"]
    assert node.rows()[-1]["verdict"] == "refused_grant"


def test_an_entry_that_is_not_there_is_refused_in_the_same_words(node):
    assert plan(node, "dba", "NOT_THERE") == plan(node, "dba", "A_TO_B")


@pytest.mark.parametrize("restore_id", ["NO_TARGET", "TWICE"])
def test_an_entry_whose_servers_cannot_all_be_granted_is_refused(node, restore_id):
    """One leaves its target out; the other is written twice, once of a server this user does not have."""
    assert plan(node, "dba", restore_id)["refused"] == "refused_grant" and node.plans == []


def test_an_entry_file_that_cannot_be_read_refuses(node):
    (node.data / "restore_config.json").write_text("{ not json", encoding="utf-8")

    assert plan(node, "dba", "A_TO_PG")["refused"] == "refused_grant" and node.plans == []


def test_nobody_reads_a_plan_who_could_not_before(node):
    """The entry's servers are asked for on top of this node's own record, never in place of it."""
    assert plan(node, "both", "A_TO_PG")["refused"] == "refused_grant" and node.plans == []


def test_the_admin_reads_every_plan_as_before(node):
    for restore_id in ("A_TO_B", "NO_TARGET", "NOT_THERE"):
        assert plan(node, "boss", restore_id)["success"] is True, restore_id
    assert node.plans == ["A_TO_B", "NO_TARGET", "NOT_THERE"], "what an entry lacks, restore-workflow says"


def test_a_restore_is_still_started_by_the_admin_alone(node):
    R.user_upsert(node.store, user("dba", 50, grants=[
        grant(["check-instance"], server_id=["0"]), grant(["check-instance", "run-restore"], server_id=["SQL-A", "PG-A"])]),
        by="test")

    answer = relayed(node, "dba", "run-restore", {"request": {"operation": "entry", "restore_id": "A_TO_PG", "dry_run": True}})
    assert answer["refused"] == "refused_node_host" and node.plans == []


# --------------------------------------------------------------------------- #
# The logins of the configuration are asked for the servers one reaches (R-09)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("check, command", [("secrets", "check-secret"), ("credentials", "check-credentials")])
def test_the_checks_of_logins_are_asked_only_of_the_servers_the_user_reaches(node, check, command):
    checked(node, "files", check)
    checked(node, "boss", check)

    (first, theirs), (second, admins) = node.sent
    assert (first, second) == (command, command)
    assert theirs["server_ids"] == ["0", "SQL-A"], "the command signs in to no other server"
    assert "server_ids" not in admins, "the admin's check is of every one, as before"


def test_nobody_states_the_servers_of_that_check_over_mcp(node):
    answer = checked(node, "files", "secrets", server_ids=["SQL-B"])

    assert answer["success"] is False and "server_ids" in answer["error"] and node.sent == []


def test_a_file_is_compared_with_the_stored_secrets_by_the_admin_alone(node):
    assert checked(node, "files", "secret-literals", paths=["runtime/output/guess.txt"])["refused"] == "refused_level"
    assert node.sent == []
    assert checked(node, "boss", "secret-literals", store="data/encrypted_secret_text.json")["success"] is True
    assert node.sent[-1][1]["store"] == "data/encrypted_secret_text.json", "the admin names another store as before"


# --------------------------------------------------------------------------- #
# A secret file is not hashed and not listed (N-12)
# --------------------------------------------------------------------------- #
def hashed(*paths: str) -> dict:
    files = [{"path": path, "sha256": "a" * 64, "size_bytes": 10 + index, "mtime_utc": "2026-12-23T00:00:00Z"}
             for index, path in enumerate(paths)]
    return command_answer("file-checksum", files=files, file_count=len(files), listed=len(files),
                          bytes_total=sum(item["size_bytes"] for item in files))


def test_the_hash_of_a_secret_file_is_refused_below_the_admin_level(node):
    asked = {"view": "sha256", "timeout_seconds": 60}
    for paths in (["/app/data/encrypted_secret_text.json"], ["/tmp/a.txt", "/root/.ssh/id_ed25519"]):
        answer = relayed(node, "files", "read-file", {"request": {**asked, "paths": paths}})
        assert answer["success"] is False and "no secret file is hashed" in answer["error"], paths
    assert node.sent == []
    assert relayed(node, "files", "read-file", {"request": {**asked, "paths": ["/tmp/a.txt"]}})["success"] is True
    assert relayed(node, "boss", "read-file", {"request": {
        **asked, "paths": ["/app/data/encrypted_secret_text.json"]}})["success"] is True, "the admin compares two nodes' stores"


def test_a_folder_is_hashed_without_the_secret_files_in_it(node):
    node.answers["file-checksum"] = hashed("/srv/a.txt", "/srv/server.key", "/srv/b.txt")
    asked = {"request": {"view": "sha256", "timeout_seconds": 60, "folder": "/srv"}}

    theirs, admins = relayed(node, "files", "read-file", asked), relayed(node, "boss", "read-file", asked)

    assert [item["path"] for item in theirs["data"]["files"]] == ["/srv/a.txt", "/srv/b.txt"]
    assert (theirs["data"]["file_count"], theirs["data"]["bytes_total"]) == (2, 22), "no total gives the third one's size"
    assert "1 secret file" in theirs["warning"] and "server.key" not in json.dumps(theirs)
    assert len(admins["data"]["files"]) == 3 and "warning" not in admins


def test_a_failure_that_stopped_at_a_secret_file_does_not_name_it(node):
    node.answers["file-checksum"] = {"success": False, "operation": "file-checksum", "error_kind": "error",
                                     "error": "hashing on db1 failed: /srv/.ssh/id_rsa: Permission denied"}

    answer = relayed(node, "files", "read-file", {"request": {"view": "sha256", "timeout_seconds": 60, "folder": "/srv"}})
    assert "id_rsa" not in json.dumps(answer) and "Permission denied" in answer["error"]


def test_a_listing_leaves_the_secret_files_out_and_says_how_many(node):
    names = ["/srv/a.txt", "/srv/ssh_keys/worker", "/srv/.env"]
    node.answers["list-files"] = command_answer("list-files", listed=3, files=[
        {"path": name, "type": "file", "size_bytes": 5, "mtime_utc": "2026-12-23T00:00:00Z"} for name in names])
    asked = {"request": {"view": "folder", "folder": "/srv", "timeout_seconds": 60}}

    theirs, admins = relayed(node, "files", "list-files", asked), relayed(node, "boss", "list-files", asked)

    assert [entry["path"] for entry in theirs["data"]["files"]] == ["/srv/a.txt"], theirs
    assert theirs["data"]["listed"] == 1
    assert "2 secret file" in theirs["warning"] and "worker" not in json.dumps(theirs)
    assert len(admins["data"]["files"]) == 3 and "warning" not in admins


@pytest.mark.parametrize("command, data, left", [
    ("smb-list", {"count": 2, "files": [{"name": "a.txt", "size_bytes": 1}, {"name": "id_rsa", "size_bytes": 2}]},
     {"count": 1, "files": [{"name": "a.txt", "size_bytes": 1}]}),
    ("prune-backup-files", {"reclaimable_bytes": 9, "obsolete_paths": ["/b/a.bak", "/b/secrets/c.bak"], "obsolete": [
        {"path": "/b/a.bak", "size_bytes": 4}, {"path": "/b/secrets/c.bak", "size_bytes": 5}]},
     {"reclaimable_bytes": 4, "obsolete_paths": ["/b/a.bak"], "obsolete": [{"path": "/b/a.bak", "size_bytes": 4}]}),
], ids=["a share's folder", "a retention's plan"])
def test_every_view_of_a_listing_leaves_them_out(command, data, left):
    answer = M.without_secret_files(command, {"success": True, "operation": command, "metrics": {"files": 2}, "data": data})

    assert answer["data"] == left and "1 secret file" in answer["warning"] and "metrics" not in answer


def test_a_command_that_lists_no_file_is_answered_whole():
    envelope = {"success": True, "operation": "run-cmd", "data": {"stdout": "/root/.ssh/id_rsa"}}
    assert M.without_secret_files("run-cmd", envelope) is envelope


@pytest.mark.parametrize("folder", ["/app/data/ssh_keys", "/root/.ssh/", "C:\\Users\\a\\.ssh", "C:\\Users\\a\\.ssh. "])
def test_a_folder_of_keys_is_not_listed_below_the_admin_level(node, folder):
    asked = {"request": {"view": "folder", "folder": folder.strip(), "timeout_seconds": 60}}

    answer = relayed(node, "files", "list-files", asked)
    assert answer["success"] is False and "no secret file is named" in answer["error"] and node.sent == []
    assert relayed(node, "boss", "list-files", asked)["success"] is True


# --------------------------------------------------------------------------- #
# A file is what it is, not how it is spelled (N-11)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("path", [
    "C:\\Users\\a\\id_rsa.", "C:\\Users\\a\\id_rsa ", "C:\\Users\\a\\id_rsa. .", "C:\\Users\\a\\id_rsa::$DATA",
    "C:\\Users\\a\\id_rsa:any:$DATA", "C:/Users/a/.ssh./work", "C:\\Users\\a\\.ssh::$INDEX_ALLOCATION\\work", "\\\\srv\\c$\\server.KEY.",
    "\\\\?\\C:\\Users\\a\\id_rsa", "C:id_rsa", "data/encrypted_secret_text.json.", "data\\ssh_keys\\worker",
])
def test_windows_other_spellings_of_a_secret_file_are_that_file(path):
    assert M.is_secret_file(path)


@pytest.mark.parametrize("path", ["C:\\backup\\APPDB_FULL.bak", "/srv/id_rsa.pub", "/var/log/a:b.log", "C:\\", "//srv/share/keys.txt", "", "."])
def test_an_ordinary_file_stays_one(path):
    assert not M.is_secret_file(path) and not M.short_name(path)


@pytest.mark.parametrize("path", ["C:\\Users\\a\\ID_ED2~1", "C:\\Users\\a\\SSH~1\\work", "\\\\srv\\c$\\ENCRYP~1.JSO", "D:/keys/SERVER~2.KEY"])
def test_a_short_name_on_another_machine_is_refused_to_the_admin_too_saying_to_write_the_name(node, path):
    """Only the admin reads a file of another machine this way: below that level a request states no machine."""
    answer = relayed(node, "boss", "read-file", {"request": {"view": "content", "host": {"host": "192.0.2.10"}, "path": path}})

    assert answer["success"] is False and node.sent == []
    assert "write its full name" in answer["error"] or M.is_secret_file(path), answer


def test_a_tilde_in_a_linux_name_is_a_name(node):
    relayed(node, "boss", "read-file", {"request": {"view": "content", "host": {"host": "192.0.2.10"}, "path": "/var/log/app~1.log"}})
    assert [command for command, _request in node.sent] == ["read-file"]


def _linked(link: Path, folder: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(folder), str(link))
    else:
        link.symlink_to(folder, target_is_directory=True)


def test_a_link_on_this_node_is_read_as_what_it_leads_to(node):
    keys = node.data / "ssh_keys"
    keys.mkdir()
    (keys / "worker").write_text("a key", encoding="utf-8")
    _linked(node.root / "plain", keys)

    answer = relayed(node, "boss", "read-file", {"request": {"view": "content", "path": str(node.root / "plain" / "worker")}})
    assert answer["success"] is False and "it is a secret file" in answer["error"] and node.sent == []


@pytest.mark.skipif(sys.platform != "win32", reason="a C: path is another machine's on a POSIX node: refused unresolved")
def test_a_short_name_on_this_node_is_resolved_to_the_file_it_stands_for(tmp_path, monkeypatch):
    """As Windows' disk answers it: the first is the secret store's, the second a file like any other, the third nobody's."""
    disk = {"ENCRYP~1.JSO": "encrypted_secret_text.json", "ALONGO~1.TXT": "a long ordinary name.txt"}
    monkeypatch.setattr(mcp_calls.os.path, "realpath", lambda path: str(Path(path).parent / disk.get(Path(path).name, Path(path).name)))

    said = {name: mcp_calls.secret_file_refusal(f"C:\\dbabrain\\{name}", on_node=tmp_path) for name in (*disk, "NOBODY~1.TXT")}
    assert said["ENCRYP~1.JSO"] == "it is a secret file" and said["ALONGO~1.TXT"] == ""
    assert "write its full name" in said["NOBODY~1.TXT"]


@pytest.mark.skipif(not Path("C:/PROGRA~1").is_dir(), reason="a Windows disk that keeps 8.3 names")
def test_this_disks_own_short_names_are_resolved(tmp_path):
    assert mcp_calls.secret_file_refusal("C:\\PROGRA~1\\a.txt", on_node=tmp_path) == ""


def test_a_name_that_cannot_be_resolved_is_refused(tmp_path, monkeypatch):
    def broken(_path):
        raise OSError("a device that is not there")

    monkeypatch.setattr(mcp_calls.os.path, "realpath", broken)
    assert "cannot be resolved" in mcp_calls.secret_file_refusal("runtime/output/a.txt", on_node=tmp_path)


def test_a_root_that_stands_under_a_folder_called_secrets_still_reads_its_own_files(tmp_path):
    root = tmp_path / "secrets" / "dbabrain"
    (root / "runtime").mkdir(parents=True)
    assert mcp_calls.secret_file_refusal("runtime/a.txt", on_node=root) == ""
    assert mcp_calls.secret_file_refusal("data/ssh_keys/worker", on_node=root) == "it is a secret file"


@pytest.mark.parametrize("path", ["runtime/output/.. /data/a.json", "runtime/output/a.", "runtime/output/a ", "runtime/output/x. /a"])
def test_an_output_folder_takes_no_name_windows_reads_as_another(path):
    assert not M.in_output_folder(path)


@pytest.mark.parametrize("remote", ["D:\\dbabrain\\data\\users.json.", "D:/dbabrain/data/users.json::$DATA", "D:\\dbabrain\\data\\MCP_TO~1.JSO"])
def test_a_config_file_by_another_spelling_is_still_the_nodes(node, remote):
    R.user_upsert(node.store, user("sender", 80, grants=[grant(["send-file"], server_id=["WIN-HOST"])]), by="test")
    R.tie_account(node.store, "sender", "sender@example.org", by="test", now=datetime.now(timezone.utc) - timedelta(days=2))
    node.node.users().accounts_answered([{"account": "sender@example.org", "tunnel_key_seconds": 1209600}])

    answer = relayed(node, "sender", "send-file", {"request": {
        "operation": "file", "server_id": "WIN-HOST", "local_path": "runtime/output/a.json", "remote_path": remote}})
    assert answer["refused"] == "refused_config_file" and node.sent == []


def test_a_caller_that_does_not_say_who_asks_is_held_as_below_the_admin(tmp_path):
    settings = M.parse_mcp_tools(dict(M.DEFAULTS))
    from dbabrain.lib import shared_objects

    with pytest.raises(mcp_calls.McpToolError, match="no secret file is hashed"):
        COMMAND_CALL(settings, M.command_entries(shared_objects.load()), set(), "file-checksum",
                     {"paths": [os.fspath(tmp_path / "id_rsa")]}, data_dir=tmp_path, secrets=dict, spawn=None)
