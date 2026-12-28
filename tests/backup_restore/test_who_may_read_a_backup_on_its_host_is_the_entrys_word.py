"""Who may read the files of a Linux backup entry on their own host is stated by the entry, not opened to everybody by each run.

Every run ended with `chmod -R a+rX` on the whole folder, so that the login that copies the files could read them. Whoever may sign in to
that host could then take the database with them - and a PostgreSQL backup is not encrypted there. The copy needs it only where its login is
neither the owner of the files nor reads them inside a container; the entry says which since 2.10, and an upgrade writes what each ran on.

With it, `oracle_rman_configure`: whose RMAN settings the database runs on was the script's default until an entry stated it.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain import common
from dbabrain.backup_restore import backup
from dbabrain.lib.restore import stated

SCRIPTS = Path(common.__file__).parent / "backup_scripts"
LINUX = ["oracle/oracle_rman_database.sh", "oracle/oracle_rman_archivelog.sh", "postgresql/pg_basebackup_database.sh", "postgresql/pg_archive_wal.sh",
         "sqlserver/mssql_backup_database.sh"]
GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")
BASH = str(GIT_BASH) if GIT_BASH.is_file() else shutil.which("bash")
needs_bash = pytest.mark.skipif(not BASH, reason="the scripts are shell")


def _block(script: str) -> str:
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    start = text.index("# --- Who may read what lies there")
    return text[start:text.index("\nfi\n", start) + 4]


def _sets(tmp_path, script: str, readers: str, *, container="", unreadable=False) -> tuple[str, str]:
    lines = [f"readable_by={readers}", f"container={container}", "backup_dir=/bk", "chmod() { echo \"chmod $*\"; }", "run_db() { eval \"$1\"; }",
             "exec_here() { \"$@\"; }", f"find() {{ {'echo /bk/one' if unreadable else ':'}; }}", "id() { echo ops; }", _block(script)]
    run = tmp_path / "run.sh"
    run.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    done = subprocess.run([BASH, run.as_posix()], capture_output=True, text=True, timeout=60)
    return done.stdout.strip(), done.stderr


@needs_bash
@pytest.mark.parametrize("script", LINUX)
@pytest.mark.parametrize("readers, modes", [("owner", "go-rwx"), ("group", "g+rX,o-rwx"), ("everyone", "a+rX")])
def test_each_run_sets_what_the_entry_says_and_nothing_wider(tmp_path, script, readers, modes):
    assert _sets(tmp_path, script, readers) == (f"chmod -R {modes} /bk", "")


@needs_bash
@pytest.mark.parametrize("script", LINUX)
def test_a_login_that_copies_and_cannot_read_is_told_at_once_and_not_by_the_copy(tmp_path, script):
    assert "ops, the login that copies from here, cannot read all of /bk: state group or everyone" in _sets(tmp_path, script, "owner", unreadable=True)[1]
    assert _sets(tmp_path, script, "owner", unreadable=True, container="pg")[1] == "", "copied through the container, which reads as the engine or root"


@pytest.mark.parametrize("script", LINUX)
def test_a_script_told_nothing_backs_nothing_up(script):
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    assert 'readable_by="${BACKUP_FILES_READABLE_BY:-}"' in text and "BACKUP_FILES_READABLE_BY is not set - the entry states" in text
    assert text.count("a+rX") == 1, "only behind the entry's own everyone"


# -- the entry ------------------------------------------------------------------------------------------------------------------------ #
def _entry(**more):
    return {"backup_id": "E", "db_type": "oracle", "server_id": "S", "backup_dir": "/bk", "oracle_backup_method": "rman", "oracle_sid": "ORCL", "cleanup_retention": 1209600,
            "jobs": [{"job": "database", "level": "full", "script": "assets/backup/oracle/oracle_rman_database.sh", "env": {}, "databases": [], "all_databases": True}], **more}


def _load(entry):
    return backup._jobs_of_entry(0, entry)


def test_both_are_handed_to_every_job_of_the_entry():
    [job] = _load(_entry(backup_files_readable_by="owner", oracle_rman_configure="skip"))
    assert (job.env["BACKUP_FILES_READABLE_BY"], job.env["RMAN_CONFIGURE"]) == ("owner", "skip")


@pytest.mark.parametrize("more, why", [
    ({"backup_files_readable_by": "me"}, "backup_files_readable_by must be one of owner, group, everyone; got 'me'"),
    ({"backup_files_readable_by": True}, "must be one of owner, group, everyone"),
    ({"oracle_rman_configure": "yes"}, "oracle_rman_configure must be one of apply, skip"),
    ({"backup_files_readable_by": "owner", "backup_dir": "D:\\BK"}, "is a Linux host's"),
    ({"oracle_rman_configure": "apply", "oracle_backup_method": "exp"}, "is an RMAN entry's")])
def test_a_value_that_is_none_of_them_or_has_no_place_there_is_refused_by_name(more, why):
    with pytest.raises(ValueError, match=why.replace("(", "\\(")):
        _load(_entry(**more))


def test_a_job_that_says_otherwise_than_its_entry_is_refused():
    entry = _entry(oracle_rman_configure="apply")
    entry["jobs"][0]["env"] = {"RMAN_CONFIGURE": "skip"}
    with pytest.raises(ValueError, match="env.RMAN_CONFIGURE 'skip' is not the entry's oracle_rman_configure 'apply'"):
        _load(entry)


def _ran_on(name, entry):
    field = next(f for f in stated.BACKUP_ENTRY_FIELDS if f.name == name)
    return field.ran_on(entry, None, None) if callable(field.ran_on) else field.ran_on


def test_an_entry_that_states_neither_is_named_and_an_upgrade_writes_what_it_ran_on():
    entry = _entry()
    assert {"backup_files_readable_by", "oracle_rman_configure"} <= set(stated.unstated(entry, kind=stated.BACKUP_ENTRY))
    assert (_ran_on("backup_files_readable_by", entry), _ran_on("oracle_rman_configure", entry)) == ("everyone", "apply")
    entry["jobs"][0]["env"] = {"RMAN_CONFIGURE": "skip"}
    assert _ran_on("oracle_rman_configure", entry) == "skip", "a job's own word is carried to the entry"
    for other in ({**entry, "backup_dir": "D:\\BK"}, {**entry, "db_type": "sqlserver", "backup_dir": "C:\\BK"}):
        assert "backup_files_readable_by" not in stated.unstated(other, kind=stated.BACKUP_ENTRY)
    assert "oracle_rman_configure" not in stated.unstated({**entry, "oracle_backup_method": "exp"}, kind=stated.BACKUP_ENTRY)


def test_registering_an_entry_asks_for_both_and_writes_neither_by_itself(tmp_path):
    """What an old entry ran on is written for it by the upgrade. A new one has run on nothing: `apply` replaces the settings of a database
    whose owner was not asked, and `everyone` opens its backups."""
    from dbabrain.backup_restore import registration

    entry = _entry(server_id="ORA", active=False)
    entry["jobs"][0].update({"time_window": {"from_hour": 1, "to_hour": 3, "repeat_interval": 72000},
                             "notify": {name: {"enabled": True, "telegram_chat": ""} for name in ("logging_on_run", "alert_on_error")}})
    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [{"server_id": "ORA", "db_type": "oracle"}]}), encoding="utf-8")

    with pytest.raises(registration.RegistrationError, match="backup_files_readable_by: owner, group or everyone.*oracle_rman_configure: apply or skip.*SHOW ALL"):
        registration.add_backup(json.loads(json.dumps(entry)), data_dir=tmp_path)
    assert not (tmp_path / "restore_config.json").exists()

    registration.add_backup({**entry, "backup_files_readable_by": "owner", "oracle_rman_configure": "skip"}, data_dir=tmp_path)
    [written] = json.loads((tmp_path / "restore_config.json").read_text(encoding="utf-8"))["backup_restore"]["backups"]
    assert (written["backup_files_readable_by"], written["oracle_rman_configure"]) == ("owner", "skip")


def test_both_ask_the_console_for_an_admin():
    from dbabrain.lib.config_exec_fields import EXEC_FIELDS

    assert {"backup_files_readable_by", "oracle_rman_configure"} <= EXEC_FIELDS["restore_config.json"]
    assert json.dumps(sorted(stated.HOME[stated.BACKUP_JOB][1])).count("backup_files_readable_by") == 1, "the entry's, never a job's"
