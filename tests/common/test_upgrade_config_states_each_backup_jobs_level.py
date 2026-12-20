"""`upgrade-config` states every backup job's `level`, read from what the job already says (2.5.0, item 2.2.0.5, Q10).

Since 2.5.0 a backup runs the list of steps of its kind, and its kind is matched on its engine and its level - never on
its name: `full`, `database` or `nightly` is a label the operator chose. Until then the level was nowhere a field: a
SQL Server job said it in `env.BACKUP_LEVEL`, a PostgreSQL job in its engine's word (`incr`), an Oracle job as `0` or
`1`, and a WAL or archivelog job not at all - its script takes only logs. The upgrade reads the level from those, as
the run itself read them, and writes it; a job that tells neither is a conflict named with what it states, its file
left as it was: a level is the operator's to state, never guessed.
"""

from __future__ import annotations

import json

from dbabrain.common import config_upgrade


def _job(name, script, **env):
    return {"job": name, "script": script, "env": env}


def _config(tmp_path, *entries):
    data = tmp_path / "data"
    data.mkdir()
    (data / "restore_config.json").write_text(json.dumps({"backup_restore": {"backups": list(entries)}}, indent=4)
                                              + "\n", encoding="utf-8")
    return data


def _entry(backup_id, db_type, *jobs):
    return {"backup_id": backup_id, "db_type": db_type, "server_id": "SRV-01", "jobs": list(jobs)}


def _upgrade(data, *, dry_run=False):
    return config_upgrade.upgrade({"data_dir": str(data), "dry_run": dry_run, "steps": ["backup-level"]})


def _levels(data):
    document = json.loads((data / "restore_config.json").read_text(encoding="utf-8"))
    return {(entry["backup_id"], job["job"]): job.get("level") for entry in document["backup_restore"]["backups"]
            for job in entry["jobs"]}


def test_each_job_is_given_the_level_its_backup_level_or_its_script_takes(tmp_path):
    data = _config(
        tmp_path,
        _entry("MSSQL", "sqlserver", _job("full", "assets/backup/sqlserver/mssql_backup_database.sh", BACKUP_LEVEL="full"),
               _job("log", "assets/backup/sqlserver/mssql_backup_database.sh", BACKUP_LEVEL="log")),
        _entry("PG", "postgres", _job("database_full", "assets/backup/postgresql/pg_basebackup_database.sh",
                                      BACKUP_LEVEL="full"),
               _job("database", "assets/backup/postgresql/pg_basebackup_database.sh", BACKUP_LEVEL="incr"),
               _job("wal", "assets/backup/postgresql/pg_archive_wal.sh")),
        _entry("ORA", "oracle", _job("database", "assets/backup/oracle/oracle_rman_database.sh", BACKUP_LEVEL="1"),
               _job("archivelog", "assets/backup/oracle/oracle_rman_archivelog.sh")))

    _message, answer = _upgrade(data)

    assert _levels(data) == {("MSSQL", "full"): "full", ("MSSQL", "log"): "log", ("PG", "database_full"): "full",
                             ("PG", "database"): "diff", ("PG", "wal"): "log", ("ORA", "database"): "diff",
                             ("ORA", "archivelog"): "log"}
    (step,) = answer["steps"]
    (changed,) = [item for item in step["files"] if item["file"] == "restore_config.json"]
    assert changed["records_changed"] == 7 and changed["written"] is True
    assert all(change["field"] == "level" for change in changed["changes"])


def test_a_job_neither_its_backup_level_nor_its_script_tells_is_named_and_its_file_is_not_written(tmp_path):
    """A SQL Server script takes every level: without BACKUP_LEVEL it says none - and the job's name is not read."""
    data = _config(tmp_path, _entry("MSSQL", "sqlserver",
                                    _job("full", "assets/backup/sqlserver/mssql_backup_database.sh", BACKUP_LEVEL="full"),
                                    _job("diff", "assets/backup/sqlserver/mssql_backup_database.sh")))

    _message, answer = _upgrade(data)

    (step,) = answer["steps"]
    (item,) = [item for item in step["files"] if item["file"] == "restore_config.json"]
    (conflict,) = item["conflicts"]
    assert conflict["where"] == "backup_restore.backups[MSSQL].jobs[diff]"
    assert "state level full, diff or log on the job" in conflict["reason"]
    assert item["written"] is False
    assert _levels(data) == {("MSSQL", "full"): None, ("MSSQL", "diff"): None}, "nothing written beside a conflict"


def test_a_stated_level_its_backup_level_contradicts_is_a_conflict(tmp_path):
    data = _config(tmp_path, _entry("MSSQL", "sqlserver",
                                    {**_job("log", "assets/backup/sqlserver/mssql_backup_database.sh",
                                            BACKUP_LEVEL="log"), "level": "full"}))

    _message, answer = _upgrade(data)

    (item,) = [item for item in answer["steps"][0]["files"] if item["file"] == "restore_config.json"]
    assert "states level 'full' and its env.BACKUP_LEVEL names 'log'" in item["conflicts"][0]["reason"]


def test_a_plan_writes_nothing_and_a_second_run_finds_nothing_to_state(tmp_path):
    data = _config(tmp_path, _entry("PG", "postgresql", _job("wal", "assets/backup/postgresql/pg_archive_wal.sh")))

    _message, plan = _upgrade(data, dry_run=True)
    assert plan["records_changed"] == 1 and _levels(data) == {("PG", "wal"): None}

    _upgrade(data)
    _message, again = _upgrade(data)
    assert again["records_changed"] == 0 and _levels(data) == {("PG", "wal"): "log"}


def test_the_step_is_listed_in_the_usage():
    assert "backup-level" in config_upgrade.STEPS and "backup-level" in config_upgrade.USAGE
