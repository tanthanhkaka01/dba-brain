"""A SQL Server backup names the login it signs in as - ``sa`` is never assumed (1.518, the operator 2026-12-10).

A SQL Server backup job whose entry hands its script ``env_secrets.MSSQL_PASSWORD`` signs in with a SQL
login. Which login was ``env.MSSQL_USER``, and when a job left it out the Linux script (``${MSSQL_USER:-sa}``),
the drill's restore script and the prune's listing all signed in as ``sa`` - the most powerful login there
is, chosen by the code where nobody reading the config could see it. The operator: *sa must not be the
default*. So:

* the job states ``env.MSSQL_USER`` wherever its entry hands a password, and a job that does not is refused
  in its own run, naming the field;
* ``upgrade-config`` writes the ``sa`` such a job ran as, where a reader sees it and can put a login of its
  own in its place;
* a job without a password (the Windows script on Windows authentication) states no user;
* the shipped scripts refuse an empty ``MSSQL_USER`` instead of reaching for ``sa``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from conftest import whole

from dbabrain.backup_restore.backup import load_backup_jobs
from dbabrain.lib.restore import stated as S

ROOT = Path(__file__).resolve().parents[2]
WINDOW = {"from_hour": 1, "to_hour": 4, "repeat_interval": 72000, "retry_interval": 1800, "timeout": 7200}
RULE = {"enabled": True, "telegram_chat": "backup", "chat_id": ""}


def _job(**over):
    job = {"job": "full", "script": "assets/backup/sqlserver/mssql_backup_database.sh", "databases": ["APPDB"],
           "all_databases": False, "time_window": dict(WINDOW),
           "notify": {"logging_on_run": dict(RULE), "alert_on_warning": dict(RULE), "alert_on_error": dict(RULE)}, "env": {}}
    job.update(over)
    return job


def _entry(job, *, db_type="sqlserver", secrets=None):
    return {"backup_id": "ACME_APPDB", "server_id": "ACME-192-0-2-10", "db_type": db_type, "backup_dir": "/b",
            "cleanup_retention": 8 * 86400, "env_secrets": {"MSSQL_PASSWORD": "ACME_SQL_PW"} if secrets is None
            else secrets, "jobs": [job]}


def test_a_job_handed_a_password_and_no_user_leaves_its_login_unstated():
    job = _job()
    assert "env.MSSQL_USER" in S.unstated(job, kind=S.BACKUP_JOB, parent=_entry(job))


def test_a_job_that_names_its_login_states_it():
    job = _job(env={"MSSQL_USER": "backup_op"})
    assert "env.MSSQL_USER" not in S.unstated(job, kind=S.BACKUP_JOB, parent=_entry(job))


def test_a_job_on_windows_authentication_states_no_user():
    job = _job(script="assets/backup/sqlserver/mssql_backup_database.ps1")
    assert "env.MSSQL_USER" not in S.unstated(job, kind=S.BACKUP_JOB, parent=_entry(job, secrets={}))


def test_another_engine_states_no_sql_server_login():
    job = _job()
    assert "env.MSSQL_USER" not in S.unstated(job, kind=S.BACKUP_JOB, parent=_entry(job, db_type="postgresql"))


def test_upgrade_config_writes_the_sa_the_job_ran_as_where_a_reader_sees_it():
    job = _job()
    writes = S.state_record(job, kind=S.BACKUP_JOB, parent=_entry(job))
    assert ("env.MSSQL_USER", "sa") in writes
    assert job["env"]["MSSQL_USER"] == "sa"
    assert "env.MSSQL_USER" not in S.unstated(job, kind=S.BACKUP_JOB, parent=_entry(job))


def test_the_loader_carries_the_unstated_login_into_the_jobs_own_refusal(tmp_path):
    path = tmp_path / "restore_config.json"
    entry = whole("backup_entry", _entry(whole("backup_job", _job())))
    path.write_text(json.dumps({"backup_restore": {"backups": [entry]}}), encoding="utf-8")
    (job,) = load_backup_jobs(path)
    assert "env.MSSQL_USER" in job.unstated


def test_no_shipped_sql_server_script_reaches_for_sa():
    scripts = [ROOT / "dbabrain/common/backup_scripts/sqlserver/mssql_backup_database.sh",
               ROOT / "dbabrain/common/restore_scripts/sqlserver/mssql_restore.sh"]
    for script in scripts:
        text = script.read_text(encoding="utf-8")
        assert not re.search(r"MSSQL_USER:-sa\b", text), script.name
        assert 'die "MSSQL_USER is not set' in text, script.name
