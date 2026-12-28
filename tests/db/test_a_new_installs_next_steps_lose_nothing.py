"""What a new install is told to do next loses nothing and answers what it is asked (1.5.0, 1.462-1.464).

Why it matters: the operator had a new install walked step by step on 2026-11-30, the way a person who has
never seen the tool takes it, and three answers were wrong in ways nobody notices until it is too late:

- Telegram's "no bot token" answer, and init's notes, said to put a secret in secrets/secret_text.json and
  run ``encrypt-secret`` - which replaces the whole encrypted store with that file. ``instance-add``,
  ``secret-set`` and ``key-request`` write the store, ``instance-add`` never the file: done as told, every
  server's password went, and the node's dbabrain key. Now ``encrypt-secret`` refuses that and names what
  would be lost, and the answers point at ``secret-set``.
- ``list-backups`` - a list - printed "CRITICAL: no valid dbabrain key ... this asked-for run goes on".
- ``ops-status``, which AGENTS.md gives as the question "did every app run on time", answered nothing on a
  node with no Telegram group - only "nowhere to report to".

Each is run here the way the reader runs it: the command, in a tool root ``dbabrain init`` made.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from dbabrain.common import scaffold
from dbabrain.lib import secret_text

KEY = "a-test-passphrase"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    target = tmp_path / "toolroot"
    scaffold.initialise(target)
    return target


def _run(root: Path, *argv: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DBABRAIN_HOME": str(root), "DBABRAIN_SECRET_KEY": KEY, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, *argv], cwd=root, env=env, input=stdin, capture_output=True,
                          text=True, encoding="utf-8", timeout=180)


def _answer(result: subprocess.CompletedProcess[str]) -> dict:
    return json.loads(result.stdout[result.stdout.index("{"):])


# --------------------------------------------------------------------------- encrypt-secret (1.462)
def test_encrypt_secret_refuses_to_drop_a_secret_the_store_holds_and_names_it(root: Path) -> None:
    secret_text.set_secret_text(root / "data", "MSSQL_ACME_192_0_2_9_MONITOR", "s3cret", key=KEY)

    result = _run(root, "-m", "dbabrain.cli", "encrypt-secret")

    assert result.returncode != 0
    assert "MSSQL_ACME_192_0_2_9_MONITOR" in result.stdout + result.stderr
    assert "secret-set" in result.stdout + result.stderr
    held = secret_text.load_secret_text_file(root / "data" / "encrypted_secret_text.json", key=KEY)
    assert held["MSSQL_ACME_192_0_2_9_MONITOR"] == "s3cret"


def test_encrypt_secret_runs_when_the_file_holds_every_secret_or_when_forced(root: Path) -> None:
    secret_text.set_secret_text(root / "data", "A_REF", "one", key=KEY)
    source = root / "secrets" / "secret_text.json"
    source.write_text(json.dumps({"_notes": ["x"], "A_REF": "one", "B_REF": "two"}), encoding="utf-8")

    assert _run(root, "-m", "dbabrain.cli", "encrypt-secret").returncode == 0
    store = root / "data" / "encrypted_secret_text.json"
    assert secret_text.load_secret_text_file(store, key=KEY) == {"A_REF": "one", "B_REF": "two"}

    source.write_text(json.dumps({"B_REF": "two"}), encoding="utf-8")
    assert _run(root, "-m", "dbabrain.cli", "encrypt-secret", '{"force": true}').returncode == 0
    assert secret_text.load_secret_text_file(store, key=KEY) == {"B_REF": "two"}


def test_encrypt_secret_refuses_a_store_this_passphrase_does_not_open(root: Path) -> None:
    secret_text.set_secret_text(root / "data", "A_REF", "one", key="another-passphrase")

    result = _run(root, "-m", "dbabrain.cli", "encrypt-secret")

    assert result.returncode != 0
    assert "does not open with this passphrase" in result.stdout + result.stderr


def test_the_notes_and_the_telegram_answer_name_secret_set_not_a_hand_edit(root: Path) -> None:
    inventory = json.loads((root / "data" / "db_instances.json").read_text(encoding="utf-8"))
    notes = " ".join(inventory["notes"])
    assert "instance-add" in notes and "secret-set" in notes
    assert "Then put the password in secrets/secret_text.json" not in notes

    answer = _answer(_run(root, "-m", "dbabrain.telegram.cli", "--config", "config.json", "bot-info"))
    assert answer["skipped"] is True
    assert "secret-set" in answer["fix"] and "encrypt-secret" not in answer["fix"]
    # 1.469: init leaves telegram_bot_token_ref empty, so a token stored and not pointed at is never read.
    assert "use-bot --ref TELEGRAM_BOT_TOKEN" in answer["fix"]


# --------------------------------------------------------------------------- list-backups (1.463)
def test_a_list_is_not_held_at_the_keys_door(root: Path) -> None:
    result = _run(root, "-m", "dbabrain.backup_restore.cli", "list-backups")

    assert "CRITICAL" not in result.stderr and "dbabrain key" not in result.stderr
    assert result.returncode == 0


def test_a_backup_run_still_is(root: Path) -> None:
    result = _run(root, "-m", "dbabrain.backup_restore.cli", "backup")

    assert "need this node's registration certificate" in result.stderr  # 2.3: the certificate, not the key


# --------------------------------------------------------------------------- check-secret (1.479)
def test_the_dbabrain_key_and_the_ai_key_are_not_logins_to_check() -> None:
    from dbabrain.common import secret_check

    for ref in ("DBABRAIN_KEY", "AI_ASSIST_API_KEY"):
        target = secret_check.resolve_check_target(ref, data_dir=None)
        assert target["kind"] == "not_a_login", (ref, target)


# --------------------------------------------------------------------------- backup-add's help (1.476)
def test_backup_add_with_no_request_prints_its_help_with_no_key(root: Path) -> None:
    for command in ("backup-add", "restore-add"):
        result = _run(root, "-m", "dbabrain.backup_restore.cli", command)

        assert "registration certificate" not in result.stderr, command
        assert "cleanup_retention" in result.stdout + result.stderr, command


# --------------------------------------------------------------------------- remote-credential-add (1.475)
def test_remote_credential_adds_next_steps_name_commands_that_exist() -> None:
    import inspect

    from dbabrain.common import remote_credential_admin

    source = inspect.getsource(remote_credential_admin)
    assert 'f"dbabrain common.cli' not in source
    assert "dbabrain common check-secret" in source and "dbabrain sre run-filled host-facts" in source


# --------------------------------------------------------------------------- ops-status (1.464, 1.477)
def test_ops_status_answers_when_groups_exist_and_none_carries_control(root: Path) -> None:
    assert _run(root, "-m", "dbabrain.db.cli", "--config", "config.json", "init").returncode == 0
    (root / "data" / "telegram_groups.json").write_text(json.dumps({"telegram_groups": [
        {"group_id": "-100200300", "title": "Warnings", "notify_level": "warning", "active": True}]}),
        encoding="utf-8")

    result = _run(root, "-m", "dbabrain.db.cli", "--config", "config.json", "ops-status",
                  json.dumps({"telegram_chat": "control"}))
    answer = _answer(result)

    assert result.returncode == 0 and answer["success"] is True
    assert "no Telegram group carries notify_level 'control'" in answer["message"]
    assert "--level control" in answer["message"]
    assert answer["data"]["queued"] == [] and answer["data"]["level_unrouted"] == "control"


def test_ops_status_answers_with_no_telegram_group(root: Path) -> None:
    assert _run(root, "-m", "dbabrain.db.cli", "--config", "config.json", "init").returncode == 0

    answer = _answer(_run(root, "-m", "dbabrain.db.cli", "--config", "config.json", "ops-status", "{}"))

    assert answer["success"] is True
    assert "app command(s)" in answer["message"] and "nothing was sent" in answer["message"]
    assert answer["data"]["reason"] == "telegram_not_configured"
    assert answer["data"]["queued"] == []
    assert isinstance(answer["data"]["failing"], list)
    # 1.467: the apps the key holds back are waiting for it, not overdue (the walk got "2 overdue"). 2.3: the node's
    # registration certificate holds them back now, the key only the link.
    assert {"APP-BACKUP-RESTORE", "APP-REPORTS-CREATE"} <= set(answer["data"]["waiting_for_key"])
    assert not {"APP-BACKUP-RESTORE", "APP-REPORTS-CREATE"} & set(answer["data"]["overdue"])
    assert "waiting for the node's registration certificate or dbabrain key" in answer["message"]
    # 1.478: the reports command runs its alerts all the same, and the answer says so beside its name.
    # 2.3 (the operator, 2026-12-17): the metric alerts need the certificate too - no alerts-only pass is said
    assert "its metric alerts run" not in answer["message"]
    # ORD 535 F12 (2026-12-14): the way in is the command every guide uses, never a hand-edit of the file.
    assert "dbabrain telegram group-add --group-id <chat id> --level control" in answer["message"]
    assert "data/telegram_groups.json" not in answer["message"]


def test_a_command_refused_for_what_it_asks_leaves_errors_log_at_its_header(root: Path) -> None:
    """ORD 535 F13 (2026-12-14): `run-sql-id` without `--force` - and dbabrain02's `telegram user-level` below 0 -
    wrote an ERROR line, so every guide's check "logs/errors.log holds only its header" failed on a node whose
    only fault was a mistyped command. The refusal still reaches the person (stderr, exit 1) and the app log;
    errors.log keeps what broke."""
    refused = _run(root, "-m", "dbabrain.sql_tasks.cli", "--config", "config.json", "run-sql-id", "--sql-id", "101")

    assert refused.returncode == 1 and "run-sql-id requires --force" in refused.stderr
    errors_log = root / "logs" / "errors.log"
    lines = errors_log.read_text(encoding="utf-8").splitlines() if errors_log.is_file() else []
    assert [line for line in lines if "requires --force" in line] == [], lines


def test_a_command_that_breaks_is_still_an_error_in_errors_log(tmp_path: Path) -> None:
    """The other half: only a request's own fault is kept out - anything else is an ERROR as it was."""
    import logging

    from dbabrain.lib import errors
    from dbabrain.logging_ops import log_command_failure

    records: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logger = logging.getLogger("test.log_command_failure")
    logger.setLevel(logging.DEBUG)
    logger.addHandler(Keep())

    log_command_failure(logger, function_name="x", exc=errors.InvalidRequest("asked wrong"))
    log_command_failure(logger, function_name="x", exc=RuntimeError("disk gone"))

    assert [(r.logtype, "disk gone" in r.getMessage()) for r in records] == [("LOGGING", False), ("ERROR", True)]
