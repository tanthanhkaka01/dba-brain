"""What a console account may change without being an admin is said file by file, and nothing is open by being forgotten.

The console asks an admin and their password for a change to what runs or who may run it. Which changes those are was two
lists written on 2026-09-28, and the review of 2026-12-22 (ORD 572, N-03) read what had been left out of them since: an edit
account (level 50) could point the bot's ``api_url`` at a machine of its own and be handed the bot's token, switch the MCP's
protections off, or move a server's ``ip`` so its stored login went elsewhere. Four field names in the lists no longer
existed, so what replaced them was open too. A list cannot say what is missing from it - these tests do: every file of the
catalogue is in exactly one list, every field named exists, and a file in none is asked for like a permission file.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from dbabrain.lib import config_exec_fields as F
from dbabrain.lib import shared_objects

PACKAGE = Path(F.__file__).resolve().parents[1]
CATALOGUE = json.loads((PACKAGE / "db" / "catalogue" / "config_catalog.json").read_text(encoding="utf-8"))
EDITABLE = sorted({str(source["file"]) for source in CATALOGUE["config_sources"]})
REFERENCE = shared_objects.load(PACKAGE / "common" / "catalogue")


def declared_fields(file_name: str) -> set[str]:
    """The fields the reference declares for the records of ``file_name`` themselves - not of a block inside one."""
    fields: set[str] = set()
    for item in REFERENCE:
        for site in item.get("used_in") or []:
            if str(site.get("file")) == file_name and re.fullmatch(r"[\w.]+(\[\])?", str(site.get("path") or "")):
                fields |= {str(field["field"]) for field in item.get("fields") or []}
    return fields


@pytest.mark.parametrize("file_name", EDITABLE)
def test_every_file_the_console_edits_is_in_exactly_one_list(file_name):
    lists = [name for name, held in (("EXEC_FIELDS", F.EXEC_FIELDS), ("PRIVILEGE_FILES", F.PRIVILEGE_FILES),
                                     ("OPEN_FILES", F.OPEN_FILES)) if file_name in held]

    assert len(lists) == 1, f"{file_name} is in {lists or 'no list'} of lib/config_exec_fields.py - say which one, and why"


def test_no_list_names_a_file_the_console_does_not_edit():
    assert set(F.EXEC_FIELDS) | F.PRIVILEGE_FILES | set(F.OPEN_FILES) == set(EDITABLE)


@pytest.mark.parametrize("file_name", sorted(F.EXEC_FIELDS))
def test_every_field_named_is_one_the_records_have(file_name):
    known = declared_fields(file_name)

    assert known, f"the reference describes no record of {file_name}"
    assert F.EXEC_FIELDS[file_name] <= known, f"no such field: {sorted(F.EXEC_FIELDS[file_name] - known)}"


def test_every_open_file_says_why():
    assert all(why.strip() for why in F.OPEN_FILES.values())


def test_a_file_in_no_list_is_asked_for_like_a_permission_file():
    assert F.sensitive_changes("a_file_added_tomorrow.json", {"a": 1}, {"a": 2}) == ["a_file_added_tomorrow.json (permissions)"]
    assert F.retiring_needs_admin("a_file_added_tomorrow.json")


@pytest.mark.parametrize("file_name, before, after, changed", [
    ("telegram_config.json", {"api_url": "https://api.telegram.org"}, {"api_url": "https://bot.example"},
     ["telegram_config.json (permissions)"]),
    ("mcp_tools.json", {"security_level": "signed"}, {"security_level": "account"}, ["mcp_tools.json (permissions)"]),
    ("db_instances.json", {"server_id": "A", "ip": "192.0.2.1"}, {"server_id": "A", "ip": "192.0.2.9"}, ["ip"]),
    ("db_instances.json", {"server_id": "A", "note": "x"}, {"server_id": "A", "note": "y"}, []),
    ("db_instances.json", {"server_id": "0", "host_server_id": "H"}, {"server_id": "0", "host_server_id": "OTHER"},
     ["host_server_id"]),
    ("sql_targets.json", {"server_id": "A", "active": True}, {"server_id": "B", "active": True}, ["server_id"]),
    ("sql_targets.json", {"server_id": "A", "active": True}, {"server_id": "A", "active": False}, []),
    ("sql_commands.json", {"final_script_paths": ["a.sql"]}, {"final_script_paths": ["b.sql"]}, ["final_script_paths"]),
    ("telegram_support_commands.json", {"command_type": 100}, {"command_type": 1}, ["command_type"]),
    ("restore_config.json", {"cleanup_retention": 864000}, {"cleanup_retention": 1}, ["cleanup_retention"]),
    ("reports_config.json", {"restart_notice_hours": 1}, {"restart_notice_hours": 2}, []),
    ("app_commands.json", {"command_text": "a"}, ["command_text"], ["app_commands.json (not a record)"]),
], ids=["the bot's address", "the MCP's protections", "a server's address", "a server's note", "the node's own host",
        "where a SQL task runs", "a SQL task switched off", "a task's last script", "a bot command's level",
        "how long backups are kept", "a page's setting", "no record at all"])
def test_what_a_change_asks_for(file_name, before, after, changed):
    assert F.sensitive_changes(file_name, before, after) == changed


def test_a_path_before_the_file_name_changes_nothing():
    assert F.sensitive_changes("data\\mcp_tools.json", None, {"enabled": True}) == ["mcp_tools.json (permissions)"]
    assert F.sensitive_changes("data/reports_config.json", None, {"a": 1}) == []


def test_retiring_asks_for_a_permission_file_and_not_for_what_would_only_stop_running():
    assert F.retiring_needs_admin("telegram_groups.json") and F.retiring_needs_admin("telegram_users.json")
    assert not F.retiring_needs_admin("app_commands.json") and not F.retiring_needs_admin("sla_policies.json")
