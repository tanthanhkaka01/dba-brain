"""A Windows host with neither SSH nor WinRM is reached over WMI, and a run leaves nothing behind.

The Oracle 8i hosts run Windows Server 2003 (2026-12-07): no WinRM in the base install, no OpenSSH
server, no PowerShell. They answer DCOM on port 135, so ``cmd_access.method: "wmi"`` starts the
command with ``Win32_Process.Create`` and carries its script, output and exit code through a
registry key - SMB is not an option, because 2003 speaks only SMB1 and the master's Windows 11 has
that client switched off. These tests hold the shape of that round trip offline: what is written
on the host, what is read back, and that the key and the runner's files go on every path - a run
that ends, one that is cut at its deadline, and one whose runner dies without an answer.
"""

from __future__ import annotations

import re

import pytest

from dbabrain.common import host_ops, remote_exec
from dbabrain.common import wmi as wmi_session
from dbabrain.lib import cmd_access, wmi_run
from conftest import shipped_config


class FakeHost:
    """A host as WMI sees it: a registry, a process table, and a runner that answers after a while."""

    def __init__(self, *, rc: str | None = "0", stdout: str = "", polls_before_answer: int = 1,
                 runner_dies: bool = False) -> None:
        self.registry: dict[str, dict[str, str]] = {}
        self.created: list[str] = []
        self.alive: set[int] = set()
        self._rc, self._stdout = rc, stdout
        self._polls = polls_before_answer
        self._runner_dies = runner_dies
        self.closed = False

    name = "fake"

    def query(self, namespace: str, wql: str):
        if "Win32_OperatingSystem" in wql:
            return [{"WindowsDirectory": "C:\\WINDOWS"}]
        pid = int(re.search(r"ProcessId=(\d+)", wql).group(1))
        return [{"ProcessId": pid}] if pid in self.alive else []

    def reg_create_key(self, key):
        self.registry.setdefault(key, {})
        return 0

    def reg_set(self, key, name, value):
        self.registry[key][name] = value
        return 0

    def reg_get(self, key, name):
        values = self.registry.get(key, {})
        if name == "rc" and "rc" not in values and self.created and not self._runner_dies:
            self._polls -= 1
            if self._polls <= 0 and self._rc is not None:
                values["stdout"], values["rc"] = self._stdout, self._rc
                self.alive.clear()
        return values.get(name)

    def reg_delete_value(self, key, name):
        self.registry.get(key, {}).pop(name, None)

    def reg_delete_key(self, key):
        self.registry.pop(key, None)

    def create_process(self, command_line):
        self.created.append(command_line)
        pid = 4000 + len(self.created)
        if command_line.startswith("cmd.exe /Q /c echo") and not self._runner_dies:
            self.alive.add(pid)
        return 0, pid

    def close(self):
        self.closed = True


def _session(host: FakeHost) -> wmi_session.WmiSession:
    access = remote_exec.RemoteAccess.from_json(
        {"method": "wmi", "host": "192.0.2.35", "username": "ORACLE\\administrator", "password": "p"})
    return wmi_session.WmiSession(access, backend=host)


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    monkeypatch.setattr(wmi_session, "_POLL_FIRST_SECONDS", 0)
    monkeypatch.setattr(wmi_session, "_POLL_MAX_SECONDS", 0)
    monkeypatch.setattr(wmi_session, "_STOP_PAUSE_SECONDS", 0)


# --------------------------------------------------------------------------- #
# The access block
# --------------------------------------------------------------------------- #
def test_a_wmi_block_opens_a_wmi_session_on_port_135_running_cmd():
    session = remote_exec.open_session(
        {"method": "wmi", "host": "192.0.2.35", "username": "ORACLE\\administrator", "password": "p"})
    assert isinstance(session, wmi_session.WmiSession)
    assert (session.access.port, session.access.shell, session.access.auth_type) == (135, "cmd", "password")


def test_a_powershell_shell_is_refused_over_wmi_because_the_host_has_none():
    with pytest.raises(remote_exec.RemoteExecError, match="cmd.exe"):
        remote_exec.RemoteAccess.from_json(
            {"method": "wmi", "host": "192.0.2.35", "username": "u", "password": "p", "shell": "powershell"})


def test_a_configured_wmi_block_is_accepted_and_implies_its_port():
    resolved = cmd_access.resolve_cmd_access(
        {"cmd_access": {"method": "wmi", "credential_name": "x"}, "ip": "192.0.2.35"}, platform="windows",
        host="192.0.2.35")
    assert resolved["method"] == "wmi" and resolved["port"] == 135


def test_a_host_reached_over_wmi_is_taken_for_windows():
    target = host_ops.resolve_host({"access": {"method": "wmi", "host": "192.0.2.35",
                                               "username": "ORACLE\\administrator", "password": "p"}})
    assert target.platform == "windows"


def test_a_local_account_is_named_with_the_machine_in_front():
    login = wmi_run.split_login("ORACLE\\administrator")
    assert (login.domain, login.user, login.qualified) == ("ORACLE", "administrator", "ORACLE\\administrator")
    assert wmi_run.split_login("administrator@corp.example").domain == ""


# --------------------------------------------------------------------------- #
# What goes onto the host
# --------------------------------------------------------------------------- #
def test_an_environment_value_reaches_cmd_exactly_whatever_it_holds():
    text = wmi_run.cmd_script("set X", env={"X": "a&b<c>|d^e%f"}, cwd="C:\\WINDOWS\\Temp")
    assert text.splitlines() == ["@echo off", 'set "X=a&b<c>|d^e%%f"', 'cd /d "C:\\WINDOWS\\Temp"', "set X"]


def test_a_value_cmd_cannot_hold_is_refused_rather_than_cut():
    with pytest.raises(ValueError, match="double quote"):
        wmi_run.cmd_script("set X", env={"X": 'say "hi"'})


@pytest.mark.parametrize("name", ['X" & del C:\\x & set "Y', "A B", "1X", "", "X=1", "X\n"])
def test_a_variables_name_that_is_none_is_refused_as_every_other_shell_refuses_it(name):
    """R5-03: the name went into the script of cmd as it came; over SSH and WinRM it was held to a name's form."""
    with pytest.raises(ValueError, match="variable"):
        wmi_run.cmd_script("set X", env={name: "1"})


def test_the_runner_is_one_command_line_cmd_can_read_whole():
    base = wmi_run.runner_base("C:\\WINDOWS\\", "abc")
    line = wmi_run.runner_command_line(key=wmi_run.run_key("abc"), base=base)
    assert base == "C:\\WINDOWS\\Temp\\dbabrain_abc"
    assert line.startswith("cmd.exe /Q /c echo On Error Resume Next>" + base + ".vbs")
    assert line.endswith("cscript.exe //nologo //E:vbscript " + base + ".vbs")
    assert "%" not in line and len(line) < wmi_run.MAX_COMMAND_LINE
    # The one comparison in the runner is echoed, not taken for a redirection.
    assert "If Len(o) ^> " in line


def test_the_runner_deletes_its_own_three_files():
    lines = wmi_run.runner_vbscript(key="K", base="B")
    assert {'fs.DeleteFile d + ".cmd"', 'fs.DeleteFile d + ".out"', "fs.DeleteFile WScript.ScriptFullName"} <= set(lines)


# --------------------------------------------------------------------------- #
# A run, end to end
# --------------------------------------------------------------------------- #
def test_a_run_answers_the_hosts_exit_code_and_output_and_forgets_its_key():
    host = FakeHost(rc="7", stdout="Microsoft Windows [Version 5.2.3790]\r\n", polls_before_answer=3)
    result = _session(host).run("ver & exit /b 7")
    assert (result.exit_code, result.stdout, result.stderr) == (7, "Microsoft Windows [Version 5.2.3790]\r\n", "")
    assert result.method == "wmi" and result.backend == "fake"
    assert host.registry == {}, "the run's registry key outlived it"
    assert len(host.created) == 1 and host.created[0].startswith("cmd.exe /Q /c echo")


def test_the_script_written_to_the_registry_is_the_command_under_echo_off():
    host = FakeHost()
    seen = {}
    original = host.reg_set

    def capture(key, name, value):
        seen[name] = value
        return original(key, name, value)

    host.reg_set = capture
    _session(host).run("dir D:\\", env={"ORACLE_SID": "LBR"})
    assert seen["script"] == '@echo off\r\nset "ORACLE_SID=LBR"\r\ndir D:\\\r\n'


def test_a_runner_that_dies_without_an_exit_code_is_an_error_not_a_success():
    host = FakeHost(runner_dies=True)
    with pytest.raises(remote_exec.RemoteExecError, match="ended without an exit code"):
        _session(host).run("exp parfile=x")
    assert host.registry == {}


def test_a_run_past_its_deadline_kills_the_tree_and_removes_the_files(monkeypatch):
    host = FakeHost(rc=None, polls_before_answer=10**6)
    clock = iter(range(0, 10**6, 10))
    monkeypatch.setattr(wmi_session.time, "monotonic", lambda: next(clock))
    with pytest.raises(remote_exec.RemoteCommandTimeoutError):
        _session(host).run("ping -n 999 127.0.0.1", timeout_seconds=5)
    assert host.created[1].startswith("taskkill.exe /F /T /PID ")
    assert host.created[2].startswith("cmd.exe /Q /c del /f /q C:\\WINDOWS\\Temp\\dbabrain_")
    assert host.registry == {}


def test_stdin_is_refused_over_wmi_rather_than_dropped():
    with pytest.raises(remote_exec.RemoteExecError, match="not over WMI"):
        _session(FakeHost()).run("type con", stdin="secret")


def test_a_powershell_script_is_refused_over_wmi():
    with pytest.raises(remote_exec.RemoteExecError, match="cmd.exe"):
        _session(FakeHost()).run_script("Get-Date", shell="powershell")


def test_a_query_starts_nothing_on_the_host():
    host = FakeHost()
    rows = _session(host).query("SELECT WindowsDirectory FROM Win32_OperatingSystem")
    assert rows == [{"WindowsDirectory": "C:\\WINDOWS"}] and host.created == []


def test_the_wmi_extra_is_never_installed_on_windows():
    import tomllib
    from pathlib import Path

    extras = tomllib.loads(Path(__file__).resolve().parents[2].joinpath("pyproject.toml").read_text(
        encoding="utf-8"))["project"]["optional-dependencies"]
    assert extras["wmi"] == ["impacket>=0.12; sys_platform != 'win32'"]


# --------------------------------------------------------------------------- #
# A host's facts and its services, over WMI
# --------------------------------------------------------------------------- #
class FactsSession:
    """A WMI session as host_ops sees it: WQL rows, and one cmd script answered with reg.exe's text."""

    def __init__(self, cmd_stdout: str) -> None:
        from types import SimpleNamespace

        self.access = SimpleNamespace(method="wmi", username="ORACLE\\administrator", platform="windows",
                                      shell="cmd")
        self.scripts: list[tuple[str, str]] = []
        self._cmd_stdout = cmd_stdout

    def query(self, wql, *, namespace="root\\cimv2"):
        if "Win32_OperatingSystem" in wql:
            return [{"Caption": "Microsoft(R) Windows(R) Server 2003, Enterprise Edition", "Version": "5.2.3790",
                     "CSName": "ORACLE", "LastBootUpTime": "20261119095845.375000+420",
                     "LocalDateTime": "20261207163020.000000+420"}]
        if "Win32_LogicalDisk" in wql:
            return [{"DeviceID": "C:", "FreeSpace": str(100 * 1024 ** 3), "Size": str(200 * 1024 ** 3)}]
        if "Win32_Service" in wql:
            return [{"Name": "OracleServiceLBR", "State": "Running", "StartMode": "Auto"},
                    {"Name": "Spooler", "State": "Stopped", "StartMode": "Manual"}]
        raise AssertionError(wql)

    def run_script(self, script, *, shell, timeout_seconds=None):
        self.scripts.append((shell, script))
        return remote_exec.RemoteResult(command=script, exit_code=0, stdout=self._cmd_stdout, stderr="",
                                        duration_seconds=0.01, method="wmi", host="192.0.2.35")


_REG_QUIET = """admin=0\r
cbs=1\r
wu=1\r
uev=1\r
==active\r
\r
! REG.EXE VERSION 3.0\r
\r
HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Control\\ComputerName\\ActiveComputerName\r
    ComputerName\tREG_SZ\tORACLE\r
==configured\r
\r
HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Control\\ComputerName\\ComputerName\r
    ComputerName\tREG_SZ\tORACLE\r
==pfro\r
"""


def test_the_facts_of_a_2003_host_are_read_with_wql_and_one_cmd_script():
    session = FactsSession(_REG_QUIET)
    facts = host_ops.read_facts(session, platform="windows", services=["oracleservicelbr"])
    assert (facts["hostname"], facts["os"]) == ("ORACLE", "Microsoft(R) Windows(R) Server 2003, Enterprise Edition 5.2.3790")
    assert (facts["last_boot"], facts["remote_time"]) == ("2026-11-19T09:58:45", "2026-12-07T16:30:20")
    assert facts["uptime_days"] == 18.27
    assert facts["disks"] == [{"mount": "C:", "free_gb": 100.0, "total_gb": 200.0}]
    # Named without case, as PowerShell's -contains matches them on the other Windows scripts.
    assert facts["services"] == [{"name": "OracleServiceLBR", "status": "Running", "start_type": "Auto"}]
    assert facts["is_admin"] is True and facts["whoami"] == "ORACLE\\administrator"
    assert facts["reboot_pending"] == {"required": False, "reasons": [], "pending_file_rename_count": 0}
    # Nothing in PowerShell reaches a host that has none.
    assert [shell for shell, _ in session.scripts] == ["cmd"]


def test_a_pending_reboot_is_read_from_the_registry_the_way_the_powershell_scripts_read_it():
    stdout = _REG_QUIET.replace("admin=0", "admin=2").replace("wu=1", "wu=0").replace(
        "\tREG_SZ\tORACLE\r\n==pfro", "\tREG_SZ\tORACLE2\r\n==pfro") + (
        "    PendingFileRenameOperations\tREG_MULTI_SZ\t\\??\\C:\\a.tmp\\0\\0\\??\\C:\\b.dll\\0!\\??\\C:\\c.dll\\0\\0\r\n")
    facts = host_ops.read_facts(FactsSession(stdout), platform="windows")
    assert facts["is_admin"] is False
    assert facts["reboot_pending"]["required"] is True
    assert facts["reboot_pending"]["pending_file_rename_count"] == 3
    assert facts["reboot_pending"]["reasons"] == [
        "Windows Update", "computer rename", "PendingFileRenameOperations (3 entries)"]


def test_a_service_on_a_host_without_powershell_is_driven_with_net():
    assert host_ops._service_command("stop", "OracleServiceLBR", platform="windows", cmd=True) == \
        'net stop "OracleServiceLBR" /y'
    assert host_ops._service_command("restart", "W32Time", platform="windows", cmd=True) == \
        'net stop "W32Time" /y && net start "W32Time"'
    assert host_ops._service_command("start", "W32Time", platform="windows").startswith("Start-Service")


def test_a_privileged_command_over_wmi_runs_under_cmd_and_never_through_sudo():
    session = FactsSession("")
    host_ops.run_privileged(session, "shutdown.exe /a")
    assert session.scripts == [("cmd", "shutdown.exe /a")]


# --------------------------------------------------------------------------- #
# OS metrics on a host without PowerShell: VBScript, chosen by the way in
# --------------------------------------------------------------------------- #
def _metric_target(method: str):
    from dbabrain.metrics.models import MetricTarget

    return MetricTarget(
        target_id="ACME-192-0-2-36/oracle/LBR", server_id="ACME-192-0-2-36", ip="192.0.2.36",
        db_type="oracle", db_name="LBR", credential_name="c", platform="windows",
        cmd_access={"enabled": True, "method": method, "host": "192.0.2.36",
                    "shell": "cmd" if method == "wmi" else "powershell"},
        cmd_credential={"credential_name": "r", "username": "SERVER-OLD\\administrator", "password_ref": "P"},
    )


def _shipped_metrics():
    from dbabrain.metrics.definitions import load_metric_definitions

    return {metric.metric_code: metric for metric in load_metric_definitions(shipped_config("metric_definitions.json"))}


def test_a_host_reached_over_wmi_runs_the_vbscript_and_every_other_windows_host_the_powershell():
    from dbabrain.metrics.collector import _resolve_metric_file_path

    cpu = _shipped_metrics()["OS_CPU_USAGE"]
    assert _resolve_metric_file_path(cpu, _metric_target("wmi")).name == "001_os_cpu_usage.vbs"
    assert _resolve_metric_file_path(cpu, _metric_target("winrm")).name == "001_os_cpu_usage.ps1"


def test_a_metric_with_no_vbscript_is_not_applicable_over_wmi_rather_than_failing_every_cycle():
    from dbabrain.metrics.collector import _metric_unsupported_reason

    metrics = _shipped_metrics()
    # The certificate store is read through PowerShell's Cert: drive, which a 2003 host does not have.
    assert "no WMI variant" in _metric_unsupported_reason(metrics["OS_CERTIFICATE_EXPIRY"], _metric_target("wmi"))
    assert _metric_unsupported_reason(metrics["OS_CERTIFICATE_EXPIRY"], _metric_target("winrm")) == ""
    assert _metric_unsupported_reason(metrics["OS_DISK_USAGE"], _metric_target("wmi")) == ""


def test_every_wmi_variant_is_a_windows_vbscript_that_ships():
    # The host's own metrics; an engine's file read over WMI is its engine's (ORACLE_ALERT_LOG_FILE, 2.1.0:
    # oracle/legacy_8i/123_oracle_alert_log_file.vbs, held by test_the_8i_alert_log_is_read_from_its_file_over_wmi).
    variants = [variant for metric in _shipped_metrics().values() for variant in metric.variants
                if variant.method and not variant.file.startswith("oracle/")]
    # 2026-12-09: OS_CLOCK reads a 2003 host's clock over WMI too; 2.1.0 (audit 20261211 Windows gap 5):
    # time sync, network, event signals, memory pressure, disk latency, filesystem health, restarts. 2.9: the open ports, the shares.
    assert len(variants) == 17
    for variant in variants:
        assert (variant.method, variant.platform) == ("wmi", "windows")
        assert variant.file.startswith("os/windows_wmi/") and variant.file.endswith(".vbs")
        assert variant.path is not None and variant.path.is_file()


def test_a_vbscript_without_method_wmi_is_refused_by_the_catalog(tmp_path):
    from dbabrain.metrics.definitions import _parse_variants

    (tmp_path / "x.vbs").write_text("WScript.Echo \"[]\"", encoding="utf-8")
    errors: list[str] = []
    _parse_variants([{"name": "v", "platform": "windows", "file": "x.vbs"}], "OS_X", "multi", "cmd", tmp_path, errors)
    assert any("only a method wmi variant runs" in error for error in errors)


def test_the_metric_item_for_a_wmi_host_asks_for_vbscript():
    from dbabrain.metrics.collector import _prepare_command_file

    prepared = _prepare_command_file(metric=_shipped_metrics()["OS_UPTIME"], target=_metric_target("wmi"), secrets={})
    assert prepared.item["shell"] == "vbscript"
    assert prepared.item["script"].lstrip().startswith("' OS_UPTIME")


def test_a_vbscript_travels_in_its_own_registry_value_and_cmd_starts_it_with_cscript():
    host = FakeHost()
    seen = {}
    original = host.reg_set

    def capture(key, name, value):
        seen[name] = value
        return original(key, name, value)

    host.reg_set = capture
    _session(host).run_script('WScript.Echo "[]"', shell="vbscript", env={"OS_SERVICE_NAMES": "W32Time"})
    assert seen["vbs"] == 'WScript.Echo "[]"'
    assert seen["script"] == ('@echo off\r\nset "OS_SERVICE_NAMES=W32Time"\r\n'
                              'cscript.exe //nologo //E:vbscript "%~dpn0.m.vbs"\r\n')
    assert host.registry == {}


def test_the_runner_writes_and_removes_the_vbscript_beside_the_cmd():
    lines = wmi_run.runner_vbscript(key="K", base="B")
    assert 'Set f = fs.CreateTextFile(d + ".m.vbs", True, False)' in lines
    assert 'If fs.FileExists(d + ".m.vbs") Then fs.DeleteFile d + ".m.vbs"' in lines
    assert wmi_run.cleanup_command_line("B").endswith("B.m.vbs")
