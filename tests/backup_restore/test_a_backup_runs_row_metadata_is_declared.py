"""What a backup run's row is closed with - its ``job_runs.metadata_json`` - is declared (2.2, 1.630).

The operator, 2026-12-15: *JSON in, JSON out, declared in the shared config - every function, every step*. The
row's metadata is where a run's own steps are kept: its catalog record, the stop of a run cut off at its timeout,
the ransom check, the scrub, the instance metadata export, the lockdown. None of it was declared, and the scrub
said its counts under the names ``output_backup_scrub`` gives its lists (``mismatch``, ``missing`` ...): one name
said two facts. The metadata is now ``output_backup_run_metadata``, each step's part the object declared for it,
and the scrub's counts are ``*_count``. Every backup run of the suite is held to it (``conftest``).
"""

from __future__ import annotations

from types import SimpleNamespace

from dbabrain.backup_restore import backup as B
from dbabrain.backup_restore import server_metadata
from dbabrain.lib import shared_objects
from tests.backup_restore.test_a_backup_cut_off_at_its_timeout_is_stopped_on_its_host import _run, _timed_out


def _problems(object_name: str, record: dict) -> list:
    return shared_objects.check_record(object_name, record, where="test", in_config=False)


def test_a_timed_out_runs_metadata_holds_its_declaration_with_the_stop_it_made(monkeypatch):
    outcome, _ = _run(monkeypatch, result=_timed_out, stop_answer={
        "stopped": True, "killed": [4242], "sessions_killed": [{"session_id": 77, "database": "APPDB"}]})

    assert _problems("output_backup_run_metadata", outcome.metadata) == []
    assert outcome.metadata["timeout_stop"]["sessions_killed"] == [{"session_id": 77, "database": "APPDB"}]


def test_a_session_said_as_a_bare_number_is_caught():
    metadata = {"backup_id": "B", "job": "log", "server_id": "S", "exit_code": None, "duration_ms": 1,
                "stdout_tail": "", "timeout_stop": {"stopped": True, "sessions_killed": [77]}}

    assert [finding["field"] for finding in _problems("output_backup_run_metadata", metadata)] == \
        ["sessions_killed[0]"]


def test_the_scrub_on_the_row_says_its_counts_under_names_of_their_own():
    counted = {"checked": 4, "match": 3, "mismatch_count": 1, "missing_count": 0, "pruned_count": 0,
               "unreadable_count": 0, "unhashed_count": 0, "hashed_late_count": 0, "discarded_count": 0,
               "damaged_count": 0, "error": None}

    assert _problems("output_backup_scrub_counted", counted) == []
    said = _problems("output_backup_scrub_counted", {**counted, "mismatch": 1})
    assert [(finding["kind"], finding["field"]) for finding in said] == [("unknown", "mismatch")]


def test_an_export_that_failed_is_kept_on_the_row_as_declared():
    summary = server_metadata.summarize({"ok": False, "status": "FAIL", "error": "VIEW SERVER STATE denied",
                                         "evidence_file": "/x/report.json"})

    assert _problems("output_server_metadata_summary", summary) == []
    assert summary["error"] == "VIEW SERVER STATE denied"


def test_a_folder_that_could_not_be_looked_at_is_said_as_declared():
    answer = B._ransom_markers(SimpleNamespace(backup_dir="", label="B"), data_dir=None, key=None, key_base64=None)

    assert _problems("output_ransom_check", answer) == []
    assert answer["checked"] is False and answer["error"]
