"""A database installed on a Linux host itself - no container - is backed up, with its instance's own home (2.2, 1.606).

Every backup script has run on the host itself since 0.21.0 (``DOCKER_CONTAINER`` unset), but the resolver refused a
Linux source without a ``container_name`` until 2.2: rac01's Oracle, installed on the host, could not be backed up
("has no container_name"). An RMAN run there also took ``ORACLE_HOME`` from whatever the login profile said; the home
is the instance's fact (rules R59), so it is handed over and exported after the profile, as the SID is.
"""

from __future__ import annotations

import json
import subprocess
import shutil
from pathlib import Path

import pytest

from conftest import restore_target
from dbabrain.backup_restore.backup import BackupJob, BackupTarget, resolve_ssh_target
from dbabrain.backup_restore.spec_builder import SpecBuildError, backup_request_from_job
from dbabrain.lib.backup_scope import BackupScope
from dbabrain.lib.time_window import TimeWindow

HOME = "/u01/app/product/db26ai"
SCRIPTS = Path(__file__).resolve().parents[2] / "dbabrain" / "common" / "backup_scripts" / "oracle"


def _estate(tmp_path, **fields):
    restore_target(tmp_path, server_id="RAC01", oracle_home=HOME, instance_name="pridb1",
                   cmd_access={"enabled": True, "method": "ssh", "host": "192.0.2.139", "port": 22,
                               "auth_type": "password", "credential_name": "rac01_oracle"}, **fields)
    (tmp_path / "users.json").write_text(json.dumps({"remote_credentials": [
        {"server_id": "RAC01", "host": "192.0.2.139", "credentials": [{"credential_name": "rac01_oracle", "username": "oracle",
                                                "password_ref": "RAC01_ORACLE"}]}]}), encoding="utf-8")


def _job(**env):
    return BackupJob(backup_id="RAC01_DB", job="database", db_type="oracle", server_id="RAC01",
                     script="assets/backup/oracle/oracle_rman_database.sh", backup_dir="/u01/backup",
                     cleanup_retention=86400, time_window=TimeWindow(timeout=7200),
                     scope=BackupScope(databases=(), all_databases=True), env=dict(env))


def _request(target, **env):
    return backup_request_from_job(_job(**env), target=target, secrets={"RAC01_ORACLE": "pw"})


def test_a_linux_source_without_a_container_is_the_engine_on_the_host(tmp_path):
    _estate(tmp_path)
    target = resolve_ssh_target("RAC01", label="RAC01_DB/database", data_dir=tmp_path)
    assert (target.container_name, target.oracle_home, target.username) == ("", HOME, "oracle")


def test_oracle_on_the_host_is_handed_its_instances_home_and_no_container(tmp_path):
    _estate(tmp_path)
    env = _request(resolve_ssh_target("RAC01", label="RAC01_DB/database", data_dir=tmp_path))["env"]
    assert env["ORACLE_HOME"] == HOME and "DOCKER_CONTAINER" not in env


def test_a_job_naming_another_home_is_refused_one_home_is_the_instances(tmp_path):
    _estate(tmp_path)
    target = resolve_ssh_target("RAC01", label="RAC01_DB/database", data_dir=tmp_path)
    with pytest.raises(SpecBuildError, match="not RAC01's oracle_home"):
        _request(target, ORACLE_HOME="/opt/oracle/other")
    assert _request(target, ORACLE_HOME=HOME)["env"]["ORACLE_HOME"] == HOME


def test_an_instance_on_the_host_without_its_home_is_refused_before_anything_is_shipped():
    target = BackupTarget(server_id="RAC01", host="h", port=22, username="oracle", container_name="",
                          key_file=None, password_ref=None)
    with pytest.raises(SpecBuildError, match="states no oracle_home"):
        _request(target)


def test_in_a_container_the_images_home_is_used_and_none_is_handed_over():
    target = BackupTarget(server_id="RAC01", host="h", port=22, username="u", container_name="ora",
                          key_file=None, password_ref=None, oracle_home="")
    env = _request(target)["env"]
    assert env["DOCKER_CONTAINER"] == "ora" and "ORACLE_HOME" not in env


@pytest.mark.parametrize("script", ["oracle_rman_database.sh", "oracle_rman_archivelog.sh"])
def test_each_rman_script_exports_the_home_after_the_profile_wherever_rman_runs(script):
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    # rman is looked for, and every sqlplus / rman call runs, with the home exported first.
    assert 'run_db "${home_export}command -v rman' in text
    assert 'sid_export="${home_export}"' in text and 'sid_export="${home_export}export ORACLE_SID=' in text
    # A relative or odd path is refused before it is put in a command.
    assert "ORACLE_HOME must be an absolute path" in text


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize("home, exported", [
    (HOME, f"export ORACLE_HOME='{HOME}' PATH='{HOME}/bin':$PATH; "),
    ("", ""),
])
def test_the_home_export_the_script_builds_runs_in_bash(home, exported):
    """The block itself, run: the words every rman call is prefixed with."""
    text = (SCRIPTS / "oracle_rman_database.sh").read_text(encoding="utf-8")
    block = text[text.index('oracle_home="${ORACLE_HOME:-}"'):text.index("# $DOCKER_CONTAINER is optional")]
    # On stdin as bytes, as dbabrain ships a script (`bash -s`), and set in it: Windows' command line mangles the
    # quotes of a `bash -c` program, text mode would write CRLF, and Git Bash does not carry a child's environment.
    program = f"ORACLE_HOME='{home}'\nunset DOCKER_CONTAINER\n" + 'die() { echo DIE "$1"; exit 1; }\n' + block \
        + 'printf %s "$home_export"\n'
    out = subprocess.run(["bash", "-s"], input=program.encode(), capture_output=True, check=False).stdout.decode()
    assert out == exported
