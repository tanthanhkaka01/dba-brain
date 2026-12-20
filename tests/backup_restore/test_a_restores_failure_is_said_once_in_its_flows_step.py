"""A restore's failure is said once, under the flow's own step (2.5.0, 2.2.0.7).

Read with the operator on 2026-12-17: *A1A_ORA_RAC01_PRIDB_NOW_TO_ITDB01_DOCKER: step 1 of 1 failed - RMAN DUPLICATE
of ...: restore-full failed: oracle duplicate failed: ...* under *11. Restore process FAILED at step 5*. The line
repeated the entry's name, which the message's header already says; it counted steps of its own (``restore_by_id``'s
chain steps, *step 1 of 1*), which are not the flow's eleven and read as a second, contradicting number; and it said
the step again, which its 5.1 start had said. A reader had three numbers and two names to sort out before reaching
the reason.

Now the line under step 11 is the step's error alone - the flow's step number in the title is the only number. A log
is the one step the flow says only once it is applied, so a failed log is still named in the line, once.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import landing_of

from dbabrain.backup_restore import backup as backup_module
from dbabrain.backup_restore import restore_by_id, restore_script, workflow
from dbabrain.lib.integrity import RestoreIntegrity

pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")

ENTRY = "SRC_NOW_TO_DRILL"
WHY = "restore-full failed: oracle duplicate failed: RMAN was running: Alter clone database open resetlogs;"
FULL = {"path": "/stage/APP/FULL/APP_FULL.bak", "finished_at": "2026-11-12 04:35:48"}
LOG = {"path": "/stage/APP/LOG/APP_LOG_07.trn", "finished_at": "2026-11-12 07:00:05"}


def _plan():
    return [{"op": "restore-full", "source_database": "APP", "chain": [FULL],
             "request": {"database_name": "APP", "backup_path": FULL["path"], "with_recovery": False}},
            {"op": "restore-log", "source_database": "APP", "chain": [LOG], "log_number": 1, "log_total": 1,
             "request": {"database_name": "APP", "backup_path": LOG["path"], "with_recovery": True}},
            {"op": "verify-restore", "request": {}}]


@pytest.fixture
def failed(monkeypatch):
    """One restore run as the workflow runs it, failing at ``op``; answers step 11's message as it is said."""
    def run(op: str) -> dict:
        job = SimpleNamespace(
            hash_timeout_seconds=3600, restore_id=ENTRY, db_type="sqlserver", server_id="SRC",
            target_server_id="TGT", env_secrets={}, is_remote=False, label=f"{ENTRY} (sqlserver)",
            landing=landing_of("APP"), overwrite_existing=False, integrity=RestoreIntegrity(), tier=None,
            target_backup_dir="/stage", cleanup_retention=86400, restore_from="server",
            server_metadata=SimpleNamespace(enabled=False),
            # Its action and its kind's match choose its list of steps (2.5.0, 2.2.0.5).
            action="restore", oracle_restore_method="")
        monkeypatch.setattr(restore_script, "load_script_restores", lambda _p=None: [job])
        monkeypatch.setattr(restore_by_id, "_host_block", lambda j, **_: {"host": "h"})
        monkeypatch.setattr(restore_by_id, "assert_target_is_not_source", lambda *a, **k: None)
        monkeypatch.setattr(restore_by_id, "_refuse_a_name_already_held", lambda *a, **k: {})
        monkeypatch.setitem(restore_by_id._PLANNERS, "sqlserver", lambda *a, **k: _plan())
        monkeypatch.setattr(backup_module, "resolve_ssh_target", lambda server_id, **_: SimpleNamespace(server_id=server_id))

        def execute(step_op, request):
            if step_op == op:
                raise restore_by_id.RestoreByIdError(WHY)
            return {"ok": True, "checked": 1, "failed": 0, "databases": []}

        monkeypatch.setattr(restore_by_id, "_execute", execute)
        said: list[dict] = []
        monkeypatch.setattr(workflow, "emit_backup_restore_event", lambda **k: said.append(k["metadata"]))
        say = workflow._RestoreSay(app_config=None, logger=None, notify=None, metadata={}, restore_id=ENTRY,
                                   target="TGT", source="SRC")
        with pytest.raises(restore_by_id.RestoreByIdError) as error:
            workflow.run_restore_by_id({"restore_id": ENTRY}, say=say)
        # What the scheduled run does with it (workflow.run_scheduled_restores): step 11, with the error as it came.
        say.finished(status="error", error=str(error.value)[-2000:], seconds=1)
        return said[-1]

    return run


def test_a_failed_full_is_said_at_the_flows_step_with_its_engines_error_alone(failed):
    end = failed("restore-full")

    assert end["flow_title"] == f"{ENTRY} · 11. Restore process FAILED at step 5"
    assert end["flow_lines"][0] == f"❌ {WHY}"


def test_the_line_counts_no_steps_of_its_own_and_never_repeats_the_entrys_name(failed):
    line = failed("restore-full")["flow_lines"][0]

    assert " of 1 failed" not in line and "step " not in line
    assert ENTRY not in line


def test_a_failed_log_keeps_the_flows_step_and_is_named_once(failed):
    end = failed("restore-log")

    assert end["flow_title"] == f"{ENTRY} · 11. Restore process FAILED at step 7"
    line = end["flow_lines"][0]
    assert line == (f"❌ APP: log APP_LOG_07.trn (1 of 1 logs) (backup finished 2026-11-12 07:00:05) - recovered, "
                    f"the database is open: {WHY}")
    assert line.count("APP_LOG_07.trn") == 1 and ENTRY not in line
