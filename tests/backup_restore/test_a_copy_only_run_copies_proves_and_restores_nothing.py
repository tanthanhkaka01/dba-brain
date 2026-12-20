"""A copy-only run copies from server_id to the target, proves it, and restores nothing (0.34.0, 1.216).

The operator, 2026-10-29: *add a function in restore - do not restore, only copy the backup*; then
*from server_id to target_id, like a restore*; and *keep the restore config's current format, do not
invent a new object* - with one field added to the existing entries, ``action``.

Why it matters:
- A copy-only run is how a second copy, or a pre-staged one, is made. If it ran the RESTORE it would
  overwrite a database somebody may be using on the target.
- If it counted as a drill, the estate would read as drilled when nothing was ever opened.
- An entry that states no ``action`` is refused, never read as a restore (R50); upgrade-config writes
  ``"restore"``, what every entry did before.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import present_copies, run_rows

from dbabrain.backup_restore import restore_by_id, restore_script, workflow
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import integrity as I
from tests.backup_restore.test_restore_reporting import harness  # noqa: F401 - the scheduler's fixture

# Its restore targets are lab machines the tests do not list in an inventory; a target whose
# environment nothing states is refused since 0.39.0 (D-39.6) - see tests/conftest.py.
pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")

# --------------------------------------------------------------------------- #
# The field
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("stated, read", [(None, None), ("restore", "restore"), ("COPY_ONLY", "copy_only")])
def test_an_entrys_action_is_read_as_stated(stated, read):
    entry = {} if stated is None else {"action": stated}
    assert I.parse_restore_action(entry, label="R") == read


@pytest.mark.parametrize("bad", ["copy", "", 1, True])
def test_an_action_outside_the_two_is_refused_by_name(bad):
    with pytest.raises(I.IntegrityConfigError, match="action must be one of restore, copy_only"):
        I.parse_restore_action({"action": bad}, label="R")


def test_an_entry_that_states_no_action_is_refused_not_read_as_a_restore():
    with pytest.raises(I.IntegrityConfigError, match="states no action"):
        I.require_restore_action(None, label="restore_id=R")


def test_upgrade_config_states_restore_and_keeps_a_stated_copy_only():
    document = {"backup_restore": {"restores": [
        {"restore_id": "OLD", "integrity": {"copy_max_retry": 3}},
        {"restore_id": "COPY", "action": "copy_only", "integrity": {"copy_max_retry": 3}}]}}

    changes = I.state_restore_integrity(document)

    assert [r["action"] for r in document["backup_restore"]["restores"]] == ["restore", "copy_only"]
    # overwrite_existing stated off on both (0.39.0, 1.362): it is required, and written false.
    assert [c["field"] for c in changes] == ["action", "overwrite_existing", "overwrite_existing"],         "only what was missing is written"


# --------------------------------------------------------------------------- #
# The share-driven (SQL Server) workflow stops after the copy
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# The scheduler does what each entry states
# --------------------------------------------------------------------------- #
def _scheduled(monkeypatch, *, action, copy_only=False):
    import dbabrain.backup_restore.cli as cli

    entry = SimpleNamespace(restore_id="R1", active=True, source_id="ACME-192-0-2-250", target_id="LAB-192-0-2-40",
                            notify={}, time_window=SimpleNamespace(timeout=7200), action=action,
                            restore_from="server")
    monkeypatch.setattr(workflow, "load_restore_configs", lambda _p: [entry])
    calls: list[dict] = []
    replayed: list = []
    monkeypatch.setattr(workflow, "replay_engine_phase", lambda *a, **k: replayed.append(k["phase"]) or ("", {}))
    monkeypatch.setattr(cli, "run_restore_workflow", lambda **kw: calls.append(kw) or {"status": "SUCCESS"})
    summary = workflow.run_scheduled_restores(app_config=SimpleNamespace(sqlite_path=":memory:"),
                                              config_path="x.json", force=True, copy_only=copy_only)
    return summary, calls, replayed


# --------------------------------------------------------------------------- #
# The script-driven path (PostgreSQL, Oracle, container SQL Server)
# --------------------------------------------------------------------------- #
def _script_entry(**overrides):
    from dbabrain.lib.time_window import TimeWindow

    return restore_script.ScriptRestore(**{
        "restore_id": "PG_COPY", "db_type": "postgresql", "server_id": "LAB-A", "backup_dir": "/backup",
        "script": "restore.sh", "time_window": TimeWindow(), "target_server_id": "LAB-B",
        "target_backup_dir": "/b/B", "source_backup_host_dir": "/b/A",
        "integrity": I.RestoreIntegrity(), "action": "copy_only", "restore_from": "server", **overrides})


def test_a_script_entry_copied_only_returns_after_the_proven_copy(monkeypatch, tmp_path):
    job = _script_entry()
    seen: dict = {}
    monkeypatch.setattr(restore_script, "load_script_restores", lambda _p=None: [job])
    monkeypatch.setattr(restore_by_id, "_host_block", lambda j, **_: {"host": "h"})
    monkeypatch.setattr(restore_by_id, "assert_target_is_not_source", lambda *a, **k: None)
    monkeypatch.setattr("dbabrain.backup_restore.backup.resolve_ssh_target", lambda *a, **k: SimpleNamespace(host="h"))
    monkeypatch.setitem(restore_by_id._PLANNERS, "postgresql",
                        lambda *a, **k: pytest.fail("a copy-only run planned a restore"))

    def transfer(job, **kwargs):
        seen["action"], seen["run"] = job.action, kwargs["restore_run_id"]
        return {"copied": 2, "skipped": 0, "bytes_copied": 9, "include": [], "restore_run_id": kwargs["restore_run_id"]}

    monkeypatch.setattr(restore_script, "transfer_backup_to_target", transfer)
    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()

    out = restore_by_id.restore_by_id({"restore_id": "PG_COPY", "copy_only": True}, catalog=catalog)

    assert out["copy_only"] is True and out["steps"] == []
    assert seen["action"] == "copy_only", "the gate records the run as copy only"
    # The copy goes into the run step 0 opened (2.5.0, 2.2.0.5), whose rows are the copy-only kind's: nothing restored.
    assert seen["run"] == out["restore_run_id"]
    assert [(row["step_code"], row["state"]) for row in run_rows(catalog, "PG_COPY")] == [
        ("plan", "done"), ("copy_only_process_started", "done"), ("restore_copy", "done"),
        ("copy_only_process_done", "done")]


def test_copy_only_is_refused_for_an_entry_that_restores_in_place(monkeypatch):
    job = _script_entry(target_server_id="LAB-A", target_container="pg_lab")
    monkeypatch.setattr(restore_script, "load_script_restores", lambda _p=None: [job])

    with pytest.raises(restore_by_id.RestoreByIdError, match="restores in place, and nothing is copied"):
        restore_by_id.restore_by_id({"restore_id": "PG_COPY", "copy_only": True})


# --------------------------------------------------------------------------- #
# The bot: /spbot_copy_backup is /spbot_restore with --copy-only
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("path", present_copies("data/telegram_support_commands.json", "data/telegram_support_commands.example.json",
                                  "dbabrain/telegram/catalogue/telegram_support_commands.json"))
def test_the_bot_copies_only_with_the_restores_arguments_and_clearance(path):
    import json
    from pathlib import Path

    commands = {c["command_text"]: c for c in json.loads(Path(path).read_text(encoding="utf-8"))["telegram_support_commands"]}
    copy, restore = commands["spbot_copy_backup"], commands["spbot_restore"]

    assert copy["action_config"]["command_argv"] == restore["action_config"]["command_argv"] + ["--copy-only"]
    assert copy["action_config"]["parameters"] == restore["action_config"]["parameters"]
    assert copy["command_type"] == restore["command_type"], "it writes onto the target's disk: the same clearance"
    assert restore["sort_order"] < copy["sort_order"] < commands["spbot_create_db_docker"]["sort_order"]
