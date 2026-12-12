"""A host states its shell and that shell's version; a script needing more is refused before it is shipped (ORD 518).

A Windows Server 2012 host runs PowerShell 3.0. The SQL Server backup script used a 5.0 cmdlet, and its first
FULL died on the host at night, 0.7 s in, with a message about `&` that said nothing about versions. The owner,
2026-12-09: the configuration should say plainly what runs there - PowerShell, bash over SSH - and which version.
So ``cmd_access`` carries ``shell_version`` beside ``shell``, the script states its minimum the way PowerShell
itself reads it (``#Requires -Version``), and the backup request is refused when the two disagree - in the dry
run as well, before anything reaches the host. A host that states no version is not refused: not stated is a
state, and every host stated nothing until this.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import spec_builder
from dbabrain.backup_restore.backup import BackupJob
from dbabrain.lib.backup_scope import BackupScope
from dbabrain.lib import cmd_access, errors
from dbabrain.lib.time_window import parse_time_window_config

SCRIPT = Path(spec_builder.__file__).resolve().parents[1] / "common/backup_scripts/sqlserver/mssql_backup_database.ps1"
NEEDS_3 = "# a backup\n#Requires -Version 3.0\nWrite-Output 'RESULT=ok'\n"


def test_the_shipped_sql_server_script_states_powershell_3_as_its_minimum():
    assert cmd_access.script_minimum_version(SCRIPT.read_text(encoding="utf-8"), "powershell") == "3.0"


@pytest.mark.parametrize("stated", ["3.0", "5.1", "7.4", "3"])
def test_a_host_at_or_above_the_minimum_runs_it(stated):
    assert cmd_access.script_refusal("backup.ps1", NEEDS_3, shell="powershell", shell_version=stated) == ""


def test_a_host_below_the_minimum_is_refused_naming_both_versions():
    said = cmd_access.script_refusal("backup.ps1", NEEDS_3, shell="powershell", shell_version="2.0")
    assert "needs powershell 3.0" in said and "states powershell 2.0" in said and "cmd_access.shell_version" in said


def test_a_host_that_states_no_version_is_not_refused():
    assert cmd_access.script_refusal("backup.ps1", NEEDS_3, shell="powershell", shell_version="") == ""


def test_a_script_for_another_interpreter_is_refused():
    said = cmd_access.script_refusal("backup.ps1", NEEDS_3, shell="cmd", shell_version="")
    assert "powershell script" in said and "cmd_access.shell is cmd" in said
    assert cmd_access.script_refusal("export.cmd", "@echo off\n", shell="cmd", shell_version="") == ""
    assert cmd_access.script_refusal("backup.sh", "#!/bin/bash\n", shell="bash", shell_version="4.2") == ""
    assert cmd_access.script_refusal("backup.sh", "#!/bin/bash\n", shell="sh", shell_version="") == ""


def _resolve(block):
    return cmd_access.resolve_cmd_access({"ip": "192.0.2.10", "cmd_access": block}, platform="windows", host="")


def test_the_stated_version_is_kept_and_a_version_that_is_not_one_is_a_config_error():
    block = {"method": "winrm", "shell": "powershell", "shell_version": "3.0"}
    assert _resolve(block)["shell_version"] == "3.0"
    with pytest.raises(errors.InvalidConfig, match="dotted numbers"):
        _resolve({**block, "shell_version": "PowerShell 3"})
    with pytest.raises(errors.InvalidConfig, match="cmd_access.shell"):
        _resolve({"method": "winrm", "shell_version": "3.0"})


def test_shell_version_is_a_declared_cmd_access_field():
    assert "shell_version" in cmd_access.CMD_ACCESS_FIELDS


def _job():
    return BackupJob(backup_id="LAB_FULL", job="full", db_type="sqlserver", server_id="LAB-WIN",
                     script="assets/backup/sqlserver/mssql_backup_database.ps1", backup_dir="D:\\backup",
                     cleanup_retention=0,
                     time_window=parse_time_window_config({"time_window": {"timeout": 3600}}, context="test").time_window,
                     scope=BackupScope(databases=(), all_databases=True))


def _target(shell_version):
    return SimpleNamespace(container_name="", host="192.0.2.10", port=5985, username="u", key_file=None,
                           password_ref="", platform="windows", access="winrm", ssl=False,
                           shell="powershell", shell_version=shell_version)


def test_the_backup_request_is_refused_for_a_host_below_the_script_s_minimum(monkeypatch, tmp_path):
    script = tmp_path / "mssql_backup_database.ps1"
    script.write_text(NEEDS_3, encoding="utf-8")
    monkeypatch.setattr(spec_builder, "_script_path", lambda *args, **kwargs: script)
    with pytest.raises(spec_builder.SpecBuildError, match="LAB_FULL|full"):
        spec_builder.backup_request_from_job(_job(), target=_target("2.0"), secrets={}, dry_run=True)
    request = spec_builder.backup_request_from_job(_job(), target=_target("3.0"), secrets={}, dry_run=True)
    assert request["script_path"] == str(script)
