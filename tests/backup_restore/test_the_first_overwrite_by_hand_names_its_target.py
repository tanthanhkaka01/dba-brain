"""The first restore by hand that may replace databases is told its target's name (2.10.0.35).

An entry with ``overwrite_existing: true`` and a wrong ``target_server_id`` replaces the databases of the wrong server,
and its first run is the one where nobody has seen that yet. A backup deletion shows its plan first; a restore over
databases did not ask anything. So whoever runs it types the target's ``server_id``: once an entry has restored there
to the end, its next runs are not asked. The schedule has nobody to ask, and a dry run or a copy replaces nothing.
"""

import json
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import cli
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib.restore import first_overwrite

TARGET, OTHER = "LAB-SQL-02", "PROD-SQL-01"


@pytest.fixture
def node(monkeypatch, tmp_path):
    """The two by-hand doors over a real catalogue; what they would start is recorded instead of run."""
    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    seen = SimpleNamespace(catalog=catalog, ran=[], said=[], claimed=[], job=SimpleNamespace(
        restore_id="DRILL", server_id=OTHER, target_server_id=TARGET, overwrite_existing=True, action="restore",
        db_type="sqlserver"))
    jobs = [seen.job]
    monkeypatch.setattr("dbabrain.db.node_certificate.gate_here", lambda *_a, **_k: SimpleNamespace(
        allowed=True, level="ok", sentence="", state="valid"))
    monkeypatch.setattr("dbabrain.db.data_signing.signer_here", lambda *_a, **_k: None)
    monkeypatch.setattr("dbabrain.db.data_signing.require_signed", lambda *_a, **_k: None)
    monkeypatch.setattr(cli, "load_config", lambda _p: SimpleNamespace(log_dir=tmp_path))
    monkeypatch.setattr(cli, "resolve_config_path", lambda *_a: tmp_path / "restore_config.json")
    monkeypatch.setattr(cli, "setup_app_logger", lambda *_a, **_k: None)
    monkeypatch.setattr(cli, "log_function_call", lambda *_a, **_k: None)
    monkeypatch.setattr(cli, "load_script_restores", lambda _p: jobs)
    monkeypatch.setattr("dbabrain.backup_restore.restore_script.load_script_restores", lambda _p: jobs)
    monkeypatch.setattr(cli, "unusable_reason", lambda *_a: "")
    monkeypatch.setattr(cli, "retired_smb_entries", lambda _p: {})
    monkeypatch.setattr(cli, "_open_catalog", lambda *_a: seen.catalog)
    monkeypatch.setattr(cli, "_restore_entry_notify", lambda *_a: None)
    monkeypatch.setattr(cli, "_claim_restore_by_id", lambda *_a, **_k: seen.claimed.append(1) or (None, None))
    monkeypatch.setattr(cli, "emit_backup_restore_event", lambda **k: seen.said.append(k["message"]))
    monkeypatch.setattr(cli, "_run_script_restore_on_demand", lambda *_a: seen.ran.append("workflow") or 0)
    monkeypatch.setattr("dbabrain.backup_restore.workflow.run_restore_by_id", lambda request, **_k: seen.ran.append(
        "by-id") or {"restore_id": "DRILL", "db_type": "sqlserver", "copy_only": bool(request.get("copy_only"))})
    monkeypatch.setattr("dbabrain.backup_restore.workflow._RestoreSay", lambda **_k: SimpleNamespace(
        finished=lambda **_f: None))
    return seen


def _by_id(**request):
    return cli.main(["restore-by-id", json.dumps({"restore_id": "DRILL", **request})])


def _workflow(*options):
    return cli.main(["restore-workflow", "--restore-id", "DRILL", *options])


def _restored(catalog, target=TARGET, phase="done", action="restore"):
    run = catalog.start_restore_run(action=action, restore_id="DRILL", source_server_id=OTHER, target_server_id=target,
                                    copy_max_retry=0)
    catalog.set_restore_run(run, end=True, phase=phase)


def test_by_id_the_first_overwrite_is_refused_until_the_target_is_named(node, capsys):
    code = _by_id()

    answer = json.loads(capsys.readouterr().out)
    assert code != 0 and answer["success"] is False
    assert TARGET in answer["error"] and "confirm_target" in answer["error"] and "Nothing was copied" in answer["error"]
    assert (node.ran, node.claimed, node.said) == ([], [], []), "refused before a run is claimed or a word is sent"

    assert _by_id(confirm_target=TARGET) == 0 and node.ran == ["by-id"]


def test_the_workflow_by_hand_asks_the_same(node, capsys):
    assert _workflow() == 1 and node.ran == []
    assert "--confirm-target LAB-SQL-02" in capsys.readouterr().err

    assert _workflow("--confirm-target", TARGET) == 0 and node.ran == ["workflow"]


@pytest.mark.parametrize("run", [lambda: _by_id(confirm_target=OTHER), lambda: _workflow("--confirm-target", OTHER)])
def test_another_servers_name_is_refused_even_after_a_run_that_finished(node, run):
    """Who types another server's name believes that this entry restores there."""
    _restored(node.catalog)

    assert run() == 1 and node.ran == []


def test_after_a_run_that_finished_nobody_is_asked(node):
    _restored(node.catalog)

    assert _by_id() == 0 and _workflow() == 0 and node.ran == ["by-id", "workflow"]


@pytest.mark.parametrize("before", [{"phase": "error"}, {"target": "LAB-SQL-01"},
                                    {"phase": "copied", "action": "copy_only"}])
def test_a_run_that_failed_or_only_copied_or_went_elsewhere_has_shown_nothing(node, before):
    _restored(node.catalog, **before)

    assert _by_id() == 1 and node.ran == []


def test_a_catalogue_that_does_not_open_is_no_answer_so_the_question_is_asked(node):
    node.catalog = None

    assert _by_id() == 1 and node.ran == []


@pytest.mark.parametrize("change", [{"overwrite_existing": False}, {"action": "copy_only"}])
def test_an_entry_that_replaces_nothing_is_not_asked(node, change):
    for field, value in change.items():
        setattr(node.job, field, value)

    assert _by_id() == 0 and _workflow() == 0


def test_a_dry_run_and_a_copy_are_not_asked(node):
    assert _by_id(dry_run=True) == 0 and _by_id(copy_only=True) == 0
    assert _workflow("--dry-run") == 0 and _workflow("--copy-only") == 0


def test_the_schedule_is_never_asked():
    """The question is the two commands' of a person: what the scheduler calls holds no word of it."""
    import inspect

    from dbabrain.backup_restore import workflow

    assert "first_overwrite" not in inspect.getsource(workflow)
    assert "confirm_target" not in inspect.signature(workflow.run_scheduled_restores).parameters
    assert "first_overwrite" in inspect.getsource(cli)


def test_the_sentence_says_what_to_type_in_each_door():
    said = first_overwrite.refusal(restore_id="DRILL", target_server_id=TARGET, typed="", asked=True)

    assert f"--confirm-target {TARGET}" in said and f'"confirm_target": "{TARGET}"' in said and "dry run" in said
