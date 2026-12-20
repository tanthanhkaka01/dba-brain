"""A backup command that fails outside its own report is recorded as an ERROR with its reason (2.5.0.4).

Why it matters: on 2026-12-18 the Oracle 8i exports of two hosts failed six times on an exception of
``common.cli backup-database`` itself. Such an answer carries an error and no data, so the run's length was None; the
run's metadata declares it an integer, the whole pass died on that, the run's row stayed RUNNING and the next pass
called it TIMEOUT - "process killed, container restarted, or host rebooted" - about a process nobody had killed. The
real error was one line of a store column nobody is sent.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import backup as backup_module
from dbabrain.common import backup as common_backup
from dbabrain.common import cli_backup
from dbabrain.lib.model_rules import DeclarationError
from dbabrain.lib.model_rules import validated
from tests.backup_restore.test_every_backup_run_records_its_files_and_their_checksums import _job

ERROR = "AttributeError: 'tuple' object has no attribute 'get'"


def _execute(monkeypatch, answer):
    monkeypatch.setattr(backup_module, "_backup_request", lambda *a, **k: {})
    monkeypatch.setattr(backup_module.common_cli, "run_allowing_failure", lambda command, request: answer)
    return backup_module.execute_backup_job(_job(), target=SimpleNamespace())


def test_a_command_that_answers_only_its_error_still_gives_a_whole_result(monkeypatch):
    result = _execute(monkeypatch, (False, {}, ERROR))

    assert (result.status, result.error_text) == ("error", ERROR)
    assert isinstance(result.duration_ms, int) and result.duration_ms >= 0
    assert (result.stdout, result.stderr, result.files) == ("", "", [])


def test_the_length_the_command_measured_is_kept_even_when_it_is_zero(monkeypatch):
    for measured in (0, 404_000):
        result = _execute(monkeypatch, (False, {"status": "error", "duration_ms": measured, "stdout": "x",
                                                "stderr": "y", "error": "exit 1", "exit_code": 1}, "exit 1"))
        assert result.duration_ms == measured and (result.stdout, result.stderr) == ("x", "y")


def test_the_runs_metadata_refuses_a_run_with_no_length():
    """The declaration that stopped the pass stays strict: the length is measured, never left out."""
    with pytest.raises(DeclarationError, match="duration_ms"):
        validated("output_backup_run_metadata", {
            "backup_id": "B", "job": "export_full", "server_id": "S", "exit_code": None, "duration_ms": None},
            where="metadata", side="output")


def test_the_commands_own_exception_is_named_by_its_type(monkeypatch, capsys):
    monkeypatch.setattr(common_backup, "parse_backup_spec", lambda request: SimpleNamespace(dry_run=False))

    def fails(_spec):
        raise AttributeError("'tuple' object has no attribute 'get'")

    monkeypatch.setattr(common_backup, "run_backup", fails)
    cli_backup.run(["-"], read_request=lambda *_a: ({}, 0))

    answer = json.loads(capsys.readouterr().out)
    assert answer["success"] is False and answer["error"] == ERROR
