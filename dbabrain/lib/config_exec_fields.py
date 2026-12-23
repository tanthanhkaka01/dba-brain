"""Which console-editable config decides what runs, who may run it, or where a stored secret goes.

A console account at `min_level_edit` (default 50) could rewrite `app_commands.command_text`, and
the daemon ran it with `shell=True` within a second, as the worker - which holds the passphrase to
every credential in the estate (review 0.25.0, F9.1). Combined with an XSS or a look-alike login,
that was code execution for anyone able to name a database on a monitored server.

Two kinds of change are therefore set apart, and the console asks more of them (admin level and
the user's password, re-entered): a change to a field that names something to execute or a host
to execute it on, and any change to a file that grants permissions.

**Every file the console edits is in one of three lists (2.7.0.60, ORD 572 N-03).** The two lists of
0.25.0 named what was thought of then, and nothing said a file was missing: the same account could
point the bot's `api_url` at a host of its own and be handed the bot's token, switch the MCP's
protections off in `mcp_tools.json`, or move a server's `ip` so its stored login went to another
machine. Some of the names had also stopped existing (`final_script_files`, a restore's `source`).
So a file no edit account may change freely is no longer the one somebody remembered: an open file
says why it is open, a file in no list is asked for like a permission file, and
`tests/webhost/test_every_config_file_the_console_edits_is_judged.py` holds the three lists to the
catalogue and each field to the reference.
"""

from __future__ import annotations

import json
from typing import Any

__all__ = ["EXEC_FIELDS", "OPEN_FILES", "PRIVILEGE_FILES", "is_permission_file", "retiring_needs_admin", "sensitive_changes"]

#: Per file: the top-level record fields that name code, a script or SQL to run, the machine or the
#: login it runs with, or what is deleted or overwritten. Changing any other field of these files is
#: an edit like any other.
EXEC_FIELDS: dict[str, frozenset[str]] = {
    "app_commands.json": frozenset({"command_text", "working_dir", "node_role"}),
    # A stored login goes to the address the record gives; `dbabrain_node` says which machine is the
    # node's own, which decides what an MCP user below admin may do there.
    "db_instances.json": frozenset({"cmd_access", "sql_access", "server_id", "ip", "port", "db_type", "server_name",
                                    "instance_name", "service_name", "sid", "container_name",
                                    "default_credential_name", "sqlserver_driver", "sqlserver_tls_verify",
                                    "store_server_id", "host_server_id"}),
    "sql_commands.json": frozenset({"script_type", "script_path", "script_paths", "final_script_paths", "input",
                                    "input_type", "parameters", "autocommit"}),
    "sql_targets.json": frozenset({"sql_id", "server_id", "db_type", "service_name", "instance_name",
                                   "database_name", "credential_name", "sql_access", "output"}),
    # command_type is the level a person needs to run the command.
    "telegram_support_commands.json": frozenset({"action_config", "action_type", "command_type", "node_role"}),
    "metric_definitions.json": frozenset({"variants", "collector_type", "file", "grader", "collector_env", "target_env",
                                          "sql_settings", "host_fallback"}),
    "restore_config.json": frozenset({"script", "env", "env_secrets", "jobs", "server_id", "target_server_id",
                                      "target_container", "sql_runs_as", "action", "overwrite_existing",
                                      "restore_onto_source", "allow_production_target", "cleanup_retention",
                                      "offload_server_id", "offload_folder", "offload_encrypt",
                                      "offload_delete_source", "offload_retention", "offload_source_share",
                                      "offload_source_username", "offload_source_password_ref"}),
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
    "reports_config.json": "what the report pages show, and when they are built",
    "restore_drill_policy.json": "how often a restore is due",
    "sla_policies.json": "the objectives the SLA is judged by",
    "sqlserver_instance_policy.json": "what a copy of an instance's metadata leaves out; the copy itself asks an admin",
}


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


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
    old, new = before or {}, after if isinstance(after, dict) else {}
    return sorted(field for field in fields
                  if (field in old or field in new) and not _same(old.get(field), new.get(field)))


def retiring_needs_admin(source_file: str) -> bool:
    """Whether retiring a record of ``source_file`` asks for the password - the form shows the box for these."""
    return bool(sensitive_changes(source_file, None, None))
