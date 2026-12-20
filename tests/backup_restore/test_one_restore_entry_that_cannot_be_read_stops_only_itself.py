"""One restore entry that cannot be read stops only itself, and no such file is pushed (2.2, 1.623).

The operator, 2026-12-15, of the backup loader that refused one RMAN entry and with it every backup pass for 18
minutes: *the loader refuses that case; then it should not run that case, and the others should still run.*
1.622 did it for backups. The restore loader had the same shape: one **active** script entry that could not be
read - no target, a shallow staging folder, two entries staging into one folder, one restore_id twice - raised
for the whole file, and every drill of the node stopped with it.

So the restore loader keeps such an entry out with its reason (``output_refused_restore_entry``) and loads the
rest; the restore pass says each active one once per reason and again when it loads
(``backup_restore.restore_entry_refused.<restore_id>``); ``list-restores`` names it. Registering still reads
the file strictly. And before a ``restore_config.json`` leaves this master - ``deploy --type config``, a full
deploy, ``build-image`` - ``backup_restore check-entries`` (``output_check_entries``) reads it the way the passes
do, and a file that keeps an active entry out is not shipped: the 14:40Z push is the push this stops.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dbabrain.backup_restore import backup as B
from dbabrain.backup_restore import cli, restore_script, workflow
from dbabrain.lib import shared_objects
from conftest import example_record
from conftest import whole as _whole

REPO_ROOT = Path(__file__).resolve().parents[2]


def _entry(restore_id: str, **fields) -> dict:
    entry = {
        "restore_id": restore_id, "db_type": "postgresql", "server_id": "SRC",
        "target_server_id": "DST", "backup_dir": "/backup", "script": "restore.sh",
        "target_backup_dir": f"/opt/db_ops/restore_staging/{restore_id}",
        "source_backup_host_dir": "/opt/backup/pg", "cleanup_retention": 691200,
    }
    entry.update(fields)
    # Whole, as the node's reader keeps it (P4) - a target_server_id of None is stated as null, which the model
    # allows and the loader refuses by name: the entry that names no target.
    return _whole("restore_entry", entry)


def _file(tmp_path: Path, *entries: dict) -> str:
    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps({"backup_restore": {"restores": list(entries)}}), encoding="utf-8")
    return str(path)


NO_TARGET = _entry("LIVE_BROKEN", target_server_id=None)


def _declared(name: str, item: dict) -> list:
    return shared_objects.check_record(name, item, where="test", in_config=False)


# --------------------------------------------------------------------------- #
# The loader keeps it out and loads the rest
# --------------------------------------------------------------------------- #
def test_an_active_entry_that_cannot_be_read_is_kept_out_and_the_others_load(tmp_path):
    path = _file(tmp_path, NO_TARGET, _entry("LIVE_DRILL"))

    jobs = restore_script.load_script_restores(path)

    assert [job.restore_id for job in jobs] == ["LIVE_DRILL"], "the good drill still runs"
    [refused] = jobs.refused
    assert (refused["restore_id"], refused["index"], refused["active"]) == ("LIVE_BROKEN", 0, True)
    assert "LIVE_BROKEN requires target_server_id" in refused["reason"]
    assert restore_script.unusable_reason(jobs, "LIVE_BROKEN") == refused["reason"]
    assert not _declared("output_refused_restore_entry", refused), "the refusal is its declared object"
    with pytest.raises(ValueError, match="LIVE_BROKEN requires target_server_id"):
        restore_script.load_script_restores(path, strict=True)


def test_a_live_entry_with_a_shallow_staging_folder_is_kept_out_not_the_file(tmp_path):
    jobs = restore_script.load_script_restores(
        _file(tmp_path, _entry("SHALLOW", target_backup_dir="/opt/stage"), _entry("LIVE_DRILL")))

    assert [job.restore_id for job in jobs] == ["LIVE_DRILL"]
    assert "too shallow" in jobs.unusable["SHALLOW"] and jobs.refused[0]["active"] is True


def test_two_live_entries_staging_into_one_folder_are_both_kept_out(tmp_path):
    """Which of the two owns the folder is the operator's to say: neither runs, the third does."""
    jobs = restore_script.load_script_restores(_file(
        tmp_path, _entry("A", target_backup_dir="/opt/db_ops/stage/pg"),
        _entry("B", target_backup_dir="/opt/db_ops/stage/pg"), _entry("C")))

    assert [job.restore_id for job in jobs] == ["C"]
    assert sorted(item["restore_id"] for item in jobs.refused) == ["A", "B"]
    assert all("one directory holds the other" in item["reason"] for item in jobs.refused)


def test_one_restore_id_twice_keeps_both_out_and_not_the_others(tmp_path):
    jobs = restore_script.load_script_restores(_file(tmp_path, _entry("TWICE"), _entry("TWICE"), _entry("C")))

    assert [job.restore_id for job in jobs] == ["C"]
    assert [item["index"] for item in jobs.refused] == [0, 1]
    assert "Duplicate restore_id: TWICE" in jobs.unusable["TWICE"]


def test_an_entry_with_no_restore_id_is_kept_out_under_its_place(tmp_path):
    nameless = {key: value for key, value in _entry("X").items() if key != "restore_id"}
    jobs = restore_script.load_script_restores(_file(tmp_path, nameless, _entry("C")))

    assert [job.restore_id for job in jobs] == ["C"]
    assert jobs.refused[0]["restore_id"] == "backup_restore.restores[0]"


def test_list_restores_names_each_kept_out_entry_active_or_not(tmp_path):
    jobs = restore_script.load_script_restores(
        _file(tmp_path, NO_TARGET, _entry("OLD", active=False, target_server_id=None), _entry("LIVE_DRILL")))

    text = cli._format_restore_list(jobs)

    assert "Kept out - their configuration cannot be read (2), not run until fixed:" in text
    assert "- LIVE_BROKEN: " in text and "- OLD (inactive): " in text and "- LIVE_DRILL" in text


# --------------------------------------------------------------------------- #
# The restore pass says it once per reason, and when it loads
# --------------------------------------------------------------------------- #
@pytest.fixture
def said(monkeypatch):
    events: list[dict] = []
    monkeypatch.setattr(B, "emit_backup_restore_event", lambda **kw: events.append(kw))
    return events


REFUSED = [{"restore_id": "DRILL", "index": 3, "active": True, "reason": "DRILL requires target_server_id."}]
CODE = "backup_restore.restore_entry_refused.DRILL"
RESTORE = {"id_key": "restore_id", "command": "restore_entry_refused", "noun": "restore"}


def test_a_kept_out_restore_entry_is_said_once_per_reason_and_when_it_loads(said):
    first = B.say_refused_entries(app_config=None, logger=None, refused=REFUSED, latest_runs={}, **RESTORE)
    assert first == [{"restore_id": "DRILL", "phase": "ERROR", "reason": "DRILL requires target_server_id."}]
    assert said[0]["command"] == "restore_entry_refused.DRILL" and said[0]["metadata"]["restore_id"] == "DRILL"
    assert "restore entry DRILL is kept out" in said[0]["message"]
    assert not _declared("output_refused_restore_said", first[0])

    stated = {f"{CODE}.error": {"log_id": 5, "error_text": REFUSED[0]["reason"]}}
    assert B.say_refused_entries(app_config=None, logger=None, refused=REFUSED, latest_runs=stated, **RESTORE) == []

    loads = B.say_refused_entries(app_config=None, logger=None, refused=[], latest_runs=stated, **RESTORE)
    assert loads == [{"restore_id": "DRILL", "phase": "END", "reason": None}]
    assert not _declared("output_refused_restore_said", loads[0])


def test_a_restore_row_is_never_read_as_a_backups_and_back(said):
    """Both passes read one latest_runs: each answers only for its own command's rows."""
    backup_row = {"backup_restore.entry_refused.DRILL.error": {"log_id": 5, "error_text": "x"}}
    assert B.say_refused_entries(app_config=None, logger=None, refused=[], latest_runs=backup_row, **RESTORE) == []
    restore_row = {f"{CODE}.error": {"log_id": 5, "error_text": "x"}}
    assert B.say_refused_entries(app_config=None, logger=None, refused=[], latest_runs=restore_row) == []


def test_the_scheduled_restore_pass_says_the_kept_out_entry_and_runs_on(tmp_path, monkeypatch, said):
    path = _file(tmp_path, NO_TARGET, _entry("PAUSED", active=False))

    class Store:
        def fetch_latest_job_runs_by_job_code(self):
            return {}

    monkeypatch.setattr(workflow.DbaBrainStore, "from_config", classmethod(lambda cls, _c: Store()))
    monkeypatch.setattr(workflow.schedule, "reap_stale_runs", lambda **_k: [])

    summary = workflow.run_scheduled_restores(app_config=object(), config_path=path, logger=None)

    assert [item["restore_id"] for item in summary["refused"]] == ["LIVE_BROKEN"]
    assert [event["command"] for event in said] == ["restore_entry_refused.LIVE_BROKEN"]
    assert summary["configured"] == 1 and summary["failed"] == 0, "the pass ran on, over the entry that loads"


def test_asked_for_by_id_a_kept_out_active_entry_answers_why(tmp_path):
    with pytest.raises(ValueError, match="LIVE_BROKEN requires target_server_id"):
        workflow.run_scheduled_restores(app_config=object(), config_path=_file(tmp_path, NO_TARGET),
                                        restore_id="LIVE_BROKEN")


# --------------------------------------------------------------------------- #
# Registering is strict; a push of such a file stops
# --------------------------------------------------------------------------- #
def test_registering_refuses_a_file_that_keeps_an_active_entry_out(tmp_path):
    from dbabrain.backup_restore import registration

    with pytest.raises(ValueError, match="LIVE_BROKEN requires target_server_id"):
        registration._load_every_restore(Path(_file(tmp_path, NO_TARGET, _entry("NEW"))), registering="NEW")


def test_check_entries_answers_its_declared_object_and_is_not_ok_over_an_active_entry(tmp_path):
    answer = cli.check_entries(_file(tmp_path, NO_TARGET, _entry("LIVE_DRILL")))

    assert not _declared("output_check_entries", answer)
    assert answer["ok"] is False and answer["restores_loaded"] == 1
    assert [item["restore_id"] for item in answer["refused_restores"]] == ["LIVE_BROKEN"]

    retired = cli.check_entries(_file(tmp_path, _entry("OLD", active=False, target_server_id=None)))
    assert retired["ok"] is True, "an inactive entry kept out runs nothing - listed, not refused"


def test_a_push_of_a_file_that_keeps_an_active_entry_out_stops_before_it_leaves(tmp_path, capsys):
    from dbabrain.control import cli as control

    # 1.637: the gate is the node's reader itself (lib.config_check, the strict models), asked in control's own
    # process - no other app's CLI (rules R42). So the entries are whole ones, as a reader keeps them.
    def whole(restore_id: str, **fields) -> dict:
        return example_record("restore_config.json", "backup_restore.restores", restore_id=restore_id, **fields)

    _file(tmp_path, whole("LIVE_BROKEN", target_server_id=None), whole("LIVE_DRILL"))
    with pytest.raises(SystemExit) as stopped:
        control._gate_config_records(tmp_path, ["restore_config.json"])
    assert stopped.value.code == 2
    err = capsys.readouterr().err
    assert "restore_config.json: backup_restore.restores[0] (LIVE_BROKEN) (ACTIVE) is left out" in err
    assert "target_server_id" in err and "not shipped" in err

    assert control._gate_config_records(tmp_path, ["restore_config.json"], report_only=True)["ok"] is False, \
        "a dry run says it, stops nothing"

    _file(tmp_path, whole("LIVE_DRILL"), whole("OLD", active=False, target_server_id=None))
    assert control._gate_config_records(tmp_path, ["restore_config.json"])["ok"] is True


def test_the_estates_configuration_keeps_no_restore_entry_out():
    path = REPO_ROOT / "data" / "restore_config.json"
    if not path.exists():
        pytest.skip("no estate configuration in this tree")
    refused = restore_script.load_script_restores(path).refused
    assert not refused, "entries the loader keeps out - they restore nothing:\n" + "\n".join(
        f"{item['restore_id']}: {item['reason']}" for item in refused)
