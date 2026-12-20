"""One restore route since 2.2.0 (1.596): an SMB entry is named, with how to restate it, and never run.

The operator, 2026-12-14: *make it consistent - every backup and every restore goes by LSN*, and of the
two routes, *drop the SMB one and move to the new one: one route per entry, less code*. An SMB entry
(``source.backup_share``) chose its files by the names and times it found on a share; a script entry
reads its chain by LSN from the backup catalog. Keeping both meant two answers to "which files does this
restore need", and the share's was the one that could be wrong without saying so.

What must hold, because the alternative is a drill that silently stopped running:

* every door that could run an entry - the schedule, ``restore-workflow``, ``restore-by-id``,
  ``restore-add`` - refuses an SMB entry **by name**, with the sentence that says how to restate it;
* the scheduled pass still runs every script entry beside it, and names each SMB entry in its answer -
  an active one as a warning, every pass, until it is restated;
* ``list-restores`` shows them, ``upgrade-config`` reports each as a conflict and writes nothing (the
  folder a share serves is not in the entry - a guess would copy from the wrong place);
* the shipped files carry no SMB entry.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import cli, registration, workflow
from dbabrain.backup_restore import config as restore_config
from dbabrain.backup_restore import restore_by_id as by_id
from dbabrain.common import config_upgrade
from dbabrain.lib.restore import kind as restore_kind

REPO_ROOT = Path(__file__).resolve().parents[2]

SMB_ACTIVE = {"restore_id": "OLD_SHARE_NIGHTLY", "active": True, "server_id": "SRC-192-0-2-10",
              "target_server_id": "LAB-192-0-2-40", "source": {"backup_share": "\\\\192.0.2.10\\SQLBK\\APPDB"},
              "target": {"sql_container": "MSSQL_DRILL"}, "action": "restore", "restore_from": "server"}
SMB_INACTIVE = {**SMB_ACTIVE, "restore_id": "OLD_SHARE_SPARE", "active": False}


def _file(tmp_path: Path, *restores: dict) -> Path:
    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps({"backup_restore": {"backups": [], "restores": list(restores)}}), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# Named, never run
# --------------------------------------------------------------------------- #
def test_each_smb_entry_is_found_by_name_with_whether_it_was_active_and_how_to_restate_it(tmp_path):
    retired = restore_config.retired_smb_entries(_file(tmp_path, SMB_ACTIVE, SMB_INACTIVE))

    assert set(retired) == {"OLD_SHARE_NIGHTLY", "OLD_SHARE_SPARE"}
    assert retired["OLD_SHARE_NIGHTLY"]["active"] is True and retired["OLD_SHARE_SPARE"]["active"] is False
    why = retired["OLD_SHARE_NIGHTLY"]["why"]
    assert why == restore_kind.SMB_RETIRED.format(restore_id="OLD_SHARE_NIGHTLY")
    assert "OLD_SHARE_NIGHTLY" in why and "Nothing was run." in why


def test_a_script_entry_is_never_taken_for_an_smb_one(tmp_path):
    script = {"restore_id": "PG_DRILL", "db_type": "postgresql", "script": "x.sh", "backup_dir": "/b"}
    assert restore_config.retired_smb_entries(_file(tmp_path, script, SMB_ACTIVE)).keys() == {"OLD_SHARE_NIGHTLY"}


def test_restore_workflow_refuses_an_smb_entry_with_the_sentence(tmp_path, monkeypatch, capsys):
    path = _file(tmp_path, SMB_ACTIVE)
    monkeypatch.setattr(restore_config, "DEFAULT_CONFIG_PATH", path, raising=False)
    monkeypatch.setattr(cli, "load_config", lambda _path: SimpleNamespace(
        log_dir=tmp_path / "logs", runtime_dir=tmp_path / "runtime", sqlite_path=tmp_path / "s.sqlite"))
    monkeypatch.setattr(cli, "patch_stdout", lambda *a, **k: None)
    monkeypatch.setattr(cli, "setup_app_logger", lambda *a, **k: None)
    monkeypatch.setattr(cli, "emit_backup_restore_event", lambda **_k: None)
    monkeypatch.setattr(cli, "retired_smb_entries", lambda *_a, **_k: restore_config.retired_smb_entries(path),
                        raising=False)
    monkeypatch.setattr(cli, "load_script_restores", lambda *_a, **_k: [], raising=False)

    assert cli.main(["restore-workflow", "--config", "config.json", "--restore-id", "OLD_SHARE_NIGHTLY"]) == 1
    assert "OLD_SHARE_NIGHTLY: an SMB entry" in capsys.readouterr().err


def test_restore_by_id_refuses_an_smb_entry_with_the_sentence(tmp_path, monkeypatch):
    path = _file(tmp_path, SMB_ACTIVE)
    monkeypatch.setattr(by_id, "load_script_restores", lambda *_a, **_k: [], raising=False)
    with pytest.raises(by_id.RestoreByIdError, match="OLD_SHARE_NIGHTLY: an SMB entry"):
        by_id.prepare({"restore_id": "OLD_SHARE_NIGHTLY", "config": str(path)}, data_dir=tmp_path, key=None,
                      key_base64=None)


def test_restore_add_refuses_an_smb_entry_and_writes_nothing(tmp_path):
    _file(tmp_path)
    before = (tmp_path / "restore_config.json").read_bytes()
    with pytest.raises(registration.RegistrationError, match="an SMB entry"):
        registration.add_restore(dict(SMB_ACTIVE), data_dir=tmp_path, key="k")
    assert (tmp_path / "restore_config.json").read_bytes() == before


# --------------------------------------------------------------------------- #
# The scheduled pass: script entries run, SMB entries are named
# --------------------------------------------------------------------------- #
def test_the_scheduled_pass_names_each_smb_entry_and_warns_of_an_active_one(tmp_path, monkeypatch):
    path = _file(tmp_path, SMB_ACTIVE, SMB_INACTIVE)
    said: list[dict] = []

    class Store:
        def fetch_latest_job_runs_by_job_code(self):
            return {}

    monkeypatch.setattr(workflow, "load_script_restores", lambda *_a, **_k: [])
    monkeypatch.setattr(workflow.DbaBrainStore, "from_config", classmethod(lambda cls, _c: Store()))
    monkeypatch.setattr(workflow.schedule, "reap_stale_runs", lambda **_k: [])
    monkeypatch.setattr(workflow, "log_event", lambda _logger, **event: said.append(event))

    summary = workflow.run_scheduled_restores(app_config=object(), config_path=str(path), logger=object(),
                                              dry_run=True)

    assert [(item["restore_id"], item["active"]) for item in summary["not_run_smb"]] == [
        ("OLD_SHARE_NIGHTLY", True), ("OLD_SHARE_SPARE", False)]
    warnings = [event["message"] for event in said if event.get("level") == "warning"]
    assert any("OLD_SHARE_NIGHTLY" in text and "OLD_SHARE_SPARE" not in text for text in warnings)
    assert summary["ran"] == 0 and summary["failed"] == 0, "naming an SMB entry is not a failed run"


# --------------------------------------------------------------------------- #
# Where an operator looks: the listing and the upgrade
# --------------------------------------------------------------------------- #
def test_list_restores_shows_the_smb_entries_after_the_ones_that_run(tmp_path):
    text = cli._format_restore_list([], restore_config.retired_smb_entries(_file(tmp_path, SMB_ACTIVE)))
    assert "SMB entries (1)" in text and "OLD_SHARE_NIGHTLY" in text


def test_upgrade_config_reports_each_smb_entry_as_a_conflict_and_writes_nothing(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    path = _file(data, SMB_ACTIVE)
    before = path.read_bytes()

    _message, answer = config_upgrade.upgrade({"data_dir": str(data), "dry_run": False, "steps": ["smb-entries"]})

    [step] = answer["steps"]
    assert step["step"] == "smb-entries" and step["conflicts"] == 1 and step["records_changed"] == 0
    [conflict] = step["files"][0]["conflicts"]
    assert conflict["why"] == restore_kind.SMB_RETIRED.format(restore_id="OLD_SHARE_NIGHTLY")
    assert path.read_bytes() == before


@pytest.mark.parametrize("name", ["data/restore_config.json", "data/restore_config.example.json"])
def test_the_shipped_files_carry_no_smb_entry(name):
    assert restore_config.retired_smb_entries(REPO_ROOT / name) == {}
