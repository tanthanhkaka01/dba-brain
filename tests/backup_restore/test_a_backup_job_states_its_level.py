"""Every backup job states its `level` - full, diff or log - and the loader holds it to what the job's
`env.BACKUP_LEVEL` says (2.5.0, item 2.2.0.5, Q10).

Why it matters: a backup's run follows the list of steps of its kind, matched on its engine and its level. Read off the
job's name, a job named `database` that takes an incremental would run a full's list - no recover step, and its
failures never carried on. So the level is a field the job states (rules R50), and a job whose `BACKUP_LEVEL` names
another level is refused when the file is read: one run, one level. A job that states none is loaded and refused
inside its own run, by name, as every field a default would decide.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from dbabrain.backup_restore import backup as B

EXAMPLE = Path(__file__).resolve().parents[2] / "data" / "restore_config.example.json"


def _config(tmp_path, change):
    document = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    change(document)
    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps(document, indent=4), encoding="utf-8")
    return path


def _job(document, backup_id, job):
    entry = next(item for item in document["backup_restore"]["backups"] if item["backup_id"] == backup_id)
    return next(item for item in entry["jobs"] if item["job"] == job)


def test_the_shipped_example_states_a_level_on_every_job(tmp_path):
    path = tmp_path / "restore_config.json"
    shutil.copy(EXAMPLE, path)
    jobs = B.load_backup_jobs(path)
    assert {(job.backup_id, job.job): job.level for job in jobs} == {
        ("ACME_APPDB_FULL", "database"): "full", ("ACME_APPDB_FULL", "log"): "log",
        ("ACME_SALESDB_BASEBACKUP", "database_full"): "full", ("ACME_SALESDB_BASEBACKUP", "database"): "diff"}
    assert all("level" not in job.unstated for job in jobs)


def test_a_job_that_states_no_level_is_left_out_by_name_when_the_file_is_read(tmp_path, capsys):
    """The reference requires it: the job is left out, said with the field, and the entry's other jobs still load."""
    path = _config(tmp_path, lambda document: _job(document, "ACME_APPDB_FULL", "log").pop("level"))
    jobs = B.load_backup_jobs(path)
    assert ("ACME_APPDB_FULL", "log") not in {(job.backup_id, job.job) for job in jobs}
    assert ("ACME_APPDB_FULL", "database") in {(job.backup_id, job.job) for job in jobs}
    assert "level: Field required" in capsys.readouterr().err


def test_a_job_loaded_without_its_level_is_refused_inside_its_own_run(tmp_path):
    """Read from a file the reference does not check (a candidate document), the job loads - and its run refuses it,
    by name, before anything reaches its host."""
    path = _config(tmp_path, lambda document: _job(document, "ACME_APPDB_FULL", "log").pop("level"))
    candidate = path.with_name("candidate.json")
    path.rename(candidate)
    [job] = [job for job in B.load_backup_jobs(candidate) if job.job == "log"]
    assert job.level == "" and "level" in job.unstated
    with pytest.raises(Exception, match="level"):
        B.require_job_stated(job)


def test_a_level_outside_full_diff_and_log_is_refused_by_name(tmp_path, capsys):
    path = _config(tmp_path, lambda document: _job(document, "ACME_APPDB_FULL", "log").update(level="incr"))
    jobs = B.load_backup_jobs(path)
    assert ("ACME_APPDB_FULL", "log") not in {(job.backup_id, job.job) for job in jobs}
    assert "level" in capsys.readouterr().err
    with pytest.raises(ValueError, match="ACME_APPDB_FULL.log.level must be one of full, diff, log"):
        B.load_backup_jobs(path.rename(path.with_name("candidate.json")), strict=True)


def test_a_level_its_backup_level_contradicts_is_refused_when_the_file_is_read(tmp_path):
    path = _config(tmp_path, lambda document: _job(document, "ACME_SALESDB_BASEBACKUP", "database").update(
        level="full"))
    jobs = B.load_backup_jobs(path)
    assert [refused["backup_id"] for refused in jobs.refused] == ["ACME_SALESDB_BASEBACKUP"]
    with pytest.raises(ValueError, match="one run, one level"):
        B.load_backup_jobs(path, strict=True)
