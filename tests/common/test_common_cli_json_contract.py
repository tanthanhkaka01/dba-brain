"""Every ``dbabrain.common.cli`` command takes one JSON object, and that is checked, not trusted.

The contract exists so that a config file, a Telegram action and a shell caller can pass the
same payload through untranslated — it is the shape ``data/*.json`` already has. A command
that takes flags instead cannot be driven from any of the three without someone writing a
translation layer, and a translation layer is where the arguments start to differ.

It was written down long before it was enforced, and by the 2026-08-06 audit six of the
twenty-two commands did not follow it. Prose does not hold a contract; this file does. A new
command is covered automatically — it is discovered from the dispatcher, so adding one
without the object form fails here rather than a year later.

Only the read side is exercised: each command must accept ``<json>``, ``@file`` and ``-``,
and must refuse a JSON array. What the command then *does* is its own module's tests — these
would otherwise need a live database, a host over SSH, or a Telegram token.
"""

from __future__ import annotations

import json
import re

import pytest

from dbabrain.common import cli


#: Commands that mutate something real. They are asked for their parse behaviour only, with
#: a payload guaranteed to fail validation before anything is touched.
ALL_COMMANDS = [
    # `telegram-group` / `telegram-route` were removed from this list on 2026-08-15: both moved to
    # `dbabrain.telegram.cli` when the routing settings went back to their owner, and neither name
    # has reached a handler here since. They still *passed* every case below — an unknown command
    # falls through to `config_admin.main`, whose JSON-request branch rejects the malformed payload
    # before argparse ever sees the name. A parametrization that passes for a command that does not
    # exist is worse than no coverage: it reports a contract being kept by nothing.
    "add-sql", "metric-toggle", "list-targets",
    # 0.24.0: the tool root's own commands, moved from the root package (rules R41).
    "init", "guide", "encrypt-secret", "export-data", "import-data",
    "run-sql", "run-cmd", "rotate-password",
    "check-secret", "check-identifiers", "check-secret-literals",
    "lift-example", "build-showcase", "instance-add",
    # 2026-09-14. Beside instance-add and shaped like it, including on the question of forms:
    # `password` is one of three ways to give the login (`password_ref` and ssh key auth are the
    # others), so the request has a perfectly ordinary shape with no secret in it and there is
    # nothing to gain from making it stdin-only.
    "remote-credential-add",
    # 2026-09-18. Two commands rather than one because they are two decisions - what a SQL
    # task runs, and where - and the second is what lets one command serve three targets.
    "sql-command-add", "sql-target-add",
    # 2026-09-22. The first command that edits an app command. `set` and not `add`: the nine records
    # correspond to code that exists, so it changes a schedule and refuses to invent a tenth.
    "app-command-set",
    "probe-host", "self-status", "metric-severity", "trace-session",
    # 2026-10-19. An instance switched on or off for every app; there was no command for it.
    "instance-active",
    # 2026-10-19. A collector script's inputs on one instance; the .251 PostgreSQL lab lacked one.
    "metric-env",
    # 0.41.0, 1.391: retiring a server, one record per call, the leaf first - each refused while named.
    "entry-remove", "credential-remove", "instance-remove", "report-server-remove",
    "inventory-summary", "list-backup-files",
    "pack-backup", "pull-file", "push-file",
    # 0.34.0 (1.210): hash files where they are - a backup, a restore's copy, the scrub.
    "file-checksum",
    # 2.4.0.1: which build this is - the package's files measured, what a node states to dbabrain.dev.
    "build-digest",
    # 0.34.0 (1.240): copy named files host to host, removing nothing - the repository copy.
    "copy-files",
    # 0.34.0 (1.238): stop a running backup - its process tree on the host first, then its sessions.
    "backup-stop",
    "restore-full", "restore-diff", "restore-log", "restore-key", "restore-metadata",
    "verify-restore",
    "fetch-file", "send-file", "pack-files", "relay-file",
    "host-facts", "host-service", "host-restart",
    # 2.89.57 (1.558): the OS updates a host is waiting for - list, or install as SYSTEM.
    "host-updates",
    "shrink-log", "kill-spid", "start-job", "disable-job",
    # The gate without an operation attached, for a caller whose work is not in `common`.
    "authorize",
    # 0.24.0: one question on the terminal, for an app that may not import `confirm` (rules R03).
    "ask",
    "sqlserver-precheck", "sqlserver-apply-cu", "sqlserver-verify-build",
    # Uncovered until the drift guard below learned to read `argv[0] in {...}`: these three and the
    # two delete commands were dispatched in that form and checked by nothing.
    "sqlserver-export-instance", "sqlserver-replay-instance", "sqlserver-verify-instance",
    "delete-file", "delete-files", "backup-database", "prune-backup-files",
    # 0.37.0: ONE file whose every fact is stated and true on the host, or ONE empty folder.
    "delete-verified-file", "delete-empty-folder",
    # 0.37.0: the same, for a list - each item its own facts and its own script, over one connection.
    "delete-verified-files", "delete-empty-folders",
    # 0.37.0: one small file's bytes, proven on arrival - a backup certificate for the vault.
    "read-file",
    # 0.37.0: every entry under a folder, its kind and bytes, no hash - the repository check.
    "list-files",
    # 0.37.0: one backup file encrypted with age at the repository, then proven by decrypting it.
    "encrypt-file", "verify-encrypted-file", "fetch-decrypted-file", "decrypt-on-host",
    "list-databases", "list-schemas", "list-jobs", "create-table-from-xlsx",
    # 1.1.0, 1.421: a table, an object's source, the activity, a plan.
    "table-info", "object-source", "db-activity", "query-plan",
    "copy-schema", "compare-databases", "db-status",
    # 2026-09-19. The shared config objects, answerable from outside Python: what a field means,
    # whether a schedule is due, and whether the estate's own files obey the reference.
    "describe-object", "due-check", "check-objects", "check-references",
    # 2026-09-23. Stage C of one name per concept: move data/*.json to the standard field names.
    "standardize-field-names", "upgrade-config",
    # 0.24.0: back from the root package (rules R41) - its two resolvers are lib's now.
    "check-credentials",
    # 1.0.0 (1.410): one SSH private key encrypted, its passphrase into the store - no secret in the request.
    "seal-ssh-key",
    # 2.0.0 (1.500): a tool root's files sealed with age one by one, and opened - paths in, paths and hashes out.
    "sealed-file",
    # 1.0.0: this node's dbabrain key - the key arrives from dbabrain.dev, never in the request.
    "key-request", "key-renew", "key-status",
    # Left this file on 2026-08-15 and covered elsewhere now, for the same reason in each case —
    # they were not shared-layer work:
    #   queue-telegram-message, ops-status, restore-drill-status
    #                        -> dbabrain/db/cli.py, see tests/db/test_db_cli_json_contract.py
    #                           (they open the runtime store, which ORD 01 owns)
    # Leaving them listed here would not have failed: an unknown command falls through to
    # `config_admin.main`, whose JSON branch rejects the payload before argparse sees the name.
]

#: Commands whose request carries a SECRET, and which therefore take the JSON object on stdin only.
#: Still one JSON object, still the same parser — but inline puts the secret in argv, readable by
#: every process on the machine, and `@file` is the plaintext on disk the command exists to avoid.
#: Listed apart rather than dropped: an exception to a contract is only safe while it is visible
#: and has checks of its own (below), and the drift guard counts these too.
STDIN_ONLY_COMMANDS = [
    "secret-set",       # 2026-09-11: one secret into the encrypted store, never in clear
    "secret-remove",    # 0.40.0: one secret out, proven by its value - which is why it is stdin
    "ai-key",           # 0.39.0: the AI assistant's key - stdin, or the prompt when bare on a terminal
    # 0.23.0, moved from the sre app: a database password and one or two SSH passwords, resolved
    # by the caller, travel in the request.
    "create-db-docker",
    "move-db-docker",
    # 0.24.0: the metrics app's execution for one target - its password and the secrets it names.
    "metric-batch",
    # 0.23.0 (1.38): the SMB restore's sqlcmd batches - a SQL password and a host password.
    "run-sqlcmd",
    # 0.23.0 (1.48): a restore's copy and staging cleanup, split out of the app - SSH passwords
    # for one or both hosts.
    "backup-chain",
    "copy-backup-dir",
    # 0.38.0: what replaced it - a staging made ready, then finished; copy-files carries the bytes.
    "prepare-staging",
    "finish-staging",
    "prune-staged-backups",
    # 0.24.0: a Windows share, reached through common.cli rather than by the backup app (R10) -
    # every request carries the share's password.
    "smb-list",
    "smb-get",
    "smb-delete",
    "smb-credential",
]


def test_the_command_list_matches_the_dispatcher() -> None:
    """A command added to the CLI but not to this file would otherwise skip every check.

    Both dispatch forms are read. The guard used to see only ``if argv[0] == "x"`` and carried a
    hardcoded list for the one ``in {...}`` branch that existed — so every later command written
    that way was invisible to it, which is exactly how ``delete-file`` and ``delete-files`` were
    added and covered by nothing. A guard with a shape it cannot see is not a guard.
    """
    source = (cli.__file__ and open(cli.__file__, encoding="utf-8").read()) or ""
    dispatched: set[str] = set()
    # `== "x"` and `in {"a", "b"}` alike, and a set spanning several lines, because that is how the
    # dispatcher is actually written.
    for branch in re.finditer(r'if argv\[0\] (?:==|in) (\{[^}]*\}|"[a-z0-9-]+")', source):
        # A command begins with a letter or a digit: `--help` is asked of the CLI, not a command of it.
        dispatched |= set(re.findall(r'"([a-z0-9][a-z0-9-]*)"', branch.group(1)))
    missing = sorted(dispatched - set(ALL_COMMANDS) - set(STDIN_ONLY_COMMANDS))
    assert not missing, f"New common CLI command(s) not covered by the JSON contract test: {missing}"


@pytest.mark.parametrize("command", ALL_COMMANDS)
def test_a_json_array_is_refused_by_every_command(command: str, capsys) -> None:
    """An array root is a malformed request and must be named as one.

    ``telegram-route '[1,2]'`` used to resolve a notify level literally named ``[1,2]`` and
    answer ``alert: false`` — indistinguishable from the real answer for a level that is
    configured not to notify.
    """
    code = cli.main([command, "[1, 2]"])
    output = capsys.readouterr()
    combined = output.out + output.err
    assert code != 0 or "must be a JSON object" in combined, (
        f"{command} accepted a JSON array root: exit={code} output={combined[:200]!r}"
    )
    assert "must be a JSON object" in combined, (
        f"{command} refused an array without saying why: {combined[:200]!r}"
    )


@pytest.mark.parametrize("command", ALL_COMMANDS)
def test_malformed_json_is_reported_as_malformed_json(command: str, capsys) -> None:
    code = cli.main([command, "{not json"])
    combined = "".join(capsys.readouterr())
    assert code != 0
    assert "not valid JSON" in combined, (
        f"{command} did not report a JSON syntax error: {combined[:200]!r}"
    )


@pytest.mark.parametrize("command", ALL_COMMANDS)
def test_a_missing_request_file_is_reported_by_path(command: str, tmp_path, capsys) -> None:
    """``@file`` must be a real form, not something that falls through to inline parsing."""
    missing = tmp_path / "no_such_request.json"
    code = cli.main([command, f"@{missing}"])
    combined = "".join(capsys.readouterr())
    assert code == 2, f"{command} did not exit 2 for a missing @file (exit={code})"
    assert "Request file not found" in combined and missing.name in combined


@pytest.mark.parametrize("command", ALL_COMMANDS + STDIN_ONLY_COMMANDS)
def test_stdin_is_read_for_the_dash_form(command: str, stdin_holding, capsys) -> None:
    """``-`` must read stdin. An array on stdin proves the payload was read from there."""
    stdin_holding(json.dumps([1, 2]))
    cli.main([command, "-"])
    combined = "".join(capsys.readouterr())
    assert "must be a JSON object" in combined, (
        f"{command} did not read its request from stdin: {combined[:200]!r}"
    )


@pytest.mark.parametrize("command", STDIN_ONLY_COMMANDS)
def test_a_stdin_only_command_reports_malformed_json_on_stdin(command: str, stdin_holding,
                                                              capsys) -> None:
    stdin_holding("{not json")
    code = cli.main([command, "-"])
    combined = "".join(capsys.readouterr())
    assert code != 0 and "not valid JSON" in combined


@pytest.mark.parametrize("command", STDIN_ONLY_COMMANDS)
@pytest.mark.parametrize("form", ['{"ref": "X", "value": "secret"}', "@request.json"])
def test_a_stdin_only_command_refuses_the_other_forms_and_says_why(command: str, form: str,
                                                                  capsys) -> None:
    """Refused before anything is parsed, with the reason — not a generic parse error, which
    would send the caller looking for a typo in JSON that was fine."""
    code = cli.main([command, form])
    combined = "".join(capsys.readouterr())
    assert code != 0
    assert "stdin" in combined, f"{command} refused {form!r} without naming stdin: {combined[:200]!r}"
