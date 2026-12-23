import json
from datetime import datetime, timedelta, timezone

import pytest

from dbabrain.backup_restore.backup import (
    BackupJob,
    load_backup_jobs,
    select_due_backup_jobs,
)
from dbabrain.lib.time_window import TimeWindow
from conftest import shipped_config, whole


def _config(tmp_path, jobs=None, *, active=True):
    payload = {
        "backup_restore": {
            "backups": [
                whole("backup_entry", {
                    "backup_id": "ORA_PRIMARY",
                    "active": active,
                    "db_type": "oracle",
                    "server_id": "CLOUD-ORA-1521",
                    "backup_dir": "/opt/oracle/backup/dbops",
                    # One window per file type, on the entry (1.232; one place since 1.518).
                    "cleanup_retention": {"RMAN_L0": 1209600, "ARCHIVELOG": 604800, "default": 1209600},
                    "jobs": [whole("backup_job", job) for job in jobs
                             or [
                                 {
                                     "job": "database",
                                     "script": "assets/backup/oracle/oracle_rman_database.sh",
                                     "time_window": {"repeat_interval": 86400, "timeout": 7200},
                                 },
                                 {
                                     "job": "archivelog",
                                     "script": "assets/backup/oracle/oracle_rman_archivelog.sh",
                                     "time_window": {"repeat_interval": 900, "timeout": 1800},
                                 },
                             ]],
                })
            ]
        }
    }
    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class _Row(dict):
    """Stands in for the sqlite3.Row returned by fetch_latest_job_runs_by_job_code."""


def _run_row(*, status, minutes_ago):
    started = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return _Row(status=status, started_at=started.strftime("%Y-%m-%dT%H:%M:%SZ"))


def _job(job="archivelog", *, repeat=900, timeout=1800, active=True, window=None):
    return BackupJob(
        backup_id="ORA_PRIMARY",
        job=job,
        db_type="oracle",
        server_id="CLOUD-ORA-1521",
        script="assets/backup/oracle/oracle_rman_archivelog.sh",
        backup_dir="/opt/oracle/backup/dbops",
        cleanup_retention=604800,
        time_window=window or TimeWindow(repeat_interval=repeat, timeout=timeout),
        active=active,
    )


def test_load_backup_jobs_expands_one_job_per_entry(tmp_path):
    jobs = load_backup_jobs(_config(tmp_path))

    assert [item.label for item in jobs] == ["ORA_PRIMARY/database", "ORA_PRIMARY/archivelog"]
    database, archivelog = jobs
    # Each job reads its entry's windows: the level 0 kept 14 days, the archived logs 7.
    assert database.retention.window_for("RMAN_L0") == archivelog.retention.window_for("RMAN_L0") == 14 * 86400
    assert archivelog.retention.window_for("ARCHIVELOG") == 7 * 86400
    assert database.backup_dir == "/opt/oracle/backup/dbops"
    # The job code is what carries the schedule state between runs.
    assert database.job_code == "backup_restore.backup_job.ORA_PRIMARY.database"


def test_load_backup_jobs_entry_active_false_disables_every_job(tmp_path):
    jobs = load_backup_jobs(_config(tmp_path, active=False))

    assert jobs and all(not item.active for item in jobs)


@pytest.mark.parametrize("word", ["false", "no", "0", "off"])
def test_an_entry_switched_off_in_a_word_runs_nothing(tmp_path, word):
    # 2.2, 1.617: bool("false") is True - an entry written "active": "false" ran every job. It was then read
    # as off; since P4 the entry's model takes only true or false, so the worded one is left out, by name.
    jobs = load_backup_jobs(_config(tmp_path, active=word))

    assert list(jobs) == []
    [refused] = jobs.refused
    assert refused["backup_id"] == "ORA_PRIMARY" and "active: Input should be a valid boolean" in refused["reason"]


def test_load_backup_jobs_rejects_duplicate_job_names(tmp_path):
    duplicate = [
        {"job": "database", "script": "a.sh", "time_window": {"repeat_interval": 60}},
        {"job": "database", "script": "b.sh", "time_window": {"repeat_interval": 60}},
    ]
    with pytest.raises(ValueError, match="Duplicate backup job"):
        load_backup_jobs(_config(tmp_path, duplicate), strict=True)


def test_load_backup_jobs_requires_backup_dir(tmp_path):
    payload = {
        "backup_restore": {
            "backups": [
                {
                    "backup_id": "ORA",
                    "server_id": "S1",
                    "jobs": [{"job": "database", "script": "a.sh"}],
                }
            ]
        }
    }
    path = tmp_path / "c.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="requires backup_dir"):
        load_backup_jobs(path, strict=True)


def test_a_config_without_backups_falls_back_to_the_canonical_file(tmp_path, monkeypatch):
    """The scheduled command runs with --config config.json, which carries app settings but no
    backup entries; without the fallback the daemon would silently back nothing up."""
    import dbabrain.backup_restore.backup as backup_module

    canonical = tmp_path / "restore_config.json"
    canonical.write_text(
        json.dumps(
            {
                "backup_restore": {
                    "backups": [
                        whole("backup_entry", {
                            "backup_id": "FROM_CANONICAL",
                            "server_id": "S1",
                            "backup_dir": "/backup",
                            "cleanup_retention": 1209600,
                            "jobs": [whole("backup_job", {"job": "database", "script": "a.sh",
                                                          "time_window": {"repeat_interval": 60}})],
                        })
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(backup_module, "DEFAULT_RESTORE_CONFIG_PATH", canonical)

    app_config = tmp_path / "config.json"
    app_config.write_text(json.dumps({"app_name": "dbabrain"}), encoding="utf-8")

    assert [item.backup_id for item in load_backup_jobs(app_config)] == ["FROM_CANONICAL"]


def test_an_explicit_backups_list_is_not_replaced_by_the_fallback(tmp_path, monkeypatch):
    import dbabrain.backup_restore.backup as backup_module

    canonical = tmp_path / "canonical_restore_config.json"
    canonical.write_text(
        json.dumps({"backup_restore": {"backups": [
            {"backup_id": "CANONICAL", "server_id": "S", "backup_dir": "/b", "cleanup_retention": 1209600,
             "jobs": [{"job": "database", "script": "a.sh", "time_window": {"repeat_interval": 60}}]}
        ]}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(backup_module, "DEFAULT_RESTORE_CONFIG_PATH", canonical)

    assert {item.backup_id for item in load_backup_jobs(_config(tmp_path))} == {"ORA_PRIMARY"}


def test_an_empty_backups_array_means_none_configured(tmp_path, monkeypatch):
    """An explicit empty list is a decision ("nothing to back up here"), not a missing section."""
    import dbabrain.backup_restore.backup as backup_module

    monkeypatch.setattr(backup_module, "DEFAULT_RESTORE_CONFIG_PATH", tmp_path / "missing.json")
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"backup_restore": {"backups": []}}), encoding="utf-8")

    assert load_backup_jobs(path) == []


def test_due_when_never_run():
    assert [item.label for item in select_due_backup_jobs(jobs=[_job()], latest_runs={})] == [
        "ORA_PRIMARY/archivelog"
    ]


def test_not_due_before_the_repeat_interval_elapses():
    job = _job(repeat=900)
    latest = {job.job_code: _run_row(status="DONE", minutes_ago=5)}

    assert select_due_backup_jobs(jobs=[job], latest_runs=latest) == []


def test_due_again_after_the_repeat_interval():
    job = _job(repeat=900)
    latest = {job.job_code: _run_row(status="DONE", minutes_ago=20)}

    assert select_due_backup_jobs(jobs=[job], latest_runs=latest) == [job]


def test_a_running_job_is_not_started_a_second_time():
    # Two RMAN sessions against the same database is the failure this prevents.
    job = _job(repeat=900, timeout=1800)
    latest = {job.job_code: _run_row(status="RUNNING", minutes_ago=2)}

    assert select_due_backup_jobs(jobs=[job], latest_runs=latest) == []


def test_a_stale_running_job_is_recovered_after_its_timeout():
    job = _job(repeat=900, timeout=1800)
    latest = {job.job_code: _run_row(status="RUNNING", minutes_ago=60)}

    assert select_due_backup_jobs(jobs=[job], latest_runs=latest) == [job]


def test_a_failed_job_backs_off_on_retry_interval():
    job = _job(window=TimeWindow(repeat_interval=86400, retry_interval=3600, timeout=7200))
    too_soon = {job.job_code: _run_row(status="ERROR", minutes_ago=10)}
    elapsed = {job.job_code: _run_row(status="ERROR", minutes_ago=90)}

    assert select_due_backup_jobs(jobs=[job], latest_runs=too_soon) == []
    assert select_due_backup_jobs(jobs=[job], latest_runs=elapsed) == [job]


def test_inactive_job_is_never_due():
    assert select_due_backup_jobs(jobs=[_job(active=False)], latest_runs={}) == []


def test_time_window_hours_gate_the_job():
    # A window of 01:00-05:00 must not run at 14:00 even when the interval has elapsed.
    job = _job(window=TimeWindow(from_hour=1, to_hour=5, repeat_interval=86400))
    afternoon = datetime(2026, 7, 25, 14, 0).astimezone()
    night = datetime(2026, 7, 25, 2, 0).astimezone()

    assert select_due_backup_jobs(jobs=[job], latest_runs={}, local_now=afternoon) == []
    assert select_due_backup_jobs(jobs=[job], latest_runs={}, local_now=night) == [job]


# ---------------------------------------------------------------------------
# Secrets reach a backup script without living in the committed config
# ---------------------------------------------------------------------------
#
# The resolving moved from ``backup._script_env`` to ``spec_builder.backup_request_from_job`` when
# execution went down to ``common``: reading the secret store is the app's half of the split, and
# the spec below it carries values only. Same two rules, asserted where they now live.
def _job_and_target(**over):
    from dbabrain.backup_restore.backup import BackupJob, BackupTarget
    from dbabrain.lib.backup_scope import BackupScope
    from dbabrain.lib.time_window import TimeWindow

    fields = dict(
        backup_id="CLOUD_MSSQL_HA_PRIMARY", job="full", db_type="sqlserver",
        server_id="S", script="assets/backup/sqlserver/mssql_backup_database.sh",
        backup_dir="/b", cleanup_retention=14 * 86400, time_window=TimeWindow(timeout=3600),
        # Every job states its databases (0.34.0); this one takes every user database.
        scope=BackupScope(databases=(), all_databases=True),
    )
    fields.update(over)
    target = BackupTarget(server_id="S", host="h", username="u", container_name="c",
                          port=22, key_file=None, password_ref=None)
    return BackupJob(**fields), target


def test_env_secrets_are_resolved_from_the_store_not_the_config():
    """A SQL Server backup needs a login password and an encryption passphrase. Putting
    either in `env` would put it in a committed file, so a job names the *ref* and the value
    is fetched at run time."""
    # The app builds the *request*; parsing it into a spec is `common`'s side of the boundary,
    # which this test may cross because a test is not an app.
    from dbabrain.backup_restore.spec_builder import backup_request_from_job
    from dbabrain.common.backup.spec import parse_backup_spec

    job, target = _job_and_target(
        env={"BACKUP_LEVEL": "full"},
        env_secrets={"MSSQL_PASSWORD": "MSSQL_HA_CLOUD_PASSWORD"},
    )

    spec = parse_backup_spec(backup_request_from_job(
        job, target=target, secrets={"MSSQL_HA_CLOUD_PASSWORD": "s3cret"}))

    assert spec.env["MSSQL_PASSWORD"] == "s3cret"
    assert spec.env["BACKUP_LEVEL"] == "full"
    assert "MSSQL_HA_CLOUD_PASSWORD" not in spec.env.values()   # the ref name is not the value


def test_a_missing_secret_ref_fails_the_job_instead_of_running_without_it():
    """Silently omitting the passphrase would produce an *unencrypted* backup that reports
    success — the failure would only surface when someone needs the encryption."""
    from dbabrain.backup_restore.spec_builder import backup_request_from_job

    job, target = _job_and_target(
        env_secrets={"BACKUP_ENCRYPTION_PASSWORD": "TOKEN_203_0_113_188_BACKUP_ENC"})

    # Refused while the request is built, before anything is handed over — a missing secret must
    # never reach the CLI as an empty value.
    with pytest.raises(ValueError, match="TOKEN_203_0_113_188_BACKUP_ENC"):
        backup_request_from_job(job, target=target, secrets={})


def test_the_ssh_password_is_read_from_the_store_even_when_the_job_has_no_env_secrets(monkeypatch):
    """The SSH password is a secret the *spec* needs, so the store is read for it too.

    The store used to be read only when the job declared ``env_secrets``, which was true while
    ``execute_over_ssh`` resolved ``password_ref`` itself, lazily. Once the transport moved to
    ``common.backup`` the password had to be resolved up front into ``spec.host.password`` — and
    every password-auth job that decrypted nothing else built its spec against an empty store and
    failed on "password_ref ... is not in the secret store". That took out every ACME_* backup at
    once while the key-auth CLOUD_* ones kept running, because a key needs nothing decrypted.
    """
    from dbabrain.backup_restore import backup as backup_module
    from dbabrain.backup_restore.backup import BackupTarget, execute_backup_job

    job, _ = _job_and_target(env_secrets={})
    target = BackupTarget(server_id="S", host="192.0.2.249", username="tuser",
                          container_name="c", port=22, key_file=None,
                          password_ref="REMOTE_192_0_2_249_TUSER")

    monkeypatch.setattr(backup_module, "_load_secrets",
                        lambda **_: {"REMOTE_192_0_2_249_TUSER": "ssh-pw"})
    shipped = {}

    # Stubbed at the CLI boundary since 2026-08-15: the backup itself now runs in
    # `dbabrain.common.cli backup-database`, so patching `common.backup.run_backup` would patch a
    # function in this process that nothing here calls. What is asserted is unchanged — the
    # resolved SSH password has to reach the request the app hands over.
    def fake_cli(command, request):
        shipped["command"], shipped["request"] = command, request
        return True, {"status": "done", "exit_code": 0, "duration_ms": 1,
                      "stdout": "", "stderr": "", "error": None}, ""

    monkeypatch.setattr(backup_module.common_cli, "run_allowing_failure", fake_cli)

    result = execute_backup_job(job, target=target)

    assert result.status == "done"
    assert shipped["command"] == "backup-database"
    assert shipped["request"]["host"]["password"] == "ssh-pw"


# ---------------------------------------------------------------------------
# One word for the operator, three vocabularies for the engines
# ---------------------------------------------------------------------------
def test_one_backup_type_word_maps_to_each_engines_own_level():
    """RMAN counts levels, pg_basebackup names them, SQL Server has native terms. Making the
    operator remember which is which is how a "full" backup gets taken as an incremental."""
    from dbabrain.backup_restore.backup import backup_level_for

    assert backup_level_for("oracle", "full") == "0"
    assert backup_level_for("oracle", "diff") == "1"
    assert backup_level_for("postgresql", "full") == "full"
    assert backup_level_for("postgresql", "diff") == "incr"
    assert backup_level_for("sqlserver", "full") == "full"
    assert backup_level_for("sqlserver", "diff") == "diff"
    assert backup_level_for("sqlserver", "log") == "log"


def test_asking_an_engine_for_a_level_it_does_not_have_is_refused():
    """Oracle/PostgreSQL take their log backups through a different script, so `log` here is a
    mistake — passing an unrecognised value into a shell script would fail far from the cause."""
    from dbabrain.backup_restore.backup import backup_level_for

    with pytest.raises(ValueError, match="no 'log' level"):
        backup_level_for("oracle", "log")
    with pytest.raises(ValueError, match="no 'log' level"):
        backup_level_for("postgresql", "log")


def test_every_engine_script_job_states_its_level_and_its_days():
    """The inverse of what this asserted until 2026-09-21, and the inversion is the fix.

    These entries used to pass **no** level, because the PostgreSQL and Oracle scripts chose one by
    comparing a weekday against 7. That comparison read the container **host's** clock whenever
    dbabrain did not pass ``DBABRAIN_WEEKDAY`` — a different day from the one the daemon evaluated the
    same job's ``from_hour`` on — and on 2026-09-19 the two disagreed and five incrementals ran on
    the night the weekly full was due.

    So the level is now stated in the job, and the day is ``time_window.weekdays``. A job that states
    neither would silently take an incremental for ever, which is the failure this holds the config
    to: nothing weekly, and nothing saying so.

    Two shapes are allowed, because the estate runs both. The nightly one splits the **week**: a
    full on one day, the incremental on the other six, between 01:00 and 05:00. A lab's soak cycle
    (the release procedure's hourly backup and restore drill) splits the **hour** instead: every
    level runs every day, each in minutes of its own. That one still states its days - all seven -
    so an absent ``weekdays`` is never a reader's guess between "every day" and "forgotten"; the
    0.29.0 full suite caught the lab entries without it.
    """
    from dbabrain.backup_restore.backup import load_backup_jobs

    # The ids are read from the config rather than named — see the note in the sqlserver-levels
    # test above. What identifies these entries is what they are: the `database*` jobs of an engine
    # whose script takes the level it is given.
    jobs = [j for j in load_backup_jobs(shipped_config("restore_config.json"))
            if j.job.startswith("database") and j.db_type in ("oracle", "postgresql")]
    assert jobs, "no engine-script database backup in the shipped config"

    by_entry: dict[str, list] = {}
    for job in jobs:
        assert job.env.get("BACKUP_LEVEL"), f"{job.label} states no BACKUP_LEVEL"
        assert job.time_window.weekdays, f"{job.label} states no weekdays"
        # weekdays says WHICH day; repeat_interval still says whether it is due. An interval of a
        # day or more lets the due moment walk past the window and skip whole cycles.
        assert job.time_window.repeat_interval < 86400, f"{job.label} repeats less often than daily"
        by_entry.setdefault(job.backup_id, []).append(job)

    for backup_id, stated in by_entry.items():
        # Which days are covered is said by the jobs that run: the store's incremental is switched off and its FULL runs
        # every night until its PostgreSQL is 18.7 (2.7.0.72). An entry switched off whole is read as it is stated.
        entry_jobs = [job for job in stated if job.active] or stated
        levels = {job.env["BACKUP_LEVEL"] for job in entry_jobs}
        assert len(levels) == len(entry_jobs), f"{backup_id} repeats a level across its jobs"

        windows = [job.time_window for job in entry_jobs]
        if all(w.from_hour is None and w.from_minute is not None and w.to_minute is not None
               for w in windows):
            # The hourly cycle: every level every day, and no two levels in the same minutes - an
            # overlap is two levels racing for the same slot.
            for job in entry_jobs:
                assert sorted(job.time_window.weekdays) == [1, 2, 3, 4, 5, 6, 7], \
                    f"{job.label} runs hourly but not every day"
            minutes = [minute for w in windows for minute in range(w.from_minute, w.to_minute + 1)]
            assert len(minutes) == len(set(minutes)), f"{backup_id} overlaps its minute windows"
            continue

        # The nightly split: every level of the entry in one window of the night - which hours is the
        # entry's own word (rac01 runs 01-03), not this test's.
        hours = {(job.time_window.from_hour, job.time_window.to_hour) for job in entry_jobs}
        assert len(hours) == 1, f"{backup_id} runs its levels in different windows: {sorted(hours)}"
        [(from_hour, to_hour)] = hours
        assert from_hour is not None and to_hour is not None and from_hour < to_hour, backup_id
        # Together they must cover all seven days exactly once: a gap is a day with no backup, and
        # an overlap is two levels racing for the same night.
        covered = [day for job in entry_jobs for day in job.time_window.weekdays]
        assert sorted(covered) == [1, 2, 3, 4, 5, 6, 7], f"{backup_id} covers {sorted(covered)}"


def test_force_skips_the_schedule_but_not_a_run_already_in_flight():
    """Conflating the two started two copies of the same restore against one database, each
    waiting on the other. --force is about the *schedule*."""
    from datetime import datetime, timedelta, timezone
    from dbabrain.backup_restore import schedule

    def row(status, minutes_ago=1):
        started = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        return {"status": status, "started_at": started.strftime("%Y-%m-%dT%H:%M:%SZ")}

    latest = {"j": row("RUNNING"), "k": row("DONE"), "m": row("ERROR")}

    assert schedule.is_running("j", latest) is True
    assert schedule.is_running("k", latest) is False
    assert schedule.is_running("m", latest) is False
    assert schedule.is_running("never-run", latest) is False


def _inactive_backup_ids(config_path: str) -> list[str]:
    """Backup ids currently switched off in the config, read straight from the file."""
    import json

    with open(config_path, encoding="utf-8") as handle:
        data = json.load(handle)
    found: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("backup_id") and node.get("active") is False:
                found.append(str(node["backup_id"]))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    return found


def test_an_empty_config_says_so_rather_than_printing_a_bare_header():
    from dbabrain.backup_restore.cli import _format_backup_list

    assert "No active backup entries" in _format_backup_list([])


def test_a_config_where_everything_is_off_says_so_instead_of_looking_empty():
    """"No active entries" plus the count is the difference between "nothing is configured"
    and "everything is switched off" - two very different things to be told at 3am."""
    from dbabrain.backup_restore.cli import _format_backup_list

    class _Off:
        active = False

    text = _format_backup_list([_Off(), _Off()])

    assert "No active backup entries" in text
    assert "2 inactive backups hidden" in text


def _restore_entries(path=shipped_config("restore_config.json")):
    """Both loaders' entries, split active/inactive. The listing must account for all of them."""
    from dbabrain.backup_restore.config import load_restore_configs
    from dbabrain.backup_restore.restore_script import load_script_restores

    smb = load_restore_configs(path)
    scripts = load_script_restores(path)
    active = [e.restore_id for e in list(smb) + list(scripts) if e.active]
    inactive = [e.restore_id for e in list(smb) + list(scripts) if not e.active]
    return smb, scripts, active, inactive




def test_a_failed_backup_says_why_in_the_message_not_only_in_error_text():
    """`error_text` and `message` both reach the run row, but only `message` reaches backup.log,
    the Telegram alert and the workflow summary.

    Measured 2026-09-15: the store's own base backup failed every cycle and every place a person
    looks said `Backup .../database finished: error (exit 1)`. The reason — `pg_basebackup failed
    (level=INCR); partial target removed` — was in `job_runs.error_text`, which you reach by
    writing SQL against the store you are trying to back up. An exit code is not a diagnosis.
    """
    import inspect

    from dbabrain.backup_restore import backup

    source = inspect.getsource(backup.run_claimed_backup_job)

    assert "_reason" in source and "result.error_text" in source, (
        "the message must carry the script's own words when the job failed")


def test_the_reason_is_only_added_to_a_failure():
    """A successful backup has nothing to explain, and `error_text` on a `done` row is noise."""
    import inspect

    from dbabrain.backup_restore import backup

    source = inspect.getsource(backup.run_claimed_backup_job)

    assert 'if result.status != "done" and _reason:' in source
