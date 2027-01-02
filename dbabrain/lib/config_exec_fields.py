"""Which console-editable config decides what runs, who may run it, or where a stored secret goes.

A console account at `min_level_edit` (then 50) could rewrite `app_commands.command_text`, and
the daemon ran it with `shell=True` within a second, as the worker - which holds the passphrase to
every credential in the estate. Combined with an XSS or a look-alike login,
that was code execution for anyone able to name a database on a monitored server.

Two kinds of change are therefore set apart, and the console asks more of them (admin level and
the user's password, re-entered): a change to a field that names something to execute or a host
to execute it on, and any change to a file that grants permissions.

**Every file the console edits is in one of three lists.** The two lists of
0.25.0 named what was thought of then, and nothing said a file was missing: the same account could
point the bot's `api_url` at a host of its own and be handed the bot's token, switch the MCP's
protections off in `mcp_tools.json`, or move a server's `ip` so its stored login went to another
machine. Some of the names had also stopped existing (`final_script_files`, a restore's `source`).
So a file no edit account may change freely is no longer the one somebody remembered: an open file
says why it is open, a file in no list is asked for like a permission file, and
`tests/webhost/test_every_config_file_the_console_edits_is_judged.py` holds the three lists to the
catalogue and each field to the reference.

**A field counts wherever it stands in the record.** `restore_config.json` is one record, with every
backup and restore inside it, and only its outermost field was compared: an edit account rewrote what
the backups run, on which host, with which stored secret and when they are deleted, and was asked nothing.
"""

from __future__ import annotations

import json
from itertools import zip_longest
from typing import Any

__all__ = ["EXEC_FIELDS", "OPEN_FILES", "PRIVILEGE_FILES", "is_permission_file", "retiring_needs_admin", "sensitive_changes"]

#: Per file: the fields, at any depth of a record, that name code, a script or SQL to run, the machine or the
#: login it runs with, or what is deleted or overwritten. Changing any other field of these files is
#: an edit like any other.
EXEC_FIELDS: dict[str, frozenset[str]] = {
    "app_commands.json": frozenset({"command_text", "working_dir", "node_role"}),
    # A stored login goes to the address the record gives; `dbabrain_node` says which machine is the
    # node's own, which decides what an MCP user below admin may do there.
    "db_instances.json": frozenset({"cmd_access", "sql_access", "server_id", "ip", "port", "db_type", "server_name",
                                    "instance_name", "service_name", "sid", "container_name",
                                    "default_credential_name", "sqlserver_driver", "sqlserver_tls_verify", "sqlserver_encrypt",
                                    "store_server_id", "host_server_id",
                                    # Where a program is started from on the host, and which shell reads its script.
                                    "oracle_home", "pg_bin_dir", "pg_data_dir", "platform",
                                    # In `metrics`: what every script run on this host is handed, secrets included.
                                    "env_secrets", "collector_env", "sql_settings"}),
    "sql_commands.json": frozenset({"script_type", "script_path", "script_paths", "final_script_paths", "input",
                                    "input_type", "parameters", "autocommit"}),
    "sql_targets.json": frozenset({"sql_id", "server_id", "db_type", "service_name", "instance_name",
                                   "database_name", "credential_name", "sql_access", "output"}),
    # command_type is the level a person needs to run the command.
    "telegram_support_commands.json": frozenset({"action_config", "action_type", "command_type", "node_role"}),
    "metric_definitions.json": frozenset({"variants", "collector_type", "file", "grader", "collector_env", "target_env",
                                          "sql_settings", "host_fallback"}),
    # Everything else of it is what the pages show, and when they are built.
    "reports_config.json": frozenset({"dated_pages_retention_seconds"}),
    "restore_config.json": frozenset({"script", "env", "env_secrets", "jobs", "server_id", "target_server_id",
                                      "target_container", "sql_runs_as", "action", "overwrite_existing",
                                      "restore_onto_source", "allow_production_target", "cleanup_retention",
                                      "source_jobs_enabled",
                                      # Who may read the backups on their host, and what a run sets in RMAN for good.
                                      "backup_files_readable_by", "oracle_rman_configure",
                                      "offload_server_id", "offload_folder", "offload_encrypt",
                                      "offload_delete_source", "offload_retention", "offload_source_share",
                                      "offload_source_username", "offload_source_password_ref",
                                      "db_type", "server_metadata", "oracle_backup_method",
                                      "oracle_restore_method", "execution_mode",
                                      # What is deleted, and what a restore writes over.
                                      "retention_days", "target_retention_seconds", "backup_dir",
                                      "source_backup_host_dir", "target_backup_dir", "target_visible_dir",
                                      "full_backup_subdir", "staging_marker", "restore_from",
                                      "database_mappings", "restore_all_databases", "offload_enabled",
                                      "offload_copy_overwrite", "offload_source_keeps_newest_chain"}),
}

#: Files where every change is a change of who may do what, or of where a stored secret is sent:
#: levels, logins, the confirmation ladder, the console's and the MCP's own settings, the bot and the
#: chats it answers in, the assistant, where the store lives.
PRIVILEGE_FILES: frozenset[str] = frozenset({
    "telegram_users.json", "users.json", "emergency_operations.json", "webhost_config.json",
    "store_config.json", "data_files.json",
    "mcp_tools.json", "telegram_config.json", "bot_telegram.json", "telegram_groups.json", "ai_assist.json",
    "sre_config.json", "docker_db_connections.json",
})

#: Files an edit account changes with nothing more asked, each with why.
OPEN_FILES: dict[str, str] = {
    "backup_policy.json": "how old a backup may be before a page says so",
    "capacity_policy.json": "the thresholds of the capacity pages",
    "maintenance_policy.json": "the hours a host may be restarted in; the restart itself asks an admin",
    "metric_importance_overrides.json": "the order the pages show metrics in",
    "network_reservations.json": "the address ranges a lab may not use",
    "restore_drill_policy.json": "how often a restore is due",
    "sla_policies.json": "the objectives the SLA is judged by",
    "sqlserver_instance_policy.json": "what a copy of an instance's metadata leaves out; the copy itself asks an admin",
}


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def _changed_fields(fields: frozenset[str], before: Any, after: Any) -> set[str]:
    """The names of ``fields`` whose value differs, wherever they stand. What one side does not have is a change of
    every such field the other side has below it. The records of a list are compared by their place, so one put in or
    taken out in the middle is a change of those after it: it asks for more than it must, never for less."""
    if isinstance(before, dict) or isinstance(after, dict):
        old, new = before if isinstance(before, dict) else {}, after if isinstance(after, dict) else {}
        found = {name for name in fields & (set(old) | set(new)) if name not in old or name not in new
                 or not _same(old[name], new[name])}
        for name in (set(old) | set(new)) - fields:
            found |= _changed_fields(fields, old.get(name), new.get(name))
        # Not both a record: what the other side holds is a list, or nothing.
        return found | (_changed_fields(fields, before, None) if isinstance(before, list) else set()) \
            | (_changed_fields(fields, None, after) if isinstance(after, list) else set())
    old_items, new_items = before if isinstance(before, list) else [], after if isinstance(after, list) else []
    return {name for old_item, new_item in zip_longest(old_items, new_items)
            for name in _changed_fields(fields, old_item, new_item)}


def _file_name(source_file: str) -> str:
    return str(source_file or "").replace("\\", "/").rsplit("/", 1)[-1]


def _is_a_permission_file(name: str) -> bool:
    """A file of :data:`PRIVILEGE_FILES` - or one in no list: nobody has said an edit account may change it."""
    return name in PRIVILEGE_FILES or (name not in EXEC_FIELDS and name not in OPEN_FILES)


def is_permission_file(source_file: str) -> bool:
    """Whether *source_file* says who may do what or where a secret goes: the admin's to change, and to read."""
    return _is_a_permission_file(_file_name(source_file))


def sensitive_changes(source_file: str, before: dict[str, Any] | None, after: Any) -> list[str]:
    """What in this change needs the stronger check - empty when nothing does.

    ``before`` is the stored record (``None`` for a new one), ``after`` the submitted one (``None``
    for a retirement). Retiring a record that would run something removes it and can add nothing, so
    it needs no more; retiring one of a permission file does - it may be the rule that held somebody.
    """
    name = _file_name(source_file)
    if _is_a_permission_file(name):
        return [f"{name} (permissions)"]
    if after is None:
        return []
    fields = EXEC_FIELDS.get(name, frozenset())
    if fields and not isinstance(after, dict):
        return [f"{name} (not a record)"]
    return sorted(_changed_fields(fields, before, after))


def retiring_needs_admin(source_file: str) -> bool:
    """Whether retiring a record of ``source_file`` asks for the password - the form shows the box for these."""
    return bool(sensitive_changes(source_file, None, None))
