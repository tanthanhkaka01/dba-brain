import json
import sqlite3
import subprocess

#: Captured before any stub replaces it. Queueing a reply goes through the common CLI now
#: and shares this module's subprocess.run, so the stubs below let those calls through to
#: the real thing - the row has to actually land in the test's store for the assertions
#: about the reply text to mean anything.
_REAL_RUN = subprocess.run
_REAL_POPEN = subprocess.Popen
import sys
from pathlib import Path

import pytest

from dbabrain.db import DbaBrainStore
from dbabrain.telegram import command_background, command_processor
from dbabrain.telegram.command_processor import process_one_command_message
from conftest import shipped_config


PRODUCTION_COMMANDS_PATH = shipped_config("telegram_support_commands.json")
COMMAND_TEXT = "spbot_report_metric_history"


def _production_command():
    data = json.loads(PRODUCTION_COMMANDS_PATH.read_text(encoding="utf-8"))
    return next(
        command
        for command in data["telegram_support_commands"]
        if command["command_text"] == COMMAND_TEXT
    )


def _write_json(path, root_key, rows):
    path.write_text(
        json.dumps({root_key: rows}, ensure_ascii=False),
        encoding="utf-8",
    )


def _insert_command_message(sqlite_path, text, *, user_id="100"):
    store = DbaBrainStore(sqlite_path)
    store.upsert_telegram_messages(
        [
            {
                "update_id": 10,
                "message_id": 10,
                "message_date": 1_779_478_400,
                "chat_id": user_id,
                "chat_type": "private",
                "user_id": user_id,
                "text": text,
                "raw": {"from": {"id": int(user_id), "username": "admin"}},
            }
        ]
    )
    store.sync_telegram_command_messages(command_prefix="/spbot")
    with sqlite3.connect(sqlite_path) as connection:
        row = connection.execute(
            """
            SELECT telegram_command_message_id
            FROM telegram_command_messages
            WHERE chat_id = ? AND message_id = 10
            """,
            (user_id,),
        ).fetchone()
    return int(row[0])


def _prepare(tmp_path, *, text, user_type=2):
    sqlite_path = tmp_path / "runtime.sqlite"
    commands_path = tmp_path / "telegram_support_commands.json"
    _write_json(commands_path, "telegram_support_commands", [_production_command()])
    _write_json(
        tmp_path / "telegram_users.json",
        "telegram_users",
        [{"user_id": "100", "user_type": user_type, "active": True}],
    )
    _write_json(tmp_path / "telegram_groups.json", "telegram_groups", [])
    command_message_id = _insert_command_message(sqlite_path, text)
    return sqlite_path, commands_path, command_message_id


def _messages(sqlite_path):
    with sqlite3.connect(sqlite_path) as connection:
        connection.row_factory = sqlite3.Row
        return list(
            connection.execute(
                """
                SELECT message_text, metadata_json
                FROM telegram_send_messages
                ORDER BY send_tlgmsg_id ASC
                """
            )
        )


@pytest.mark.parametrize(
    ("text", "expected_prompt"),
    [
        (f"/{COMMAND_TEXT}", "Please input server_id"),
        (f"/{COMMAND_TEXT} ACME-192-0-2-115", "Please input metric_code"),
        (
            f"/{COMMAND_TEXT} ACME-192-0-2-115 INSTANCE_STATUS",
            "Please input a positive number of hours",
        ),
    ],
)
def test_metric_history_missing_argument_prompts_for_next_value(
    tmp_path, text, expected_prompt
):
    sqlite_path, commands_path, command_message_id = _prepare(tmp_path, text=text)

    result = process_one_command_message(
        sqlite_path=sqlite_path,
        telegram_command_message_id=command_message_id,
        commands_path=commands_path,
    )

    assert result["status"] == "waiting_for_input"
    # Every prompt now ends with the control line ("Type back / cancel at any point."), so the
    # question is asserted as the head of the message rather than the whole of it.
    assert _messages(sqlite_path)[-1]["message_text"].startswith(expected_prompt)


@pytest.mark.parametrize(
    ("arguments", "expected_error"),
    [
        (
            "../server INSTANCE_STATUS 24",
            "server_id may contain only letters, numbers, dot, underscore, colon, and hyphen",
        ),
        (
            "ACME-192-0-2-115 INSTANCE/STATUS 24",
            "metric_code may contain only letters, numbers, dot, underscore, colon, and hyphen",
        ),
        ("ACME-192-0-2-115 INSTANCE_STATUS 0", "hours must be a positive integer"),
        ("ACME-192-0-2-115 INSTANCE_STATUS -1", "hours must be a positive integer"),
        ("ACME-192-0-2-115 INSTANCE_STATUS 1.5", "hours must be a positive integer"),
    ],
)
def test_metric_history_rejects_unsafe_or_non_positive_arguments(
    tmp_path, arguments, expected_error
):
    sqlite_path, commands_path, command_message_id = _prepare(
        tmp_path,
        text=f"/{COMMAND_TEXT} {arguments}",
    )

    result = process_one_command_message(
        sqlite_path=sqlite_path,
        telegram_command_message_id=command_message_id,
        commands_path=commands_path,
    )

    assert result["status"] == "action_failed"
    assert expected_error in _messages(sqlite_path)[-1]["message_text"]


def _run_beside_the_bot(sqlite_path, commands_path, command_message_id, config_path, monkeypatch, *, stdout, stderr, exit_code):
    """The command as the bot runs it: started beside its pass (2.11), and its end told by the pass that finds it ended."""
    launches = []

    class Started:
        pid = 43210

        def __new__(cls, argv, **kwargs):
            # subprocess.run builds a Popen too: the reply's own queueing gets the real one.
            return _REAL_POPEN(argv, **kwargs) if any("queue-telegram-message" in str(part) for part in argv) else super().__new__(cls)

        def __init__(self, argv, **kwargs):
            launches.append((argv, kwargs))

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired(cmd="metric-history-report", timeout=timeout)

    monkeypatch.setattr(command_processor.subprocess, "Popen", Started)
    result = process_one_command_message(sqlite_path=sqlite_path, telegram_command_message_id=command_message_id, commands_path=commands_path,
                                         config_path=config_path)
    assert result["status"] == "processed"
    with sqlite3.connect(sqlite_path) as connection:
        [stdout_path, stderr_path] = connection.execute("SELECT stdout_path, stderr_path FROM telegram_background_tasks").fetchone()
    Path(stdout_path).write_text(stdout, "utf-8")
    Path(stderr_path).write_text(stderr, "utf-8")
    Path(command_background._exit_code_path(stdout_path)).write_text(str(exit_code), "utf-8")
    assert command_background.check_cli_background_tasks(sqlite_path=sqlite_path)["completed"] == 1
    return launches


def test_metric_history_bot_suffix_builds_exact_argv_and_reports_counts(tmp_path, monkeypatch):
    sqlite_path, commands_path, command_message_id = _prepare(
        tmp_path, text=f"/{COMMAND_TEXT}@it_dev_code_sp_bot ACME-192-0-2-115 INSTANCE_STATUS 24")
    config_path = tmp_path / "config.json"
    answer = {"server_id": "ACME-192-0-2-115", "metric_code": "INSTANCE_STATUS", "hours": 24, "row_count": 31, "queued": 2,
              "status": "success", "exit_code": 0}

    [(argv, kwargs)] = _run_beside_the_bot(sqlite_path, commands_path, command_message_id, config_path, monkeypatch,
                                           stdout=json.dumps(answer, indent=2), stderr="", exit_code=0)

    asked = ["dbabrain.reports.cli", "--config", str(config_path), "metric-history-report", "--server-id", "ACME-192-0-2-115",
             "--metric-code", "INSTANCE_STATUS", "--hours", "24", "--summary-limit", "150", "--dedupe-seconds", "0"]
    assert " ".join(asked) in " ".join(map(str, argv)) and not kwargs.get("shell")
    messages = _messages(sqlite_path)
    assert messages[0]["message_text"] == (
        "Metric history report started for server_id=ACME-192-0-2-115, "
        "metric_code=INSTANCE_STATUS, hours=24."
    )
    assert messages[-1]["message_text"] == (
        "Metric history report completed for server_id=ACME-192-0-2-115, "
        "metric_code=INSTANCE_STATUS, hours=24. row_count=31, queued=2."
    )
    assert json.loads(messages[-1]["metadata_json"])["status"] == "done"


def test_metric_history_failure_exposes_identifiers_and_safe_error(tmp_path, monkeypatch):
    sqlite_path, commands_path, command_message_id = _prepare(tmp_path, text=f"/{COMMAND_TEXT} ACME-192-0-2-115 INSTANCE_STATUS 24")

    _run_beside_the_bot(sqlite_path, commands_path, command_message_id, tmp_path / "config.json", monkeypatch,
                        stdout="", stderr="database connection failed", exit_code=7)

    assert _messages(sqlite_path)[-1]["message_text"] == (
        "Metric history report failed for server_id=ACME-192-0-2-115, "
        "metric_code=INSTANCE_STATUS, hours=24.\n"
        "Exit code: 7\n"
        "Error: database connection failed"
    )


def test_metric_history_requires_admin_permission(tmp_path, monkeypatch):
    sqlite_path, commands_path, command_message_id = _prepare(
        tmp_path,
        text=f"/{COMMAND_TEXT} ACME-192-0-2-115 INSTANCE_STATUS 24",
        user_type=1,
    )
    called = False

    def fail_if_called(*args, **kwargs):
        if args and "queue-telegram-message" in args[0]:
            # Not the call under test: queueing the reply goes through the common CLI now, and
            # it shares this module-level subprocess.run. Let it succeed so the *args this test
            # actually asserts on is the action's, not the notification's - and the row still
            # has to be written, because these tests read the reply back out of the store.
            return _REAL_RUN(*args, **kwargs)
        nonlocal called
        called = True

    monkeypatch.setattr(command_processor.subprocess, "run", fail_if_called)

    result = process_one_command_message(
        sqlite_path=sqlite_path,
        telegram_command_message_id=command_message_id,
        commands_path=commands_path,
    )

    assert result["status"] == "permission_denied"
    assert called is False
    assert f"Permission denied for /{COMMAND_TEXT}" in _messages(sqlite_path)[-1][
        "message_text"
    ]
