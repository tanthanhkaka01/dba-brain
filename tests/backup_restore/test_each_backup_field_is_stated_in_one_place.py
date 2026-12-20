"""Each backup field is stated in one place (1.518, the operator 2026-12-09: *each field in one place*).

A backup job used to fall back to its entry's ``backup_dir``, ``env_secrets``, ``server_metadata``,
``cleanup_retention`` and ``notify``, and to prefer its own where it stated one. Two places for one value
meant two answers for one run: the 1.247 entries stated ``cleanup_retention`` on the entry and on its jobs,
and the 2.88.85 deploy stopped on it with the worker's container already removed. So:

* the loader reads an entry's field on the entry only and a job's on the job only - no fallback either way;
* a field stated on the wrong kind of record is refused in that job's own run, naming where it goes;
* ``upgrade-config`` step ``one-place`` puts every value in its home - a copy equal to the entry's removed,
  one every job agrees on moved up, an entry's notify written into each job as it ran on - and names a
  value stated twice differently as a conflict, writing nothing;
* ``backup-add`` writes the record in that form, and refuses two values for one field;
* a share-driven restore entry states its own copy settings: the ``backup_restore`` block above it, which the
  loader merged under every entry, decides nothing - ``one-place`` writes its keys onto each entry and off it;
* every backup entry states ``server_metadata.enabled``, ``false`` on an engine that carries its own.
"""

from __future__ import annotations

import copy
import json

import pytest
from conftest import whole

from dbabrain.backup_restore.backup import load_backup_jobs
from dbabrain.lib import shared_objects
from dbabrain.lib.restore import stated as S

DAY = 86400
WINDOW = {"from_hour": 1, "to_hour": 4, "repeat_interval": 72000, "retry_interval": 1800, "timeout": 7200}
RULE = {"enabled": True, "telegram_chat": "backup", "chat_id": ""}


def _job(name="full", **over):
    job = {"job": name, "script": "assets/backup/sqlserver/mssql_backup_database.sh", "databases": ["APPDB"],
           "all_databases": False, "time_window": dict(WINDOW),
           "notify": {"logging_on_run": dict(RULE), "alert_on_warning": dict(RULE), "alert_on_error": dict(RULE)}}
    job.update(over)
    return whole("backup_job", job)


def _entry(jobs, **over):
    entry = {"backup_id": "ACME_APPDB", "server_id": "ACME-192-0-2-10", "db_type": "sqlserver",
             "backup_dir": "/b", "cleanup_retention": 8 * DAY, "jobs": jobs}
    entry.update(over)
    return whole("backup_entry", entry)


def _document(*entries):
    return {"backup_restore": {"backups": list(entries)}}


def _write(tmp_path, document):
    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


# ------------------------------------------------------------------------------------- the loader
def test_a_job_never_reads_its_entrys_folder_through_its_own_copy(tmp_path):
    path = _write(tmp_path, _document(_entry([_job(backup_dir="/elsewhere"), _job("log")])))
    jobs = {job.job: job for job in load_backup_jobs(path)}
    assert jobs["full"].backup_dir == jobs["log"].backup_dir == "/b"
    assert jobs["full"].misplaced == ("backup_dir",) and jobs["log"].misplaced == ()


def test_a_job_states_no_secrets_of_its_own_and_reads_none_from_a_copy(tmp_path):
    path = _write(tmp_path, _document(_entry([_job(env_secrets={"PW": "BACKUP_X_PW"})], env_secrets={})))
    [job] = load_backup_jobs(path)
    assert job.env_secrets == {} and job.misplaced == ("env_secrets",)


def test_a_misplaced_field_is_refused_in_the_jobs_own_run_saying_where_it_goes():
    with pytest.raises(S.StatedError, match="backup_dir, which belongs on the backup entry"):
        S.require_in_place(("backup_dir",), label="backup job ACME_APPDB/full", kind=S.BACKUP_JOB)
    with pytest.raises(S.StatedError, match="time_window, which belongs on the backup job"):
        S.require_in_place(("time_window",), label="backup entry ACME_APPDB", kind=S.BACKUP_ENTRY)
    S.require_in_place((), label="backup job ACME_APPDB/full", kind=S.BACKUP_JOB)


def test_an_entrys_notify_is_not_a_base_its_jobs_read(tmp_path):
    quiet = {"logging_on_run": {"enabled": False, "telegram_chat": "logging", "chat_id": ""}}
    path = _write(tmp_path, _document(_entry([_job()], notify=quiet)))
    [job] = load_backup_jobs(path)
    assert job.notify.logging_on_run.enabled is True and job.entry_misplaced == ("notify",)


def test_a_retention_stated_on_a_job_alone_is_refused_by_name(tmp_path):
    # Since P4 the entry is read through its model first: an entry that states no retention of its own is left
    # out for that field, before the loader could say the job's copy belongs on it.
    entry = _entry([_job(cleanup_retention=8 * DAY)])
    del entry["cleanup_retention"]
    with pytest.raises(ValueError, match="it breaks cleanup_retention: cleanup_retention: Field required"):
        load_backup_jobs(_write(tmp_path, _document(entry)), strict=True)


# ------------------------------------------------------------------------------- the upgrade step
def test_a_copy_equal_to_the_entrys_is_removed():
    document = _document(_entry([_job(backup_dir="/b", cleanup_retention=8 * DAY), _job("log")]))
    changes, conflicts = S.place_fields(document)
    [entry] = document["backup_restore"]["backups"]
    assert conflicts == [] and {c["field"] for c in changes} == {"backup_dir", "cleanup_retention"}
    assert all(not S.misplaced(job, kind=S.BACKUP_JOB) for job in entry["jobs"])
    assert entry["backup_dir"] == "/b" and entry["cleanup_retention"] == 8 * DAY


def test_a_value_every_job_agrees_on_moves_to_an_entry_that_states_none():
    entry = _entry([_job(server_metadata={"enabled": False}), _job("log", server_metadata={"enabled": False})])
    document = _document(entry)
    changes, conflicts = S.place_fields(document)
    assert conflicts == [] and entry["server_metadata"] == {"enabled": False}
    assert all("server_metadata" not in job for job in entry["jobs"]) and changes


def test_two_values_for_one_field_are_a_conflict_and_nothing_is_moved_for_it():
    entry = _entry([_job(backup_dir="/x"), _job("log")])
    before = copy.deepcopy(entry)
    changes, conflicts = S.place_fields(_document(entry))
    assert len(conflicts) == 1 and "backup_dir" in conflicts[0] and changes == [] and entry == before


def test_an_entrys_notify_is_written_into_each_job_as_it_ran_on_then_removed():
    job = _job()
    del job["notify"]["alert_on_error"]
    entry = _entry([job], notify={"alert_on_error": {"enabled": True, "telegram_chat": "Backup"}})
    changes, conflicts = S.place_fields(_document(entry))
    assert conflicts == [] and "notify" not in entry
    assert job["notify"]["alert_on_error"] == {"enabled": True, "telegram_chat": "backup", "chat_id": ""}
    assert job["notify"]["logging_on_run"] == RULE


def test_a_jobs_field_on_the_entry_is_a_conflict_for_a_person():
    _changes, conflicts = S.place_fields(_document(_entry([_job()], time_window=dict(WINDOW))))
    assert len(conflicts) == 1 and "time_window is a job's field" in conflicts[0]


def test_upgrade_config_places_the_fields_before_it_states_the_rest(tmp_path):
    from dbabrain.common import config_upgrade

    assert config_upgrade.STEPS.index("one-place") < config_upgrade.STEPS.index("stated-integrity")
    data = tmp_path / "data"
    data.mkdir()
    _write(data, _document(_entry([_job(backup_dir="/b", env_secrets={})], env_secrets={})))
    _message, answer = config_upgrade.upgrade({"data_dir": str(data), "dry_run": False, "steps": ["one-place"]})
    [step] = answer["steps"]
    assert step["step"] == "one-place" and step["conflicts"] == 0 and step["records_changed"] == 1
    [entry] = json.loads((data / "restore_config.json").read_text(encoding="utf-8"))["backup_restore"]["backups"]
    assert S.misplaced(entry["jobs"][0], kind=S.BACKUP_JOB) == ()


def test_upgrade_config_writes_nothing_while_a_conflict_stands(tmp_path):
    from dbabrain.common import config_upgrade

    data = tmp_path / "data"
    data.mkdir()
    path = _write(data, _document(_entry([_job(backup_dir="/x")])))
    before = path.read_bytes()
    _message, answer = config_upgrade.upgrade({"data_dir": str(data), "dry_run": False, "steps": ["one-place"]})
    assert answer["conflicts"] == 1 and path.read_bytes() == before


# ----------------------------------------------------------------------------- the registrar, the check
def test_backup_add_writes_one_place_and_refuses_two_values(tmp_path):
    from dbabrain.backup_restore import registration
    from tests.backup_restore.test_registering_a_backup_a_restore_and_an_os_login import KEY, _backup

    request = _backup()
    request["jobs"][0]["backup_dir"] = request["backup_dir"]
    registration.add_backup(request, data_dir=tmp_path, key=KEY)
    [entry] = json.loads((tmp_path / "restore_config.json").read_text(encoding="utf-8"))["backup_restore"]["backups"]
    assert all(not S.misplaced(job, kind=S.BACKUP_JOB) for job in entry["jobs"])

    clash = _backup(backup_id="ACME_APPDB_OTHER")
    clash["jobs"][0]["backup_dir"] = "/somewhere/else"
    with pytest.raises(registration.RegistrationError, match="backup_dir"):
        registration.add_backup(clash, data_dir=tmp_path, key=KEY)


def test_check_objects_names_an_entry_field_on_a_job(tmp_path):
    _write(tmp_path, _document(_entry([_job(server_metadata={"enabled": False})])))
    found = shared_objects.misplaced_backup_fields(tmp_path)
    assert [item["field"] for item in found] == ["server_metadata"]


# ------------------------------------------------------------------------- the block, the metadata switch
def _share(restore_id="ACME_TO_DRILL", **over):
    entry = {"restore_id": restore_id, "server_id": "ACME-192-0-2-10", "target_server_id": "ACME-192-0-2-40",
             "source": {"prod_backup_share": "/mnt/backup/share"}}
    entry.update(over)
    return entry


def test_the_block_above_a_share_entry_states_nothing_for_it():
    entry = _share()
    assert S.kind_of(entry) == S.SHARE_RESTORE
    missing = set(S.unstated(entry, kind=S.SHARE_RESTORE))
    assert {"copy_file_patterns", "copy_recent_hours"} <= missing


def test_one_place_writes_the_blocks_keys_onto_each_share_entry_and_off_the_block():
    own = _share("OWN_HOURS", copy_recent_hours=6)
    other = _share()
    document = {"backup_restore": {"copy_file_patterns": ["*.bak"], "copy_recent_hours": 24, "_note": "kept",
                                   "backups": [], "restores": [own, other]}}
    changes, conflicts = S.place_fields(document)
    section = document["backup_restore"]
    assert conflicts == [] and set(section) == {"_note", "backups", "restores"}
    assert own["copy_recent_hours"] == 6 and own["copy_file_patterns"] == ["*.bak"]
    assert other["copy_recent_hours"] == 24 and other["copy_file_patterns"] == ["*.bak"]
    assert {c["field"] for c in changes if c["where"] == "backup_restore"} == {"copy_file_patterns", "copy_recent_hours"}


def test_every_backup_entry_states_its_server_metadata_switch():
    pg = {"backup_id": "PG", "db_type": "postgresql"}
    assert "server_metadata.enabled" in S.unstated(pg, kind=S.BACKUP_ENTRY)
    S.state_record(pg, kind=S.BACKUP_ENTRY)
    assert pg["server_metadata"] == {"enabled": False}
