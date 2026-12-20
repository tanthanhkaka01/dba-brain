
import pytest


from dbabrain.backup_restore.cli import parse_args
from dbabrain.backup_restore.events import emit_backup_restore_event, _format_restore_workflow_telegram_message, _format_telegram_message
from dbabrain.backup_restore.sanitize import sanitize_text, sanitize_value
from dbabrain.lib.config import DbaBrainConfig, TelegramConfig
from dbabrain.db import DbaBrainStore

# Its restore targets are lab machines the tests do not list in an inventory; a target whose
# environment nothing states is refused since 0.39.0 (D-39.6) - see tests/conftest.py.
pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")


def _share(monkeypatch, fake):
    from dbabrain.backup_restore import share

    monkeypatch.setattr(share.common_cli, "run", fake)
    return fake


def test_restore_sanitizer_redacts_sensitive_text():
    text = (
        "sqlcmd -S localhost -U restore -P plain-secret "
        "-P abc123@ -P 'abc123@' -P \"abc123@\" "
        "@('-U', 'sa', '-P', 'abc123@') "
        "Password=connection-secret; "
        "ConvertTo-SecureString 'vm-secret' -AsPlainText -Force "
        "DECRYPTION BY PASSWORD = N'cert-secret' /pass:cmd-secret"
    )

    sanitized = sanitize_text(text)

    assert "abc123@" not in sanitized
    assert "plain-secret" not in sanitized
    assert "connection-secret" not in sanitized
    assert "vm-secret" not in sanitized
    assert "cert-secret" not in sanitized
    assert "cmd-secret" not in sanitized
    assert "-P ***" in sanitized
    assert "-P '***'" in sanitized
    assert "-P \"***\"" in sanitized
    assert "ConvertTo-SecureString '***'" in sanitized
    assert sanitized.count("***") >= 5


def test_restore_sanitizer_redacts_json_result_values():
    sanitized = sanitize_value(
        {
            "command": ["sqlcmd", "-P", "sql-secret"],
            "private_key_password": "cert-secret",
            "sql": "DECRYPTION BY PASSWORD = N'cert-secret'",
            "stderr": "Password=connection-secret;",
        }
    )

    assert "sql-secret" not in str(sanitized)
    assert "cert-secret" not in str(sanitized)
    assert "connection-secret" not in str(sanitized)
    assert "***" in str(sanitized)


def test_runtime_stdout_bridge_sanitizes_before_writing(tmp_path):
    from io import StringIO

    from dbabrain.logging_ops.runtime_stdout import TeeStdout

    stream = StringIO()
    log_path = tmp_path / "restore_workflow_runtime.log"
    tee = TeeStdout(stream, log_path, app_name="restore_workflow", sanitizer=sanitize_text)

    tee.write("sqlcmd -S localhost -U sa -P abc123@\n")
    tee.write("ConvertTo-SecureString 'abc123@' -AsPlainText -Force\n")

    console_text = stream.getvalue()
    log_text = log_path.read_text(encoding="utf-8")
    assert "abc123@" not in console_text
    assert "abc123@" not in log_text
    assert "-P ***" in console_text
    assert "ConvertTo-SecureString '***'" in log_text


#: level -> chat, the routing both event tests below assume.
_ROUTES = {"logging": "group-log", "critical": "group-critical"}


def test_emit_backup_restore_event_writes_sqlite_and_pushes_telegram(tmp_path, monkeypatch):
    # Routing is the Telegram app's answer, fetched through its CLI, so stub this app's client
    # rather than app_config's TelegramConfig groups.
    monkeypatch.setattr(
        "dbabrain.lib.telegram_route.telegram_route",
        lambda level, **_: {"enabled": True, "alert": bool(_ROUTES.get(level)),
                            "chat_id": _ROUTES.get(level, "")},
    )

    app_config = DbaBrainConfig(
        log_dir=tmp_path / "logs",
        runtime_dir=tmp_path / "runtime",
        sqlite_path=tmp_path / "runtime" / "dbabrain.sqlite",
        telegram=TelegramConfig(
            enabled=True,
            bot_token="token",
            level_chat_map={"logging": "group-log", "critical": "group-critical"},
        ),
    )
    emit_backup_restore_event(
        app_config=app_config,
        command="copy-backup",
        phase="START",
        level="logging",
        message="started sources=1",
        metadata={"source_ids": ["SRC1"]},
    )

    store = DbaBrainStore(app_config.sqlite_path)
    rows = store.fetch_recent_job_runs(limit=1)
    send_messages = store.fetch_pending_telegram_send_messages(limit=10)

    assert rows[0]["job_code"] == "backup_restore.copy-backup.start"
    assert rows[0]["level"] == "logging"
    assert rows[0]["status"] == "START"
    assert send_messages[0]["tlgchat_id"] == "group-log"
    assert "backup_restore.copy-backup START" in send_messages[0]["message_text"]


def test_emit_backup_restore_event_swallows_telegram_failure(tmp_path, monkeypatch):
    app_config = DbaBrainConfig(
        log_dir=tmp_path / "logs",
        runtime_dir=tmp_path / "runtime",
        sqlite_path=tmp_path / "runtime" / "dbabrain.sqlite",
        telegram=TelegramConfig(
            enabled=True,
            bot_token="token",
            level_chat_map={"critical": "group-critical"},
        ),
    )

    emit_backup_restore_event(
        app_config=app_config,
        command="restore-latest",
        phase="ERROR",
        level="critical",
        message="failed",
        error_text="boom",
    )

    store = DbaBrainStore(app_config.sqlite_path)
    rows = store.fetch_recent_job_runs(limit=1)
    with store.connect() as conn:
        row = conn.execute("SELECT error_text FROM job_runs WHERE log_id = ?;", (rows[0]["log_id"],)).fetchone()

    assert rows[0]["job_code"] == "backup_restore.restore-latest.error"
    assert rows[0]["level"] == "critical"
    assert row["error_text"] == "boom"


# ── PITR tests ────────────────────────────────────────────────────────────────

def test_restore_workflow_cli_accepts_point_in_time():
    args = parse_args(["restore-workflow", "--config", "config.json", "--point-in-time", "2026-05-30 18:00:00 +07:00"])
    assert args.point_in_time == "2026-05-30 18:00:00 +07:00"


def test_restore_workflow_cli_point_in_time_defaults_to_none():
    args = parse_args(["restore-workflow", "--config", "config.json"])
    assert args.point_in_time is None


# ── Telegram restore-workflow message format tests ─────────────────────────────

def test_format_restore_workflow_telegram_message_latest_start():
    metadata = {
        "app": "backup_restore",
        "command": "restore-workflow",
        "phase": "START",
        "restore_id": "ACME_TO_SQLSERVER_198_51_100_31",
        "target_id": "SQLSERVER-VM-TEST-198-51-100-31",
        "target_host": "198.51.100.31",
        "restore_mode": "LATEST",
    }
    text = _format_restore_workflow_telegram_message(level="logging", message="ignored", metadata=metadata)
    assert "Restore workflow started." in text
    assert "restore_id=ACME_TO_SQLSERVER_198_51_100_31" in text
    assert "target=SQLSERVER-VM-TEST-198-51-100-31 / 198.51.100.31" in text
    assert "restore_mode=LATEST" in text
    assert "point_in_time" not in text


def test_a_scheduled_run_reports_its_status_instead_of_a_bare_status_field():
    """Every "Restore workflow finished." message the scheduler ever sent ended in `status=`.

    The formatter looks for output.status and then status; the scheduler's END metadata carried
    neither — only ``output_status``, which nothing reads. Both restore engines now publish
    ``status``, so the field says what happened.
    """
    metadata = {
        "app": "backup_restore", "command": "restore-workflow", "phase": "END",
        "restore_id": "CLOUD_MSSQL_TO_CLOUD2", "restore_mode": "LATEST",
        "status": "done", "output_status": "SUCCESS",
    }
    text = _format_restore_workflow_telegram_message(level="logging", message="ignored", metadata=metadata)

    assert "Restore workflow finished. status=done" in text


def test_a_script_driven_restore_names_its_target_like_an_engine_restore_does():
    """Two SQL Server restores, two engines, one message format.

    Driven from the metadata the scheduler really builds, not from a hand-written dict: the
    formatter reads ``target_id``/``target_host`` and the script branch published only
    ``server_id``/``target_container``, so a test of the formatter alone would have passed while
    the message that ships still had no target in it.
    """
    from dbabrain.backup_restore.restore_script import ScriptRestore
    from dbabrain.backup_restore.workflow import script_restore_metadata
    from dbabrain.lib.time_window import TimeWindow

    job = ScriptRestore(
        restore_id="CLOUD_MSSQL_TO_CLOUD2", db_type="sqlserver",
        server_id="CLOUD-203-0-113-188-MSSQL-1433", backup_dir="/var/opt/mssql/backup/dbops",
        script="assets/restore/sqlserver/mssql_restore.sh", time_window=TimeWindow(),
        target_container="mssql_ha_cloud2-primary",
        target_server_id="CLOUD2-203-0-113-121-HOST",
    )
    metadata = {**script_restore_metadata(job), "command": "restore-workflow", "phase": "START"}

    text = _format_restore_workflow_telegram_message(level="logging", message="ignored", metadata=metadata)

    assert "target=CLOUD2-203-0-113-121-HOST / mssql_ha_cloud2-primary" in text
    assert "restore_id=CLOUD_MSSQL_TO_CLOUD2" in text


def test_an_in_place_drill_reports_the_target_it_states():
    """An in-place drill states the source's machine as `target_server_id` itself (owner decision
    2026-10-01, review 0.25.0 G2): the event names that, never a target derived from the source."""
    from dbabrain.backup_restore.restore_script import ScriptRestore
    from dbabrain.backup_restore.workflow import script_restore_metadata
    from dbabrain.lib.time_window import TimeWindow

    job = ScriptRestore(
        restore_id="CLOUD_PG_RESTORE_DRILL", db_type="postgresql",
        server_id="CLOUD-203-0-113-188-PG", target_server_id="CLOUD-203-0-113-188-PG",
        backup_dir="/backup", script="x.sh", time_window=TimeWindow(), target_container="pg_ha-primary",
    )

    assert script_restore_metadata(job)["target_id"] == "CLOUD-203-0-113-188-PG"


def test_format_restore_workflow_telegram_message_pitr_start():
    metadata = {
        "app": "backup_restore",
        "command": "restore-workflow",
        "phase": "START",
        "restore_id": "ACME_TO_SQLSERVER_198_51_100_31",
        "target_id": "SQLSERVER-VM-TEST-198-51-100-31",
        "target_host": "198.51.100.31",
        "restore_mode": "POINT_IN_TIME",
        "point_in_time_original": "2026-05-30 18:00:00 +07:00",
        "point_in_time_utc": "2026-05-30T11:00:00+00:00",
    }
    text = _format_restore_workflow_telegram_message(level="logging", message="ignored", metadata=metadata)
    assert "Restore workflow started." in text
    assert "restore_id=ACME_TO_SQLSERVER_198_51_100_31" in text
    assert "restore_mode=POINT_IN_TIME" in text
    assert "point_in_time=2026-05-30 18:00:00 +07:00" in text
    assert "point_in_time_utc=2026-05-30T11:00:00+00:00" in text


def test_format_restore_workflow_telegram_message_end_latest():
    metadata = {
        "app": "backup_restore",
        "command": "restore-workflow",
        "phase": "END",
        "restore_id": "ACME_TO_SQLSERVER_198_51_100_31",
        "target_id": "SQLSERVER-VM-TEST-198-51-100-31",
        "target_host": "198.51.100.31",
        "restore_mode": "LATEST",
        "output": {"status": "SUCCESS"},
    }
    text = _format_restore_workflow_telegram_message(level="logging", message="ignored", metadata=metadata)
    assert "Restore workflow finished." in text
    assert "status=SUCCESS" in text
    assert "restore_mode=LATEST" in text
    assert "point_in_time" not in text


def test_format_restore_workflow_telegram_message_error():
    metadata = {
        "app": "backup_restore",
        "command": "restore-workflow",
        "phase": "ERROR",
        "restore_id": "ACME_TO_SQLSERVER_198_51_100_31",
        "target_id": "SQLSERVER-VM-TEST-198-51-100-31",
        "target_host": "198.51.100.31",
        "restore_mode": "LATEST",
        "current_phase": "copy-backup",
        "exception_type": "RuntimeError",
        "exception_message": "No decryption key provided.",
        "stdout_tail": "copy-backup exit_early reason=No decryption key provided.",
        "stderr_tail": "ERROR: No decryption key provided.",
        "log_file_path": "logs/restore_workflow_runtime.log",
    }
    text = _format_restore_workflow_telegram_message(level="critical", message="failed: boom", metadata=metadata)
    assert "Restore workflow FAILED." in text
    assert "restore_mode=LATEST" in text
    assert "current_phase=copy-backup" in text
    assert "exception_type=RuntimeError" in text
    assert "exception_message=No decryption key provided." in text
    assert "stdout_tail=copy-backup exit_early reason=No decryption key provided." in text
    assert "stderr_tail=ERROR: No decryption key provided." in text
    assert "log_file_path=logs/restore_workflow_runtime.log" in text


def test_format_telegram_message_dispatches_restore_workflow():
    metadata = {
        "app": "backup_restore",
        "command": "restore-workflow",
        "phase": "START",
        "restore_id": "MY_RESTORE",
        "target_id": "TGT",
        "target_host": "10.0.0.1",
        "restore_mode": "LATEST",
    }
    text = _format_telegram_message(level="logging", message="any", metadata=metadata)
    assert "Restore workflow started." in text
    assert "restore_mode=LATEST" in text


def test_format_telegram_message_non_restore_workflow_uses_json():
    metadata = {
        "app": "backup_restore",
        "command": "copy-backup",
        "phase": "START",
        "source_ids": ["SRC1"],
    }
    text = _format_telegram_message(level="logging", message="started sources=1", metadata=metadata)
    assert "copy-backup" in text
    assert "SRC1" in text
    # Non-restore-workflow still uses the JSON payload format
    assert "{" in text


# ── CLI event metadata tests ───────────────────────────────────────────────────

# ── restore_id scoping regression tests ───────────────────────────────────────

# ── START/FINISH metadata includes mappings ────────────────────────────────────

# ── Telegram START/FINISH format with mappings ─────────────────────────────────

def test_format_restore_workflow_telegram_start_includes_all_mappings():
    metadata = {
        "app": "backup_restore",
        "command": "restore-workflow",
        "phase": "START",
        "restore_mode": "LATEST",
        "restore_count": 2,
        "mappings": [
            {"cleanup_retention": 691200, "restore_id": "RESTORE_1", "source_id": "SRC", "target_id": "TGT-1", "target_host": "10.0.0.1", "target_os_type": "windows"},
            {"cleanup_retention": 691200, "restore_id": "RESTORE_2", "source_id": "SRC", "target_id": "TGT-2", "target_host": "10.0.0.2", "target_os_type": "linux"},
        ],
    }
    text = _format_restore_workflow_telegram_message(level="logging", message="ignored", metadata=metadata)
    assert "Restore workflow started." in text
    assert "restore_mode=LATEST" in text
    assert "restore_count=2" in text
    assert "restore_id=RESTORE_1" in text
    assert "target_id=TGT-1" in text
    assert "target_host=10.0.0.1" in text
    assert "target_os_type=windows" in text
    assert "restore_id=RESTORE_2" in text
    assert "target_host=10.0.0.2" in text
    assert "point_in_time" not in text


def test_format_restore_workflow_telegram_start_pitr_includes_point_in_time():
    metadata = {
        "app": "backup_restore",
        "command": "restore-workflow",
        "phase": "START",
        "restore_mode": "POINT_IN_TIME",
        "point_in_time_original": "2026-05-30 18:00:00 +07:00",
        "point_in_time_utc": "2026-05-30T11:00:00+00:00",
        "restore_count": 1,
        "mappings": [{"cleanup_retention": 691200, "restore_id": "RESTORE_1", "source_id": "SRC", "target_id": "TGT-1"}],
    }
    text = _format_restore_workflow_telegram_message(level="logging", message="ignored", metadata=metadata)
    assert "restore_mode=POINT_IN_TIME" in text
    assert "point_in_time=2026-05-30 18:00:00 +07:00" in text
    assert "point_in_time_utc=2026-05-30T11:00:00+00:00" in text
    assert "restore_count=1" in text


def test_format_restore_workflow_telegram_end_includes_per_restore_results():
    metadata = {
        "app": "backup_restore",
        "command": "restore-workflow",
        "phase": "END",
        "restore_mode": "LATEST",
        "restore_count": 2,
        "mappings": [
            {"cleanup_retention": 691200, "restore_id": "RESTORE_1", "source_id": "SRC", "target_id": "TGT-1", "target_host": "10.0.0.1"},
            {"cleanup_retention": 691200, "restore_id": "RESTORE_2", "source_id": "SRC", "target_id": "TGT-2", "target_host": "10.0.0.2"},
        ],
        "databases_considered": 10,
        "success": 10,
        "failed": 0,
        "skipped": 0,
        "duration_seconds": 370.314,
        "per_restore_results": [
            {"cleanup_retention": 691200, "restore_id": "RESTORE_1", "source_id": "SRC", "target_id": "TGT-1", "target_host": "10.0.0.1", "status": "SUCCESS", "databases_considered": 5, "success": 5, "failed": 0, "skipped": 0},
            {"cleanup_retention": 691200, "restore_id": "RESTORE_2", "source_id": "SRC", "target_id": "TGT-2", "target_host": "10.0.0.2", "status": "SUCCESS", "databases_considered": 5, "success": 5, "failed": 0, "skipped": 0},
        ],
        "output": {"status": "SUCCESS"},
    }
    text = _format_restore_workflow_telegram_message(level="logging", message="ignored", metadata=metadata)
    assert "Restore workflow finished. status=SUCCESS" in text
    assert "restore_mode=LATEST" in text
    assert "restore_count=2" in text
    assert "databases_considered=10" in text
    assert "duration_seconds=370.314" in text
    assert "restore_id=RESTORE_1" in text
    assert "restore_id=RESTORE_2" in text
    assert "target_host=10.0.0.1" in text
    assert "target_host=10.0.0.2" in text


def test_format_restore_workflow_telegram_latest_does_not_show_point_in_time_with_mappings():
    metadata = {
        "app": "backup_restore",
        "command": "restore-workflow",
        "phase": "START",
        "restore_mode": "LATEST",
        "restore_count": 1,
        "mappings": [{"cleanup_retention": 691200, "restore_id": "RESTORE_1", "source_id": "SRC", "target_id": "TGT-1"}],
    }
    text = _format_restore_workflow_telegram_message(level="logging", message="ignored", metadata=metadata)
    assert "point_in_time" not in text

