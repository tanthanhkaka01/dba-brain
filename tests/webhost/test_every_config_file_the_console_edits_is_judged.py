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


#: What a server's `metrics` block holds, which the reference tells in the words of its `metrics` field.
METRICS_BLOCK = {"enabled", "metric_overrides", "disabled_collector_types", "severity_map", "severity_map_note", "off_notes",
                 "env_secrets", "collector_env", "sql_settings"}


def declared_fields(file_name: str) -> set[str]:
    """The fields the reference declares for the records of ``file_name`` themselves - not of a block inside one."""
    fields: set[str] = METRICS_BLOCK if file_name == "db_instances.json" else set()
    for item in REFERENCE:
        for site in item.get("used_in") or []:
            if str(site.get("file")) == file_name and re.fullmatch(r"(?:[\w.]+(?:\[\])?)?", str(site.get("path") or "")):
                fields = fields | {str(field["field"]) for field in item.get("fields") or []}
    return fields


#: The two files whose records decide the most: every field that is an edit like any other is said here, with why. One the
#: reference is given later is in neither list, and fails until somebody has judged it.
EDITS = {
    "db_instances.json": {
        "what it is called, and who it belongs to": {
            "site", "environment", "system", "owner", "note", "db_instance_name", "sort_order", "os", "major_version",
            "database_name", "database_names", "target_id"},
        "whether it is watched, and how loudly": {
            "active", "status_os", "status_db", "status_connect", "report_policy", "reports", "metrics", "enabled",
            "metric_overrides", "disabled_collector_types", "severity_map", "severity_map_note", "off_notes"},
    },
    "restore_config.json": {
        "its name, and the lists the entries stand in": {"backup_id", "restore_id", "note", "backups", "restores"},
        "whether, when and how loudly it runs": {"active", "time_window", "notify", "logging_on_run", "alert_on_warning",
                                                 "alert_on_error", "tier"},
        "how long a step may take, and how much it does at once": {
            "offload_copy_max_retry", "offload_copy_retry_interval_seconds", "offload_copy_timeout_seconds",
            "offload_files_per_pass", "offload_hash_timeout_seconds", "offload_retry_interval_seconds",
            "offload_run_timeout_seconds", "offload_smb_timeout_seconds", "offload_stall_seconds", "scrub_files_per_run",
            "late_hash_window_seconds", "unrecorded_recover_window_seconds", "checkdb_timeout_seconds", "checkdb_jobs"},
        "which of the files are copied, by what road, and what is checked": {
            "offload_scan", "offload_files_since", "offload_transfer", "offload_repository_check", "offload_encrypt_key_days",
            "oracle_rman_compression", "copy_file_patterns", "copy_recent_hours", "copy_selection", "copy_mode", "checkdb",
            "integrity", "space_check"},
    },
}


@pytest.mark.parametrize("file_name", sorted(EDITS))
def test_every_field_of_a_backup_and_of_a_server_is_judged(file_name):
    declared, edits = declared_fields(file_name), set().union(*EDITS[file_name].values())
    # What stands inside one of these is judged with the field that holds it.
    parts = {str(field["field"]) for item in REFERENCE
             if item["object"] in ("time_window", "integrity", "cmd_access", "sql_access") for field in item["fields"]}

    assert not edits & F.EXEC_FIELDS[file_name], "a field is an edit or asks for the password, not both"
    assert declared - F.EXEC_FIELDS[file_name] - edits - parts == set(), "say what a change of these may do"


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
    ("reports_config.json", {"restart_notice_hours": 1}, {"restart_notice_hours": 2}, []),
    ("app_commands.json", {"command_text": "a"}, ["command_text"], ["app_commands.json (not a record)"]),
], ids=["the bot's address", "the MCP's protections", "a server's address", "a server's note", "the node's own host",
        "where a SQL task runs", "a SQL task switched off", "a task's last script", "a bot command's level",
        "a page's setting", "no record at all"])
def test_what_a_change_asks_for(file_name, before, after, changed):
    assert F.sensitive_changes(file_name, before, after) == changed


BACKUP = {"backup_id": "B1", "server_id": "A", "active": True, "note": "nightly", "backup_dir": "/backup", "cleanup_retention": 864000,
          "jobs": [{"job": "full", "script": "assets/backup/full.sh", "env": {}}], "env_secrets": {}}
RESTORE = {"restore_id": "R1", "server_id": "A", "target_server_id": "LAB", "database_mappings": {"SALES": "SALES_TRY"}}


def _the_file(*, backup=None, restore=None, more=()):
    """`restore_config.json` as it is and as the console holds it: one record, every entry inside it."""
    return {"backup_restore": {"backups": [{**BACKUP, **(backup or {})}, *more], "restores": [{**RESTORE, **(restore or {})}]}}


@pytest.mark.parametrize("after, asked", [
    (_the_file(), []),
    (_the_file(backup={"note": "every night", "active": False, "offload_stall_seconds": 60}), []),
    (_the_file(backup={"server_id": "ELSEWHERE"}), ["server_id"]),
    (_the_file(backup={"env_secrets": {"X": "ANY_REF"}}), ["env_secrets"]),
    (_the_file(backup={"cleanup_retention": 60}), ["cleanup_retention"]),
    (_the_file(backup={"jobs": [{"job": "full", "script": "assets/backup/full.sh", "env": {"X": "1"}}]}), ["jobs"]),
    (_the_file(restore={"database_mappings": {"SALES": "PAYROLL"}}), ["database_mappings"]),
    (_the_file(more=[{**BACKUP, "backup_id": "B2"}]), ["backup_dir", "cleanup_retention", "env_secrets", "jobs", "server_id"]),
    ({"backup_restore": {"backups": {"0": {**BACKUP, "server_id": "ELSEWHERE"}}, "restores": [RESTORE]}},
     ["backup_dir", "cleanup_retention", "env_secrets", "jobs", "server_id"]),
    ({}, ["backup_dir", "cleanup_retention", "database_mappings", "env_secrets", "jobs", "server_id", "target_server_id"]),
], ids=["nothing", "a note, a switch, a limit", "the server", "a stored secret", "how long backups are kept", "a job's variables",
        "which database is written over", "one more backup", "a list turned into a record", "all of it gone"])
def test_a_field_counts_wherever_it_stands_in_the_record(after, asked):
    """The whole file is one record. Only its outermost field was compared, so nothing in it was ever asked for."""
    assert F.sensitive_changes("restore_config.json", _the_file(), after) == asked


@pytest.mark.parametrize("before, after, asked", [
    ({"dbabrain_node": {"server_id": "0", "store_server_id": "S"}}, {"dbabrain_node": {"server_id": "0", "store_server_id": "X"}},
     ["store_server_id"]),
    ({"metrics": {"enabled": True}}, {"metrics": {"enabled": False, "severity_map": {"DISK_FREE": {"WARNING": "OK"}}}}, []),
    ({"metrics": {"enabled": True}}, {"metrics": {"enabled": True, "env_secrets": {"X": "ANY_REF"}}}, ["env_secrets"]),
    ({"metrics": {}}, {"metrics": {"metric_overrides": {"OS_SERVICE_STATUS": {"collector_env": {"X": "1"}}}}}, ["collector_env"]),
    ({"pg_bin_dir": "/usr/pgsql/bin"}, {"pg_bin_dir": "/tmp/mine"}, ["pg_bin_dir"]),
], ids=["the node's store", "metrics off, a severity", "a secret for the collectors", "one metric's variables", "where programs are"])
def test_what_a_server_hands_its_scripts_is_asked_for(before, after, asked):
    assert F.sensitive_changes("db_instances.json", before, after) == asked


def test_a_path_before_the_file_name_changes_nothing():
    assert F.sensitive_changes("data\\mcp_tools.json", None, {"enabled": True}) == ["mcp_tools.json (permissions)"]
    assert F.sensitive_changes("data/reports_config.json", None, {"a": 1}) == []


def test_retiring_asks_for_a_permission_file_and_not_for_what_would_only_stop_running():
    assert F.retiring_needs_admin("telegram_groups.json") and F.retiring_needs_admin("telegram_users.json")
    assert not F.retiring_needs_admin("app_commands.json") and not F.retiring_needs_admin("sla_policies.json")
