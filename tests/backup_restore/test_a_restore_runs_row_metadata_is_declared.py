"""What a restore run's row is closed with - its ``job_runs.metadata_json`` - is declared (2.2, 1.631).

The operator, 2026-12-15: *JSON in, JSON out, declared in the shared config - every function, every step*; *never
cast the return into a word*. A script restore's row kept the restore's own answer as ``stdout_tail``: its JSON
dumped to text and cut at the excerpt's length - a reader got a sentence that stopped mid-object, where the
answer's facts were. The row is now ``output_restore_run_metadata`` and the answer is its ``outcome``, the declared
``output_restore_by_id`` as it is; ``null`` when the restore failed.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import workflow
from dbabrain.lib import shared_objects
from tests.backup_restore.test_a_copy_only_run_copies_proves_and_restores_nothing import _script_entry
from tests.backup_restore.test_restore_reporting import harness  # noqa: F401 - the scheduler's fixture

pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")

OUTCOME = {"restore_id": "PG_COPY", "db_type": "postgresql", "steps": [{"step": "restore-full", "ok": True}],
           "transferred": None, "point_in_time": None, "warnings": [], "plan": "1 full", "verify": None,
           "pruned": None, "landed": [], "restore_run_id": 4, "continued": [], "plain_deleted": None}


def _problems(record: dict) -> list:
    return shared_objects.check_record("output_restore_run_metadata", record, where="test", in_config=False)


def _scheduled(monkeypatch, *, answer=None, raises=None):
    """One scheduled script restore whose restore answers ``answer`` or raises; the rows it closes."""
    rows: list[dict] = []
    monkeypatch.setattr(workflow, "load_script_restores", lambda _p: [_script_entry(action="restore")])
    monkeypatch.setattr(workflow.schedule, "finish_run", lambda **k: rows.append(k["metadata"]))

    def restore(*_a, **_k):
        if raises is not None:
            raise raises
        return answer

    monkeypatch.setattr(workflow, "run_restore_by_id", restore)
    monkeypatch.setattr("dbabrain.backup_restore.cli._open_catalog", lambda *a, **k: None)
    workflow.run_scheduled_restores(app_config=SimpleNamespace(sqlite_path=":memory:"), config_path="x.json",
                                    force=True)
    return rows


def test_a_restore_that_worked_keeps_its_answer_on_its_row_as_it_is(monkeypatch, harness):  # noqa: F811
    [row] = _scheduled(monkeypatch, answer=OUTCOME)

    assert _problems(row) == []
    assert row["outcome"] == OUTCOME and "stdout_tail" not in row
    assert (row["status"], row["exit_code"]) == ("done", 0)


def test_a_restore_that_failed_says_no_answer_and_its_row_still_holds(monkeypatch, harness):  # noqa: F811
    [row] = _scheduled(monkeypatch, raises=RuntimeError("the target refused the login"))

    assert _problems(row) == []
    assert (row["status"], row["exit_code"], row["outcome"]) == ("error", None, None)


def test_an_answer_kept_as_its_text_is_caught():
    row = workflow.restore_run_row(
        {**workflow.script_restore_metadata(_script_entry()), **workflow.restore_mode_metadata(""),
         "action": "copy_only"}, exit_code=0, duration_ms=5, status="done", restored={}, outcome=OUTCOME)

    assert _problems(row) == []
    said = _problems({**row, "outcome": json.dumps(OUTCOME)[:300]})
    assert [finding["field"] for finding in said] == ["outcome"]


def test_a_point_in_time_run_says_its_moment_as_declared():
    row = {**workflow.script_restore_metadata(_script_entry()),
           **workflow.restore_mode_metadata("2026-12-15 08:00:00 +07:00"), "action": "restore"}

    assert _problems(row) == []
    assert (row["restore_mode"], row["point_in_time_utc"]) == ("POINT_IN_TIME", "2026-12-15T01:00:00+00:00")
