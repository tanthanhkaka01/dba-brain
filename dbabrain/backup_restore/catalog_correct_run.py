"""``catalog-correct-run``: one run row's column corrected through dbabrain, where the store proves the new value,
recorded with who and why (2.5.0, 2.2.0.11 / 2.2.0.13).

Two runs' records were wrong after the work they record was right, and the operator's rule is *everything through
dbabrain - never by hand in the store*:

- ``restore_runs`` 21577 restored, verified and deleted its 409 plain files, and keeps ``phase = error`` because its
  answer was refused by a declaration fixed since (1.653) - so the pages count a failed drill (2.2.0.11);
- ``backup_runs`` 25517 and 1378 ended before they started: both moments were the worker's wall clock, set back
  about a minute every day at ~12:00Z (2.2.0.13).

``catalog-correct`` (G-25) corrects a catalogued FILE, whose row is hashed; a run row is not, and has its own table
of corrections, ``run_corrections`` (catalog schema 22). The request is the declared ``input_catalog_correct_run``,
held before the store is opened; the answer is ``output_catalog_correct_run``. A dry run unless the request says
``apply``.
"""

from __future__ import annotations

from typing import Any

REQUEST = "input_catalog_correct_run"
ANSWER = "output_catalog_correct_run"

USAGE = """\
catalog-correct-run '<json>' - correct one run row's column where the store proves it, recorded with who and why.

  {"table": "restore_runs", "run_id": 21577, "column": "phase", "value": "done",
   "reason": "its answer was refused by output_restore_by_id before 1.653 declared plain_deleted.recorded",
   "by": "<operator>", "apply": true}

  {"table": "backup_runs", "run_id": 25517, "column": "ended_at", "value": "<start + its job's duration_ms>",
   "reason": "the worker's clock was set back at 12:00Z while it ran", "by": "<operator>", "apply": true}

  table     backup_runs | restore_runs
  run_id    the run row (backup_run_id / restore_run_id)
  column    backup_runs: ended_at; restore_runs: phase - the only columns corrected
  value     backup_runs.ended_at: its start plus its job_runs duration_ms (the dry run names the value the store
            proves); restore_runs.phase: done
  reason    why - kept with the correction
  by        who asked for it
  apply     true writes; without it the answer says what would be written, and what proves it

ended_at: only a run whose end is before its start, and only to the end the store proves.
phase: only error -> done, for a restore whose every step finished and whose error is a declaration refusal the
reference no longer makes. The run row takes the value; run_corrections keeps the old one, the proof, who and why.
"""


def refused(request: Any) -> str:
    """Why the request is refused, against ``input_catalog_correct_run``; empty when it holds."""
    from dbabrain.lib import request_check, shared_objects

    findings = shared_objects.check_record(REQUEST, request, where="request", in_config=False,
                                           reference=request_check.reference(), typed=True)
    return "; ".join(f"{item.get('field') or 'request'}: {item.get('detail')}" for item in findings)


def run(request: dict[str, Any], catalog: Any, *, command: str, app_version: str) -> dict[str, Any]:
    """The answer envelope: ``output_catalog_correct_run`` in ``data``, or the refusal."""
    from dbabrain.db.backup_catalog import BackupCatalogError
    from dbabrain.lib import response

    why = refused(request)
    if why:
        return response.fail(command, f"{why}. Nothing was written.")
    try:
        outcome = catalog.correct_run(
            table=request["table"], run_id=request["run_id"], column=request["column"], value=request["value"],
            reason=request["reason"], corrected_by=request["by"], apply=request.get("apply") is True,
            app_version=app_version)
    except BackupCatalogError as exc:
        return response.fail(command, str(exc))
    verb = "corrected" if outcome["applied"] else "would correct"
    return response.ok(
        command,
        message=(f"{verb} {outcome['table']} {outcome['run_id']}: {outcome['column']} {outcome['was']} -> "
                 f"{outcome['value']} ({outcome['proof']})"),
        data=outcome)
