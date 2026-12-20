"""An Oracle 8i export on Windows Server 2003 is taken over WMI and hashed and copied over SMB1.

The 8i hosts (2026-12-07) are NOARCHIVELOG, so RMAN could only back them up closed: they are
backed up with ``exp full=y consistent=y`` while open. Their Windows has no PowerShell, no SHA-256
a script can call, and speaks SMB1 only - so the script runs over WMI under cmd.exe, leaves the
FILE line's sha256 empty, and the node hashes the dump over the drive's administrative share with
``smbclient`` held to the dialect the host's block states (``smb_min_protocol``, NT1 there). These
tests hold each of those seams: a backup whose dump cannot be read back at the size the script stated
is an error, never a catalog row nobody verified; the password the script carries is out of the
registry before the export starts; and what exp and imp are told comes from the job, not the script.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dbabrain.backup_restore import backup as backup_app
from dbabrain.common import backup as common_backup
from dbabrain.common import filechecksum, hostcmd, smb
from dbabrain.lib import wmi_run

SCRIPT = Path(common_backup.__file__).resolve().parents[1] / "backup_scripts" / "oracle" / "oracle_exp_windows.cmd"


def _wmi_host(**extra) -> hostcmd.Host:
    return hostcmd.parse_host({"runtime": "windows", "access": "wmi", "host": "192.0.2.36",
                               "username": "SERVER-OLD\\administrator", "password": "p",
                               "smb_min_protocol": "nt1", **extra})


# --------------------------------------------------------------------------- #
# The transport
# --------------------------------------------------------------------------- #
def test_a_host_reached_over_wmi_is_on_port_135_and_runs_cmd_with_a_password():
    host = _wmi_host()
    assert host.is_wmi and host.port == 135
    access = hostcmd.access_for(host)
    assert access["method"] == "wmi" and access["shell"] == "cmd" and access["auth_type"] == "password"


def test_a_backup_may_reach_its_host_over_wmi():
    assert "wmi" in backup_app.SUPPORTED_BACKUP_ACCESS


def test_the_script_and_its_password_leave_the_registry_before_the_command_runs():
    lines = wmi_run.runner_vbscript(key="K", base="B")
    run_at = next(i for i, line in enumerate(lines) if line.startswith("rc = sh.Run("))
    assert lines.index('sh.RegDelete k + "script"') < run_at
    assert lines.index('sh.RegDelete k + "vbs"') < run_at


# --------------------------------------------------------------------------- #
# SMB1
# --------------------------------------------------------------------------- #
def test_a_share_stated_at_nt1_is_read_by_smbclient_at_nt1():
    assert smb.smbclient_options({"min_protocol": "nt1"}) == ["--option=client min protocol=NT1"]
    assert smb.smbclient_options({}) == []


def test_a_dialect_smbclient_does_not_know_is_refused_by_name():
    with pytest.raises(smb.SmbError, match="min_protocol"):
        smb.smbclient_options({"min_protocol": "LANMAN1"})


def test_a_local_path_is_read_through_its_drives_administrative_share():
    assert wmi_run.admin_share("D:\\dbabrain_backup\\LBR\\LBR_FULL.dmp") == ("D$", "dbabrain_backup\\LBR\\LBR_FULL.dmp")
    with pytest.raises(ValueError):
        wmi_run.admin_share("\\\\host\\share\\x.dmp")
    with pytest.raises(ValueError):
        wmi_run.admin_share("D:\\")


def test_the_dump_is_hashed_over_the_share_at_the_size_it_was_listed(monkeypatch):
    seen = {}

    def listing(request):
        seen["listing"] = request
        return {"files": [{"name": "LBR_FULL_1Z.dmp", "size_bytes": 3, "modified_epoch": 0}]}

    monkeypatch.setattr(smb, "listing", listing)
    monkeypatch.setattr(filechecksum, "_read_share_file", lambda request, subpath: ("ab" * 32, 3))
    found, unreadable = filechecksum._hash_on(_wmi_host(), ["D:\\bk\\LBR_FULL_1Z.dmp"], timeout=60)
    assert unreadable == {}  # read over the share: a failed read is never called damage
    assert found["D:\\bk\\LBR_FULL_1Z.dmp"]["sha256"] == "ab" * 32
    assert seen["listing"]["share"] == "D$" and seen["listing"]["path"] == "bk"
    assert seen["listing"]["min_protocol"] == "NT1"


def test_a_host_whose_block_states_no_dialect_is_refused_by_name_never_assumed_from_wmi(monkeypatch):
    monkeypatch.setattr(smb, "listing", lambda request: pytest.fail("listed without a dialect"))
    with pytest.raises(filechecksum.FileChecksumError, match="smb_min_protocol"):
        filechecksum._hash_on(_wmi_host(smb_min_protocol=""), ["D:\\bk\\a.dmp"], timeout=60)


def test_a_dump_that_changes_while_it_is_hashed_is_an_error(monkeypatch):
    monkeypatch.setattr(smb, "listing", lambda request: {"files": [{"name": "a.dmp", "size_bytes": 3}]})
    monkeypatch.setattr(filechecksum, "_read_share_file", lambda request, subpath: ("ab" * 32, 4))
    with pytest.raises(filechecksum.FileChecksumError, match="changed while it was hashed"):
        filechecksum._hash_on(_wmi_host(), ["D:\\bk\\a.dmp"], timeout=60)


# --------------------------------------------------------------------------- #
# The run fills the hash the script could not take
# --------------------------------------------------------------------------- #
class _Spec:
    host = _wmi_host()
    hash_timeout = 600


def _files(size: int | None) -> list[dict]:
    return [{"host_path": "D:\\bk\\a.dmp", "sha256": None, "size_bytes": size}]


def _share(monkeypatch, *, size: int | None, read: int = 10):
    """The drive's share as smbclient answers it: ``size`` None - the dump is not there. Only smbclient is stood in
    for; the hashing itself runs, so its answer keeps the shape the backup reads (2.5.0.4)."""
    monkeypatch.setattr(smb, "listing", lambda request: {
        "files": [] if size is None else [{"name": "a.dmp", "size_bytes": size, "modified_epoch": 0}]})
    monkeypatch.setattr(filechecksum, "_read_share_file", lambda request, subpath: ("cd" * 32, read))


def test_a_backup_over_wmi_takes_its_hash_from_the_share(monkeypatch):
    """2026-12-18, six runs of two 8i hosts: ``_hash_on`` had come to answer two things and the backup read them as
    one - every export ran to its end and was lost to "'tuple' object has no attribute 'get'"."""
    _share(monkeypatch, size=10)
    files, error = common_backup._hash_over_share(_Spec(), _files(10))
    assert error == "" and files[0]["sha256"] == "cd" * 32


def test_a_dump_read_at_another_size_than_the_script_stated_stays_unhashed_and_fails_the_run(monkeypatch):
    _share(monkeypatch, size=9, read=9)
    files, error = common_backup._hash_over_share(_Spec(), _files(10))
    assert files[0]["sha256"] is None and "stated 10 bytes" in error


def test_a_dump_the_share_does_not_show_fails_the_run(monkeypatch):
    _share(monkeypatch, size=None)
    files, error = common_backup._hash_over_share(_Spec(), _files(10))
    assert files[0]["sha256"] is None and "not found on the share" in error


def test_a_dump_opened_and_not_readable_fails_the_run_with_the_hosts_words(monkeypatch):
    monkeypatch.setattr(filechecksum, "_hash_on", lambda host, paths, timeout: (
        {}, {"D:\\bk\\a.dmp": {"path": "D:\\bk\\a.dmp", "sha256": None, "reason": "Input/output error"}}))
    files, error = common_backup._hash_over_share(_Spec(), _files(10))
    assert files[0]["sha256"] is None and error.endswith("a.dmp: could not be read: Input/output error")


# --------------------------------------------------------------------------- #
# The script
# --------------------------------------------------------------------------- #
def _script() -> str:
    return SCRIPT.read_text(encoding="ascii")


def test_the_script_is_plain_cmd_with_windows_line_ends():
    raw = SCRIPT.read_bytes()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
    commands = [line.lower() for line in _script().splitlines() if not line.lstrip().lower().startswith("rem")]
    # NT 5 has no PowerShell, and wmic answers in UTF-16, which garbles the whole run's output.
    assert not any("powershell" in line or "wmic" in line for line in commands)


def test_the_script_judges_the_export_by_its_log_never_by_its_exit_code():
    text = _script()
    assert 'findstr /c:"Export terminated successfully without warnings"' in text
    assert "errorlevel" not in text.lower()


def test_exp_and_imp_never_wait_for_an_answer_nobody_can_give():
    for line in _script().splitlines():
        if "\\bin\\exp.exe" in line or "\\bin\\imp.exe" in line:
            if line.lstrip().startswith("rem") or "not exist" in line:
                continue
            assert "<nul" in line, line


def test_the_password_goes_through_a_parameter_file_that_is_deleted_on_every_way_out():
    text = _script()
    assert "EXP_PASSWORD" not in "".join(line for line in text.splitlines()
                                         if "exp.exe" in line or "imp.exe" in line)
    assert text.count('del /f /q "%PARFILE%"') >= 3  # after exp, after imp, and in :fail


def test_the_file_line_leaves_the_hash_to_the_node_and_names_the_dump_twice():
    # Its {"backup_file": ...} JSON line is built by the script's JScript helper (2.2, 1.620).
    line = next(line for line in _script().splitlines() if "if(a(0)=='file')" in line)
    # The dump is an export, not a FULL: its type is its own (the operator, 2026-12-07).
    assert "kv('sha256',jt(''))" in line and "kv('type',jt('EXP_DUMP'))" in line
    assert "kv('host_path',jt(env('DUMP')))" in line and line.rstrip().endswith("kv('path',jt(env('DUMP')))]))}")
    assert 'cscript.exe //nologo //E:jscript "%HELPER%" file' in _script()


def test_every_setting_the_script_reads_is_required_by_name():
    text = _script()
    for name in ("ORACLE_BACKUP_METHOD", "BACKUP_DIR", "ORACLE_HOME", "ORACLE_SID", "NLS_LANG", "EXP_PARAMS",
                 "EXP_SQLNET_AUTHENTICATION_SERVICES", "EXP_USER", "EXP_PASSWORD", "EXP_CONNECT_AS", "EXP_VERIFY",
                 "RETENTION_DAYS"):
        assert name in text.split("do (")[0], name


def test_the_script_runs_only_for_an_entry_whose_method_is_exp():
    assert 'if /i not "%ORACLE_BACKUP_METHOD%"=="exp" (' in _script()


def _commands(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().lower().startswith("rem"))


def test_what_exp_and_imp_are_told_comes_from_the_job_never_from_the_script():
    text = _script()
    # The parameter file is built from the named variables; no exp or imp option is written in the script.
    assert '"%PARFILE%" EXP_PARAMS "file=%DUMP%"' in text and '"%PARFILE%" IMP_VERIFY_PARAMS "file=%DUMP%"' in text
    built = [line for line in _commands(text).splitlines() if '"%HELPER%" parfile' in line]
    assert len(built) == 2
    for option in ("full=", "consistent=", "compress=", "statistics=", "buffer=", "show="):
        assert not any(option in line for line in built), option
    # What the script sets itself may not be overridden from the job.
    assert 'findstr /i "userid= file= log= parfile="' in text


def test_the_sqlnet_override_is_the_jobs_and_the_hosts_own_file_is_never_touched():
    text = _script()
    assert "SQLNET.AUTHENTICATION_SERVICES = %EXP_SQLNET_AUTHENTICATION_SERVICES%" in text
    assert 'if /i "%EXP_SQLNET_AUTHENTICATION_SERVICES%"=="host" goto :sqlnet_set' in text
    assert "(NONE)" not in _commands(text)


def test_the_sys_caveat_is_said_only_where_the_job_asked_for_a_consistent_export():
    line = next(line for line in _script().splitlines() if "consistent=y is not honoured" in line)
    assert line.startswith("if defined AS_SYS if defined ASKED_CONSISTENT ")


def test_the_script_says_what_server_level_state_its_dump_holds():
    # In its result's instance_metadata since 2.2, 1.620 (an INSTANCE_METADATA= line before).
    text = _script()
    line = next(line for line in text.splitlines() if line.startswith('set "INSTANCE_METADATA='))
    assert "no controlfile" in line
    assert "kv('instance_metadata',jt(env('INSTANCE_METADATA')))" in text
    assert text.index(line) < text.index('cscript.exe //nologo //E:jscript "%HELPER%" ok')
