"""A `common.cli` command works from its request alone - so it runs by hand on an empty configuration.

The rule (R09 in docs/rules.md), as the operator put it on 2026-09-25: `common.cli` takes a JSON
request, does its work **entirely from that request**, and answers in JSON - so that it can be run
by hand on a node whose configuration is completely empty. Restated on 2026-09-26, it has two
kinds of command and no third: **a command whose job is reading or writing a configuration file
may do so** - registering a task, storing a secret, checking the reference, reporting this node -
and it too runs on an empty one: it creates the file, or says what is not configured yet; **a
command that takes input, works and answers never looks anything up in configuration**.

A scan of the imports cannot see that, so this guard runs the real CLI, in a subprocess, against two
roots that hold nothing a command could use:

* an **empty** root - no `config.json`, an empty `data/`;
* a **poisoned** root - `config.json` and every `data/*.json` present and unreadable (`{poison`). A
  loader that reads a missing file as empty hides a read on the empty root; here any read fails.

Every command is in one of three classes, and the default - a command named nowhere - is the
strictest: it works from the request.

Writing it found four commands answering a broken configuration with a traceback instead of the
envelope (`list-targets`, `sql-command-add`, `sql-target-add`, `lift-example`), three registrars
refusing an empty install because the file they were about to write did not exist yet (`add-sql`,
`sql-command-add`, `sql-target-add`), and `inventory-summary` answering `[Errno 2]`.
"""

from __future__ import annotations

import concurrent.futures
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import machine


REPO = Path(__file__).resolve().parents[2]
POISON = "{poison"
#: What a JSON loader says about the poison. An answer carrying it read a configuration file.
POISON_READ = "Expecting property name enclosed in double quotes"


def _commands() -> list[str]:
    spec = importlib.util.spec_from_file_location("contract", REPO / "tests" / "common" / "test_common_cli_json_contract.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return sorted(set(module.ALL_COMMANDS) | set(module.STDIN_ONLY_COMMANDS))


COMMANDS = _commands()

#: Commands whose job is reading or writing a configuration file: they register, edit, store,
#: check, list or render it, so the file is the work. They still run on an empty configuration.
#: Every other command is an operation and is held to its request alone.
CONFIGURATION_IS_ITS_JOB = frozenset({
    "add-sql", "metric-toggle", "instance-add", "remote-credential-add", "sql-command-add",
    "sql-target-add", "app-command-set", "secret-set", "secret-remove", "rotate-password", "check-secret",
    # 0.41.0, 1.391: retiring a server - each removes one record of the folder it is given.
    "entry-remove", "credential-remove", "instance-remove", "report-server-remove",
    "check-secret-literals", "check-identifiers", "check-objects", "check-references",
    "describe-object", "standardize-field-names", "upgrade-config", "list-targets",
    "inventory-summary", "build-showcase",
    # 0.24.0: the tool root's own commands, moved from the root package (rules R41). Creating the
    # configuration, printing its guide, encrypting its store, carrying it to another machine.
    "init", "guide", "encrypt-secret", "export-data", "import-data",
    # 0.24.0: checking the configuration's logins is reading it (rules R41 moved it here).
    "check-credentials",
    # 0.24.0, reviewed against the restated rule (2026-09-26): each of these writes a configuration
    # file and nothing else - `metric-severity` a remap into db_instances.json, `lift-example` a
    # data/*.example.json from its source, refused when a real name would cross.
    "metric-severity", "lift-example",
    # 2026-10-19: an instance's `active` written into db_instances.json, nothing else.
    "instance-active",
    # 2026-10-19: an instance's metrics.collector_env written into db_instances.json, nothing else.
    "metric-env",
    # 0.24.0, the same review: it reports this node - what app_commands.json schedules here - so
    # its configuration is part of what it answers.
    "self-status",
    # 0.39.0: the AI assistant's key into the encrypted store and ai_assist.json switched on.
    "ai-key",
    # 1.0.0 (1.410): one SSH key sealed in place, its passphrase into the node's store - secret-set's kind.
    "seal-ssh-key",
    # 2.0.0 (1.500): a sealed tree's identity into the node's store, its files sealed and opened by full path.
    "sealed-file",
    # 1.0.0: the node's dbabrain key into its store, and read from it - secret-set's kind again.
    "key-request", "key-renew", "key-status",
})

#: `init` writes a whole tool root into the directory it is given. Its runs here each get a directory
#: of their own, so the roots every other command reads stay as empty (or as broken) as they were.
_OWN_DIRECTORY = {"init": {"root": "init_bare_root"}}

#: Operations that cannot yet be run from a complete request: they look a fact up in the data
#: folder that the request could state. The debt of R09 - it may only shrink (STILL_LOOKS_UP_AT_0_24_0).
STILL_LOOKS_UP: dict[str, str] = {
    # Empty since 0.24.0 - rule R09 holds without exception. The apps finish every request before
    # they call (`lib.data_sources.request_fill`): the login as `connection` / `access`, the
    # maintenance or instance `policy`, the confirmation `rules`, a replay's `secrets`.
}

#: The debt as written down on 2026-09-25 - a literal, so a command added back to the list above has
#: something to be compared with.
STILL_LOOKS_UP_AT_0_24_0 = frozenset({
    "authorize", "sqlserver-export-instance", "sqlserver-replay-instance", "metric-severity",
    "lift-example", "run-cmd", "host-facts", "host-service", "host-restart", "shrink-log",
    "kill-spid", "start-job", "disable-job", "sqlserver-precheck", "sqlserver-apply-cu",
    "sqlserver-verify-build", "list-databases", "list-schemas", "list-jobs", "db-status",
    "create-table-from-xlsx", "copy-schema", "trace-session",
})

WORKS_FROM_THE_REQUEST = frozenset(COMMANDS) - CONFIGURATION_IS_ITS_JOB - frozenset(STILL_LOOKS_UP)


# --------------------------------------------------------------------------- #
# Running the real CLI against a root with nothing in it
# --------------------------------------------------------------------------- #
def _make_root(base: Path, kind: str) -> Path:
    root = base / kind
    (root / "data").mkdir(parents=True)
    if kind == "poisoned":
        (root / "config.json").write_text(POISON, encoding="utf-8")
        for name in os.listdir(REPO / "data"):
            if name.endswith(".json"):
                (root / "data" / name).write_text(POISON, encoding="utf-8")
    return root


def _run(root: Path, command: str, request: dict, *, key: str = "") -> dict:
    env = {name: value for name, value in os.environ.items() if not name.startswith("DBABRAIN")}
    env.update(DBABRAIN_HOME=str(root), DBABRAIN_DATA_DIR=str(root / "data"), PYTHONPATH=str(REPO),
               PYTHONIOENCODING="utf-8")
    if key:
        env["DBABRAIN_SECRET_KEY"] = key
    process = subprocess.run(
        [sys.executable, "-m", "dbabrain.common.cli", command, "-"], input=json.dumps(request),
        capture_output=True, text=True, encoding="utf-8", cwd=root, env=env, timeout=120)
    try:
        body = json.loads(process.stdout)
    except json.JSONDecodeError:
        body = None
    return {"code": process.returncode, "body": body, "stderr": process.stderr[-2000:]}


def _said(result: dict) -> str:
    body = result["body"] or {}
    return f"{body.get('error') or ''} {body.get('message') or ''} {result['stderr']}"


def _cases(work: Path) -> dict[str, tuple[str, dict, str]]:
    """Complete requests that need no host: (command, request, expected). ``ok`` must succeed;
    ``reached`` must get as far as its own work - a connection refused, not a file read.

    Names paths under ``work`` and writes nothing: the parametrize below calls it at collection time
    with the working directory, and :func:`_prepare_work` makes the files where the runs happen."""
    backups = work / "backups"
    return {
        "due-check": ("due-check", {"time_window": {"repeat_interval": 60}}, "ok"),
        # The deploy's drift gate, answered unattended: the reply is in the request.
        "ask": ("ask", {"prompt": "  adopt / keep / abort ? ", "choices": ["adopt", "keep", "abort"],
                        "answer": "keep"}, "ok"),
        "list-backup-files": ("list-backup-files", {"db_type": "postgresql", "timeout_seconds": 300, "path": str(backups)}, "ok"),
        "create-db-docker": ("create-db-docker", {
            "name": "LAB_GUARD", "engine": "postgres", "version": "18", "mode": "single",
            # The host is the `remote` login object (2.2: the request is held to its model - the flat
            # host / ssh_user / ssh_password this case sent were keys the command never read).
            "remote": {"host": "192.0.2.10", "username": "u", "password": "p"}, "password": "x",
            # A complete request states the folder: the command assumes none (0.29.0).
            "containers_dir": "/opt/guard/containers",
            "dry_run": True}, "ok"),
        "run-sql": ("run-sql", {
            "connection": {"db_type": "postgresql", "host": "127.0.0.1", "port": 1, "username": "u",
                           "password": "p", "database": "d"},
            "sql": "select 1", "connect_timeout_seconds": 3}, "reached"),
        "probe-host": ("probe-host", {"host": "127.0.0.1", "ports": [1], "timeout_seconds": 2}, "reached"),
        # A key login states itself: the username and (here, the agent's) key. `sre` sends exactly
        # this, so a users.json it never needed must not be able to stop it.
        "run-cmd": ("run-cmd", {
            "access": {"method": "ssh", "host": "127.0.0.1", "port": 1, "username": "u",
                       "auth_type": "key", "timeout_seconds": 3},
            "command": "true", "confirm": True, "assume_yes": True}, "reached"),
        # The metrics app's execution: the target, its password and the items - an item that
        # cannot connect answers with its error, and the batch itself succeeds.
        "metric-batch": ("metric-batch", {
            "target": {"target_id": "LAB", "db_type": "postgresql", "host": "127.0.0.1", "port": 1,
                       "username": "u", "password": "p"},
            "items": [{"id": "X", "kind": "sql", "sql": "select 1", "timeout_seconds": 3}]}, "ok"),
        **_stated_cases(work),
        # A Windows share (0.24.0, R10): the host, the share and the login are the request. None
        # here, so the UNC way is taken and stores no login - smb-credential is left to its refusal,
        # because on a Windows machine a complete one would write to its credential manager.
        "smb-list": ("smb-list", {**_NO_SHARE, "path": "SQLBK"}, "reached:cannot be reached"),
        "smb-get": ("smb-get", {**_NO_SHARE, "remote_path": "SQLBK/x.bak",
                                "local_path": str(work / "fetched" / "x.bak")}, "ok"),
        # Forced, one file (0.38.0): the forced delete of a stray file is all a share's delete is.
        "smb-delete": ("smb-delete", {**_NO_SHARE, "paths": ["SQLBK/old.trn"], "force": True}, "reached:1 failed"),
        # The file transfers (0.24.0): the host login is `access`, per side for a relay. Until then
        # a bare server_id was resolved against db_instances.json and users.json here.
        "fetch-file": ("fetch-file", {"target": "LAB", "access": _SSH, "remote_path": "/tmp/x.bkp",
                                      "local_path": str(work / "fetched" / "x.bkp")}, _SSH_REACHED),
        "send-file": ("send-file", {"target": "LAB", "access": _SSH, "local_path": str(work / "outgoing.bkp"),
                                    "remote_path": "/tmp/x.bkp"}, _SSH_REACHED),
        "pack-files": ("pack-files", {"target": "LAB", "access": _SSH, "folder": "/tmp",
                                      "include": "*.bkp", "archive_path": "/tmp/pieces.tar"},
                       _SSH_REACHED),
        "relay-file": ("relay-file", {
            "source": {"target": "A", "access": _SSH, "path": "/tmp/a.tar"},
            "destination": {"target": "B", "access": _SSH, "path": "/tmp/b.tar"}}, _SSH_REACHED),
        **_finished_offline(work),
    }


#: This machine, as a host block: a command run on it needs no login.
_HERE = {"access": "local", "runtime": "windows" if os.name == "nt" else "linux"}


def _finished_offline(work: Path) -> dict[str, tuple[str, dict, str]]:
    """Operations that finish with no database and no remote host - here, or as a dry run - so
    each gives a whole answer (0.25.0, R16's answer side). Each is what its app sends."""
    junk = str(work / "junk.txt")
    return {
        "run-cmd-here": ("run-cmd", {"access": {"method": "local"}, "command": "echo guard",
                                     **_CONFIRMED}, "ok"),
        "prune-backup-files": ("prune-backup-files", {"db_type": "postgresql", "timeout_seconds": 300, "path": str(work / "backups")},
                               "ok"),
        # 0.38.0: the forced delete of ONE stray file - measured here, and as a dry run, not removed.
        "delete-file": ("delete-file", {"host": _HERE, "path": junk, "must_be_under": str(work),
                                        "force": True, "dry_run": True, "timeout_seconds": 600}, "ok"),
        # ... and a list is refused whatever it carries: its refusal is all the work it has.
        "delete-files": ("delete-files", {"host": _HERE, "paths": [junk], "must_be_under": str(work),
                                          "force": True, "timeout_seconds": 600},
                         "reached:one command never deletes two files"),
        # 0.37.0: a file not there is not_found (success) - every fact still stated.
        "delete-verified-file": ("delete-verified-file", {
            "host": _HERE, "path": str(work / "absent.bak"), "file_name": "absent.bak", "size_bytes": 1,
            "sha256": "0" * 64, "must_be_under": str(work), "dry_run": True, "timeout_seconds": 600}, "ok"),
        "delete-empty-folder": ("delete-empty-folder", {"host": _HERE, "path": str(work / "absent"),
                                                        "must_be_under": str(work), "dry_run": True,
                                                        "timeout_seconds": 600}, "ok"),
        # The list forms: an item not there is not_found, and the list is complete.
        "delete-verified-files": ("delete-verified-files", {"host": _HERE, "files": [{
            "path": str(work / "absent.bak"), "file_name": "absent.bak", "size_bytes": 1, "sha256": "0" * 64,
            "must_be_under": str(work)}], "dry_run": True, "timeout_seconds": 600}, "ok"),
        "delete-empty-folders": ("delete-empty-folders", {"host": _HERE, "folders": [{
            "path": str(work / "absent"), "must_be_under": str(work)}], "dry_run": True,
            "timeout_seconds": 600}, "ok"),
        "read-file": ("read-file", {"host": _HERE, "path": str(work / "junk.txt")}, "ok"),
        # 2.4.0.1: the package this command runs from, measured - its own files are all it reads.
        "build-digest": ("build-digest", {}, "ok"),
        "list-files": ("list-files", {"host": _HERE, "folder": str(work), "timeout_seconds": 60}, "ok"),
        # Refused before any host is reached: an expired key never encrypts, whatever the root holds.
        "encrypt-file": ("encrypt-file", {"host": {"runtime": "linux", "host": "192.0.2.1"},
                                          "path": "/r/S/F/a.bak", "file_name": "a.bak", "size_bytes": 1,
                                          "sha256": "0" * 64, "must_be_under": "/r",
                                          "recipients": ["age1" + "q" * 58], "key_id": 1,
                                          "key_expires_at": "2000-01-01T00:00:00Z", "timeout_seconds": 600}, "fail"),
        "fetch-decrypted-file": ("fetch-decrypted-file", {"source": {"host": "192.0.2.1"}, "path": "/r/a.bak.age",
                                                          "size_bytes": 1, "sha256": "0" * 64,
                                                          "target": {"host": "192.0.2.2"}, "target_path": "/t/a.bak",
                                                          "file_name": "a.bak", "plain_size_bytes": 1,
                                                          "plain_sha256": "0" * 64, "identity": "x",
                                                          "transfer": "cat", "overwrite": False}, "fail"),
        # Refused before the host is reached: no identity, nothing to decrypt with.
        "decrypt-on-host": ("decrypt-on-host", {"host": {"runtime": "linux", "host": "192.0.2.1"},
                                                "path": "/r/a.bak.age", "size_bytes": 1, "sha256": "0" * 64,
                                                "target_path": "/r/_t/a.bak", "file_name": "a.bak",
                                                "plain_size_bytes": 1, "plain_sha256": "0" * 64, "identity": "",
                                                "overwrite": False, "must_be_under": "/r",
                                                "timeout_seconds": 600}, "fail"),
        "verify-encrypted-file": ("verify-encrypted-file", {"host": {"host": "192.0.2.1"}, "path": "/r/a.bak",
                                                            "size_bytes": 1, "sha256": "0" * 64,
                                                            "plain_size_bytes": 1, "plain_sha256": "0" * 64,
                                                            "identity": "x"}, "fail"),
        "backup-database": ("backup-database", {"db_type": "postgresql", "host": _HERE, "label": "guard",
                                                "script": "echo backed-up", "timeout": 600, "hash_timeout_seconds": 600,
                                                "dry_run": True}, "ok"),
        "restore-key": ("restore-key", {"cer_path": "/c.cer", "pvk_path": "/c.pvk", "password": "pw",
                                        "dry_run": True}, "ok"),
        "restore-full": ("restore-full", {"db_type": "sqlserver", "target": {"host": "127.0.0.1"},
                                          "backup_path": "/b/x.bak", "database_name": "d",
                                          "dry_run": True}, "ok"),
        "restore-diff": ("restore-diff", {"db_type": "sqlserver", "target": {"host": "127.0.0.1"},
                                          "backup_path": "/b/x.dif", "database_name": "d",
                                          "dry_run": True}, "ok"),
        "restore-log": ("restore-log", {"db_type": "sqlserver", "target": {"host": "127.0.0.1"},
                                        "backup_paths": ["/b/x.trn"], "database_name": "d",
                                        "dry_run": True}, "ok"),
        "restore-metadata": ("restore-metadata", {"target": {"host": "127.0.0.1"},
                                                  "files": [str(work / "meta.sql")], "dry_run": True},
                             "ok"),
    }


def _prepare_work(work: Path) -> None:
    """The files the cases name: a backup folder to list, a sheet to load, a file to send."""
    (work / "backups").mkdir(exist_ok=True)
    (work / "rows.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (work / "outgoing.bkp").write_bytes(b"not a backup")
    (work / "junk.txt").write_text("a file a dry run names", encoding="utf-8")
    (work / "meta.sql").write_text("SELECT 1;\n", encoding="utf-8")
    (work / "secrets.json").write_text(json.dumps({"LAB_PW": "not-a-real-password"}), encoding="utf-8")
    (work / "inventory.json").write_text(json.dumps({"servers": []}), encoding="utf-8")
    # A server the report still lists after it left the register (1.391): report-server-remove's plan.
    (work / "retired_inventory.json").write_text(json.dumps({"servers": [{"server_id": "LAB-RETIRED"}]}),
                                             encoding="utf-8")
    (work / "reports").mkdir(exist_ok=True)
    (work / "reports" / "index.html").write_text("<html><body>a report</body></html>", encoding="utf-8")


#: What a request states when its app has finished it (`lib.data_sources.request_fill`): a SQL login,
#: a host login, the operation's price. Nothing listens on port 1, so each command gets exactly as
#: far as its own work - and the phrase after `reached:` is the proof it got there.
_SQL = {"db_type": "sqlserver", "host": "127.0.0.1", "port": 1, "username": "u", "password": "p",
        "server_id": "LAB"}
_SSH = {"method": "ssh", "host": "127.0.0.1", "port": 1, "username": "u", "auth_type": "key",
        "timeout_seconds": 3}
_WINRM = {"method": "winrm", "host": "127.0.0.1", "port": 1, "username": "u", "password": "p",
          "platform": "windows", "timeout_seconds": 3}
_RULES = {"level": 10, "confirmations": 0, "challenge": "", "effects": []}
#: A share nothing serves, reached the UNC way - a fetch that finds nothing is an answer (exit 1).
_NO_SHARE = {"host": "127.0.0.1", "share": "no_such_share", "backend": "unc", "timeout_seconds": 5}
_CONFIRMED = {"confirm": True, "assume_yes": True, "authorized_by": {"channel": "guard"},
              "reason": "the R09 guard"}
_SQL_REACHED = "reached:connect to 127.0.0.1:1"
_SSH_REACHED = "reached:SSH connection to 127.0.0.1:1"


def _stated_cases(work: Path) -> dict[str, tuple[str, dict, str]]:
    """The 22 commands that looked a fact up until 0.24.0, each with the request its app now sends."""
    sheet = work / "rows.csv"
    shipped = json.loads((REPO / "dbabrain" / "common" / "catalogue" / "sqlserver_instance_policy.json")
                         .read_text(encoding="utf-8"))
    policy = shipped.get("sqlserver_instance_policy", shipped)
    emergency = {"target": "LAB", "connection": _SQL, "rules": _RULES, **_CONFIRMED}
    return {
        "authorize": ("authorize", {"operation": "kill-spid", "target_id": "LAB", "rules": _RULES,
                                    **_CONFIRMED}, "ok"),
        "shrink-log": ("shrink-log", {**emergency, "database_name": "d", "size_mb": 1}, _SQL_REACHED),
        "kill-spid": ("kill-spid", {**emergency, "spid": 55}, _SQL_REACHED),
        "start-job": ("start-job", {**emergency, "job_name": "j"}, _SQL_REACHED),
        "disable-job": ("disable-job", {**emergency, "job_name": "j"}, _SQL_REACHED),
        "list-databases": ("list-databases", {"connection": _SQL, "timeout_seconds": 3}, _SQL_REACHED),
        "list-schemas": ("list-schemas", {"connection": _SQL, "database_name": "d", "timeout_seconds": 3},
                         _SQL_REACHED),
        "list-jobs": ("list-jobs", {"connection": _SQL, "timeout_seconds": 3}, _SQL_REACHED),
        # 1.1.0, 1.421: inside a database and what it runs now.
        "table-info": ("table-info", {"connection": _SQL, "object": "dbo.t", "timeout_seconds": 3}, _SQL_REACHED),
        "object-source": ("object-source", {"connection": _SQL, "object": "dbo.p", "timeout_seconds": 3},
                          _SQL_REACHED),
        "db-activity": ("db-activity", {"connection": _SQL, "view": "waits", "timeout_seconds": 3}, _SQL_REACHED),
        "query-plan": ("query-plan", {"connection": _SQL, "sql_text": "select 1", "timeout_seconds": 3},
                       _SQL_REACHED),
        # An unreachable instance is an answer, not a failure: the status says so.
        "db-status": ("db-status", {"connection": _SQL}, "ok"),
        "create-table-from-xlsx": ("create-table-from-xlsx", {
            "connection": _SQL, "database_name": "d", "table_name": "t", "file_path": str(sheet),
            "max_unpacked_mb": 16, "timeout_seconds": 3}, _SQL_REACHED),
        "trace-session": ("trace-session", {"connection": _SQL, "session_id": 55, "timeout_seconds": 3},
                          _SQL_REACHED),
        "copy-schema": ("copy-schema", {
            "source": {"connection": _SQL, "database_name": "d", "schema": "s"},
            "destination": {"connection": _SQL, "database_name": "d2"}, "mode": "plan",
            "timeout_seconds": 3, "lock_timeout_seconds": 1}, _SQL_REACHED),
        "host-facts": ("host-facts", {"target": "LAB", "access": _SSH, "policy": {}}, _SSH_REACHED),
        "host-service": ("host-service", {"target": "LAB", "access": _SSH, "policy": {}, "action": "status",
                                          "services": ["x"], "rules": _RULES, **_CONFIRMED}, _SSH_REACHED),
        "host-restart": ("host-restart", {"target": "LAB", "access": _SSH, "policy": {}, "rules": _RULES,
                                          "dry_run": True, **_CONFIRMED}, _SSH_REACHED),
        "sqlserver-precheck": ("sqlserver-precheck", {
            "target": "LAB", "access": _WINRM, "connection": _SQL, "policy": {}, "kb": "KB1"}, _SQL_REACHED),
        "sqlserver-apply-cu": ("sqlserver-apply-cu", {
            "target": "LAB", "access": _WINRM, "connection": _SQL, "policy": {}, "rules": _RULES, "kb": "KB1",
            "installer": r"D:\cu\x.exe", "skip_hash": True, "dry_run": True, **_CONFIRMED}, _SQL_REACHED),
        "sqlserver-verify-build": ("sqlserver-verify-build", {
            "target": "LAB", "access": _WINRM, "connection": _SQL, "expected_build": "16.0.1",
            "policy": {"sql_reconnect_timeout_seconds": 3, "connect_timeout_seconds": 3}}, _SQL_REACHED),
        "sqlserver-export-instance": ("sqlserver-export-instance", {
            "target": "LAB", "connection": _SQL, "policy": policy, "output_dir": str(work / "bundle")},
            _SQL_REACHED),
        # The bundle is the replay's own input, named in the request: reading it is its work.
        "sqlserver-replay-instance": ("sqlserver-replay-instance", {
            "target": "LAB", "connection": _SQL, "policy": policy, "secrets": {},
            "bundle_dir": str(work / "no_bundle"), "dry_run": True, "rules": _RULES, **_CONFIRMED},
            "reached:manifest.json not found"),
    }


#: Registrars and readers of the configuration, each with a request that must SUCCEED on an empty
#: root - the file it writes is created, or it answers that nothing is configured yet.
_ON_AN_EMPTY_ROOT = {
    "sql-command-add": {"display_name": "count the drill", "db_type": "sqlserver", "sql_text": "select 1"},
    # The field the Telegram command sends (0.25.0, 1.66), and the chats a new install has (1.67).
    "add-sql": {"db_type": "sqlserver", "server_id": "LAB-192-0-2-10", "display_name": "count the drill",
                "credential_name": "sqlserver_lab", "sql_text": "select 1"},
    # Every field its engine requires stated (2.2, 1.604, rules R59): an incomplete one is refused before anything.
    "instance-add": machine({"server_id": "LAB-192-0-2-10", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB",
                             "environment": "lab", "port": 1433}),
    "remote-credential-add": {"server_id": "LAB-192-0-2-10", "username": "tuser",
                              "password_ref": "LAB_OS_PASSWORD", "host": "192.0.2.10"},
    "secret-set": {"ref": "LAB_PASSWORD", "value": "not-a-real-password"},
    # secret-remove is not here: it needs the secret secret-set stores, and the runs on this root
    # are parallel - it passed only when secret-set happened to finish first (CI, Python 3.13,
    # 2026-11-18). It runs after secret-set on a root of its own, in _on_a_root_init_wrote.
    "ai-key": {"value": "sk-ant-not-a-real-key"},
    "list-targets": {}, "check-objects": {}, "check-references": {}, "describe-object": {},
    "standardize-field-names": {}, "upgrade-config": {}, "check-secret": {},
    # init creates the root it is given; guide prints this build's guide.
    "init": {"root": "fresh_root"}, "guide": {},
    # Nothing configured is nothing unresolvable: it checks zero targets and says so.
    "check-credentials": {},
    # This node, reported with nothing configured: the zone's default, no app scheduled.
    "self-status": {},
    # No key on a new install: said as a state, with how to get one - and dbabrain.dev is not asked.
    "key-status": {},
}
_TEST_KEY = "a-throwaway-passphrase-for-this-test-only"
#: A recovery key's public half for the sealed tree's runs; its private half was thrown away.
_RECOVERY_RECIPIENT = "age1wujcyqhx9flw37xl2smfqzn3l8cmhkhrrcd8tgga3pxm4w96m3nq4zstyf"

_INSTANCE = machine({"server_id": "LAB-192-0-2-10", "db_type": "sqlserver", "ip": "192.0.2.10", "site": "LAB",
                     "environment": "lab", "port": 1433})


def _on_a_root_init_wrote(work: Path, root: Path) -> dict[str, list[tuple[str, dict]]]:
    """Configuration commands on a root `init` wrote, each on a copy of its own - most of them
    write - after the steps that give it something to work on: an instance, a stored secret, a SQL
    task, a bundle. The last step of each is the command it is named for (0.25.0, R16)."""
    return {
        "check-identifiers": [("instance-add", _INSTANCE),
                              ("check-identifiers", {"paths": ["assets/plain.txt"]})],
        "check-secret-literals": [
            ("encrypt-secret", {"source": str(work / "secrets.json"),
                                "dest": str(root / "check-secret-literals" / "data" / "encrypted_secret_text.json")}),
            ("check-secret-literals", {"paths": ["assets/plain.txt"]})],
        "export-data": [("export-data", {"bundle": str(work / "bundle.zip")})],
        "encrypt-secret": [("encrypt-secret", {"source": str(work / "secrets.json"),
                                               "dest": str(work / "encrypted.json")})],
        "app-command-set": [("app-command-set", {"app_code": "APP-REPORTS-CREATE", "active": False})],
        "metric-toggle": [("instance-add", _INSTANCE),
                          ("metric-toggle", {"server_id": _INSTANCE["server_id"], "scope": "all",
                                             "state": "off"})],
        "metric-severity": [("instance-add", _INSTANCE),
                            ("metric-severity", {"server_id": _INSTANCE["server_id"],
                                                 "metric_code": "BACKUP_AGE",
                                                 "severity_map": {"CRITICAL": "WARNING"}})],
        "instance-active": [("instance-add", _INSTANCE),
                            ("instance-active", {"server_id": _INSTANCE["server_id"], "active": False})],
        "metric-env": [("instance-add", _INSTANCE),
                       ("metric-env", {"server_id": _INSTANCE["server_id"], "env": {"PG_BACKUP_DIR": "/backup"}})],
        # 0.41.0, 1.391: retiring, the leaf first - a SQL target, then the server it named.
        "entry-remove": [("instance-add", _INSTANCE),
                         ("sql-command-add", {"display_name": "count", "db_type": "sqlserver", "sql_text": "select 1"}),
                         ("sql-target-add", {"sql_id": 1, "server_id": _INSTANCE["server_id"], "credential_name": "c"}),
                         ("entry-remove", {"file": "sql_targets.json", "match": {"sql_id": 1}, "apply": True})],
        "report-server-remove": [("report-server-remove", {"server_id": "LAB-RETIRED",
                                                   "inventory": str(work / "retired_inventory.json")})],
        # 0.41.0: a secret is removed after it was stored - in order, on its own root.
        "secret-remove": [("secret-set", {"ref": "LAB_PASSWORD", "value": "not-a-real-password"}),
                          ("secret-remove", {"ref": "LAB_PASSWORD", "value": "not-a-real-password"})],
        # 2.0.0, 1.500: a tree made on the root init wrote, its config.json sealed, then opened elsewhere.
        "sealed-file": [("sealed-file", {"action": "init", "root": str(root / "sealed-file"),
                                         "recovery_recipients": [_RECOVERY_RECIPIENT]}),
                        ("sealed-file", {"action": "seal", "root": str(root / "sealed-file"), "path": "config.json"}),
                        ("sealed-file", {"action": "open", "root": str(root / "sealed-file"), "path": "config.json",
                                         "out": str(work / "opened_config.json")})],
        # 1.0.0, 1.410: a pair made and sealed at the full path the request names.
        "seal-ssh-key": [("seal-ssh-key", {"key_file": str(work / "sealed_keys" / "lab.key"),
                                           "passphrase_ref": "LAB_SSH_KEY", "generate": True})],
        "instance-remove": [("instance-add", _INSTANCE),
                            ("instance-remove", {"server_id": _INSTANCE["server_id"], "apply": True})],
        "credential-remove": [("remote-credential-add", {"server_id": "LAB-192-0-2-11", "username": "tuser",
                                                          "password_ref": "LAB_OS_PASSWORD", "host": "192.0.2.11",
                                                          "credential_name": "LAB_OS_TUSER"}),
                              ("credential-remove", {"credential_name": "LAB_OS_TUSER", "apply": True})],
        "sql-target-add": [("instance-add", _INSTANCE),
                           ("sql-command-add", {"display_name": "count", "db_type": "sqlserver",
                                                "sql_text": "select 1"}),
                           ("sql-target-add", {"sql_id": 1, "server_id": _INSTANCE["server_id"], "credential_name": "c"})],
        "inventory-summary": [("inventory-summary", {"inventory": str(work / "inventory.json"),
                                                     "output_dir": str(work / "summary")})],
        "lift-example": [("instance-add", _INSTANCE),
                         ("lift-example", {"source": "data/sla_policies.json"})],
        "build-showcase": [("instance-add", _INSTANCE),
                           ("build-showcase", {"source": str(work / "reports"),
                                               "output": str(work / "showcase")})],
    }


#: A bundle is `import-data`'s input, and `export-data` writes it: run after the scenarios above.
_AFTER_THE_EXPORT = {"import-data": [("import-data", {"bundle": "bundle.zip", "plan_only": True})]}


def _seeded(base: Path, work: Path) -> dict:
    """Every seeded run: ``init`` once, a copy per scenario, the scenarios in parallel."""
    seed = base / "seed"
    seed.mkdir()
    _run(seed, "init", {"root": "root"}, key=_TEST_KEY)
    copies = base / "seeded"
    copies.mkdir()

    def scenario(name: str, steps: list[tuple[str, dict]]) -> dict:
        root = copies / name
        shutil.copytree(seed / "root", root)
        (root / "assets" / "plain.txt").write_text("nothing secret here\n", encoding="utf-8")
        result = {}
        for command, request in steps:
            result = _run(root, command, request, key=_TEST_KEY)
        return result

    runs = _on_a_root_init_wrote(work, copies)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = {name: pool.submit(scenario, name, steps) for name, steps in runs.items()}
    answers = {("seeded", name): future.result() for name, future in futures.items()}
    for name, steps in _AFTER_THE_EXPORT.items():
        request = {**steps[0][1], "bundle": str(work / steps[0][1]["bundle"])}
        answers[("seeded", name)] = scenario(name, [(steps[0][0], request)])
    return answers


@pytest.fixture(scope="module")
def answers(tmp_path_factory) -> dict:
    """Every run this file asserts on, made once and in parallel - about a hundred processes."""
    base = tmp_path_factory.mktemp("common_from_request")
    empty, poisoned = _make_root(base, "empty"), _make_root(base, "poisoned")
    work = base / "work"
    work.mkdir()
    _prepare_work(work)
    jobs = {("poisoned-bare", command): (poisoned, command, _OWN_DIRECTORY.get(command, {}), "")
            for command in COMMANDS}
    jobs.update({("empty-bare", command): (empty, command, _OWN_DIRECTORY.get(command, {}), _TEST_KEY)
                 for command in CONFIGURATION_IS_ITS_JOB})
    jobs.update({("case", name): (poisoned, command, request, "")
                 for name, (command, request, _expected) in _cases(work).items()})
    jobs.update({("empty-case", command): (empty, command, request, _TEST_KEY)
                 for command, request in _ON_AN_EMPTY_ROOT.items()})
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = {key: pool.submit(_run, root, command, request, key=secret)
                   for key, (root, command, request, secret) in jobs.items()}
    answers = {key: future.result() for key, future in futures.items()}
    answers.update(_seeded(base, work))
    return answers


# --------------------------------------------------------------------------- #
# The classes
# --------------------------------------------------------------------------- #
def test_every_class_names_only_commands_that_exist_and_no_command_twice():
    named = CONFIGURATION_IS_ITS_JOB | frozenset(STILL_LOOKS_UP)
    assert not (named - set(COMMANDS)), f"not a common.cli command: {sorted(named - set(COMMANDS))}"
    assert not (CONFIGURATION_IS_ITS_JOB & frozenset(STILL_LOOKS_UP))


def test_the_commands_still_looking_up_only_shrink():
    """A command that moves to working from its request leaves the list; none may join it."""
    assert frozenset(STILL_LOOKS_UP) <= STILL_LOOKS_UP_AT_0_24_0


def test_every_proven_case_is_a_command_that_works_from_its_request(tmp_path):
    assert {command for command, _request, _expected in _cases(tmp_path).values()} <= WORKS_FROM_THE_REQUEST


# --------------------------------------------------------------------------- #
# What every command must do with nothing configured
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("command", COMMANDS)
def test_a_broken_configuration_is_answered_in_the_envelope_never_a_traceback(answers, command):
    """R15 holds with the configuration broken: whatever went wrong comes back as JSON on stdout."""
    result = answers[("poisoned-bare", command)]
    assert result["body"] is not None and "success" in result["body"], (
        f"{command} answered a broken configuration with no envelope: {result['stderr'][-400:]}")


@pytest.mark.parametrize("command", sorted(WORKS_FROM_THE_REQUEST))
def test_an_operation_refuses_an_empty_request_without_opening_the_configuration(answers, command):
    """What is missing is in the request, so that is what the refusal names - not a file."""
    said = _said(answers[("poisoned-bare", command)])
    assert POISON_READ not in said, f"{command} read the configuration before its request: {said[:300]}"


@pytest.mark.parametrize("name", sorted(_cases(Path("."))))
def test_an_operation_runs_from_a_complete_request_on_a_broken_configuration(answers, tmp_path, name):
    """The rule itself: everything in the request, nothing read - so the poison is never touched."""
    command, request, expected = _cases(tmp_path)[name]
    if "'method': 'ssh'" in repr(request):
        # Without the [ssh] extra (the core install `ci` tests) an SSH operation stops at "paramiko
        # is required" - its refusal of a missing driver, before the work this case proves.
        pytest.importorskip("paramiko")
    result = answers[("case", name)]
    said = _said(result)
    assert result["body"] is not None, f"{command}: no envelope: {result['stderr'][-400:]}"
    assert POISON_READ not in said, f"{command} read the configuration: {said[:300]}"
    if expected == "ok":
        assert result["body"]["success"] is True, f"{command}: {said[:300]}"
    elif expected.startswith("reached:"):
        # Past every refusal of a missing field, into its own work.
        assert expected.split(":", 1)[1] in said, f"{command} stopped short of its work: {said[:300]}"


@pytest.mark.parametrize("command", sorted(_ON_AN_EMPTY_ROOT))
def test_a_command_that_edits_the_configuration_runs_on_an_empty_one(answers, command):
    """A registrar creates the file it writes; a reader answers that nothing is configured."""
    result = answers[("empty-case", command)]
    assert result["body"] is not None and result["body"]["success"] is True, (
        f"{command} refused an empty install: {_said(result)[:300]}")


_SEEDED = sorted({*_on_a_root_init_wrote(Path("."), Path(".")), *_AFTER_THE_EXPORT})


@pytest.mark.parametrize("command", _SEEDED)
def test_a_configuration_command_works_on_a_root_init_wrote(answers, command):
    """What a new install has is what these edit: an `init` root, and the steps before."""
    if command == "seal-ssh-key":
        pytest.importorskip("bcrypt")  # the [ssh] extra: the core install seals no key
    result = answers[("seeded", command)]
    assert result["body"] is not None and result["body"]["success"] is True, (
        f"{command} on a root init wrote: {_said(result)[:300]}")


@pytest.mark.parametrize("command", sorted(CONFIGURATION_IS_ITS_JOB))
def test_an_empty_configuration_is_said_in_words_not_as_a_raw_error(answers, command):
    """On an empty root a refusal names what is missing - never a bare `[Errno 2]` or a traceback."""
    result = answers[("empty-bare", command)]
    said = _said(result)
    assert result["body"] is not None, f"{command}: no envelope: {result['stderr'][-400:]}"
    assert "[Errno" not in said and "Traceback" not in said, f"{command}: {said[:300]}"


# --------------------------------------------------------------------------- #
# What the answers carry (R16, the answer side)
# --------------------------------------------------------------------------- #
#: Commands no run answers successfully - not a run above, and not the fake server's
#: (`test_an_answer_that_needs_a_server_is_checked_against_a_fake_one.py`) - so their answer keys
#: are checked by nothing. The debt of R16's answer side, paid in 0.25.0 (60 commands when 0.24.0
#: shipped): every command now has a run that succeeds, so a new command comes with one, and a run
#: that stops succeeding fails here. Held equal to what the runs show; it may only stay empty.
ANSWER_NOT_YET_SEEN: frozenset[str] = frozenset()

#: Commands that read their request and refuse it, whatever it carries (0.38.0, 1.329): they have no
#: successful answer for a run to show, and the reference describes that as an output with no field.
REFUSED_COMMANDS: frozenset[str] = frozenset({"delete-files", "prune-staged-backups", "backup-chain",
                                              "copy-backup-dir"})


def _answered_with_a_fake_server() -> frozenset[str]:
    """What `test_an_answer_that_needs_a_server_is_checked_against_a_fake_one.py` answers - in its
    process, the driver and the host transport faked (0.25.0). Read when the check runs, not at
    import, so neither file loads the other at collection."""
    spec = importlib.util.spec_from_file_location(
        "faked", REPO / "tests" / "common" / "test_an_answer_that_needs_a_server_is_checked_against_a_fake_one.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.ANSWERED_WITH_A_FAKE_SERVER


def _answer_fields() -> dict[str, set[str]]:
    reference = json.loads((REPO / "dbabrain" / "common" / "catalogue" / "shared_config_objects.json")
                           .read_text(encoding="utf-8"))
    return {command: {field["field"] for field in entry["fields"]}
            for entry in reference["shared_config_objects"] if entry.get("kind") == "output"
            for command in entry.get("commands") or []}


def test_every_key_a_successful_answer_carries_is_described(answers, tmp_path):
    """R16 from the answer's side: the reference says what each command answers under `data`.

    The reference suite holds every described field to the code that produces it - it cannot see a
    key the code writes and the reference never mentions, because only a real answer shows it. The
    runs above are real answers, so they are checked here rather than made again. Writing it found
    three: `check-references` answering `data_dir`, `list-backup-files` answering `unreadable` and
    `timezone` answering `config_error`.
    """
    described = _answer_fields()
    cases = _cases(tmp_path)
    checked: set[str] = set()
    undescribed: dict[str, set[str]] = {}
    for (run_kind, name), result in answers.items():
        # A "case" run is keyed by the case's name; every other run by its command.
        command = cases[name][0] if run_kind == "case" else name
        body = result["body"] or {}
        if not body.get("success") or not isinstance(body.get("data"), dict):
            continue
        assert command in described, f"{command} answers and no output entry describes it"
        checked.add(command)
        extra = set(body["data"]) - described[command]
        if extra:
            undescribed.setdefault(command, set()).update(extra)
    assert not undescribed, f"answer keys the reference does not describe: {undescribed}"
    unseen = set(COMMANDS) - checked - _answered_with_a_fake_server() - REFUSED_COMMANDS
    if importlib.util.find_spec("bcrypt") is None:
        unseen.discard("seal-ssh-key")  # it cannot succeed without the [ssh] extra
    assert not unseen - ANSWER_NOT_YET_SEEN, (
        "no run here answers these, so nothing checks their keys - add a case: "
        f"{sorted(unseen - ANSWER_NOT_YET_SEEN)}")
    assert not ANSWER_NOT_YET_SEEN - unseen, (
        f"these answer now - take them off ANSWER_NOT_YET_SEEN: {sorted(ANSWER_NOT_YET_SEEN - unseen)}")
