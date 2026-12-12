"""``cmd_access.method: "wmi"`` - reaching a Windows host through WMI alone (DCOM, port 135).

For a host that answers neither SSH nor WinRM: Windows Server 2003 has no WinRM in its base install,
no OpenSSH server and no PowerShell, and the Oracle 8i hosts still run it (2026-12-07). What runs
there and how its output comes back is :mod:`dbabrain.lib.wmi_run`; this module carries it.

**Two backends, one per kind of node** (the operator, 2026-12-07: "Windows uses PowerShell, Ubuntu
uses impacket"):

* **Windows** - one local ``powershell`` per session, driving ``Get-WmiObject`` / ``Invoke-WmiMethod``
  and kept open for the whole session, so a poll is one request on a pipe rather than one process.
  Nothing is installed: the master is a company PC, and its Defender quarantined impacket the
  moment it was installed there (2026-12-07 15:50).
* **Linux** - ``impacket``'s DCOM/WMI client, the ``wmi`` extra. Linux has no WMI of its own.

A WMI session also answers :meth:`WmiSession.query` - a WQL ``SELECT`` - which is how a host's CPU,
memory, disks, services and event log are read without running anything on it.

The output of a run is cmd's stdout and stderr together, as the runner redirects both into one
file; ``stderr`` of the result is always empty.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Sequence

from dbabrain.common.remote_exec import (
    RemoteAccess,
    RemoteAuthError,
    RemoteCommandTimeoutError,
    RemoteConnectError,
    RemoteExecError,
    RemoteResult,
    RemoteSession,
)
from dbabrain.lib import wmi_run
from dbabrain.lib.powershell import encode_powershell_command
from dbabrain.lib.shell import POWERSHELL_NOT_FOUND_HINT, SHELL_CMD, powershell_executable

__all__ = ["WMI_BACKEND_IMPACKET", "WMI_BACKEND_POWERSHELL", "WmiSession"]

WMI_BACKEND_POWERSHELL = "powershell"
WMI_BACKEND_IMPACKET = "impacket"

#: How long one WMI request may take before the session is given up - a query, a registry read, a
#: process start. Not how long a command may run: that is the caller's ``timeout_seconds``.
REQUEST_TIMEOUT_FLOOR_SECONDS = 60

#: Polling a run: quick at first (most commands end in a second or two), then every 5 s for a long one.
_POLL_FIRST_SECONDS = 0.5
_POLL_MAX_SECONDS = 5.0
#: Between killing a run's process tree and removing its files: a file still open is not deleted.
_STOP_PAUSE_SECONDS = 1.0

#: What Windows says when the login is refused - over DCOM as over WinRM.
_AUTH_MARKERS = ("access is denied", "0x80070005", "rpc_s_access_denied", "logon failure",
                 "status_logon_failure", "0x8009030e")


def _classify(exc: BaseException, access: RemoteAccess, what: str) -> RemoteExecError:
    text = str(exc)
    cls = RemoteAuthError if any(m in text.lower() for m in _AUTH_MARKERS) else RemoteConnectError
    return cls(f"WMI {what} failed on {access.host} as {access.username or '<no user>'}: {text}",
               method=access.method, host=access.host)


# --------------------------------------------------------------------------- #
# Backend: a local PowerShell (Windows node)
# --------------------------------------------------------------------------- #
#: The PowerShell side of :class:`_PowershellBackend`: one request per line on stdin, one answer per
#: line on stdout, both base64 of UTF-8 JSON - so no console codepage can bend a script's text. The
#: password arrives in the environment and is cleared from it at once.
#:
#: One connection per namespace for the whole session, never a cmdlet per request: Get-WmiObject and
#: Invoke-WmiMethod with -ComputerName open a new DCOM connection each call, and 192.0.2.31 takes
#: 8.5 s to accept one - a metric run (registry, process, polls) took 31 s there (2026-12-07).
_POWERSHELL_SERVER = r"""
$ErrorActionPreference = 'Stop'
$h = $env:DBABRAIN_WMI_HOST
$opt = New-Object System.Management.ConnectionOptions
$opt.Username = $env:DBABRAIN_WMI_USER
$opt.SecurePassword = ConvertTo-SecureString $env:DBABRAIN_WMI_PASSWORD -AsPlainText -Force
$opt.Impersonation = [System.Management.ImpersonationLevel]::Impersonate
$env:DBABRAIN_WMI_PASSWORD = $null
$HKLM = [uint32]2147483650
$script:scopes = @{}
function Get-Scope($ns) {
  if (-not $script:scopes.ContainsKey($ns)) {
    $s = New-Object System.Management.ManagementScope(('\\' + $h + '\' + $ns), $opt)
    $s.Connect()
    $script:scopes[$ns] = $s
  }
  $script:scopes[$ns]
}
function Get-Class($ns, $name) {
  New-Object System.Management.ManagementClass((Get-Scope $ns), (New-Object System.Management.ManagementPath($name)), $null)
}
$script:reg = $null
function Get-Reg {
  if (-not $script:reg) { $script:reg = Get-Class 'root\default' 'StdRegProv' }
  $script:reg
}
$script:proc = $null
function ConvertTo-Rows($objs) {
  foreach ($o in @($objs)) {
    if ($o -eq $null) { continue }
    $row = [ordered]@{}
    foreach ($p in $o.Properties) {
      $v = $p.Value
      if ($v -is [array]) { $v = @($v | ForEach-Object { "$_" }) }
      elseif ($v -ne $null -and -not ($v -is [string] -or $v -is [bool] -or $v.GetType().IsPrimitive)) { $v = "$v" }
      $row[$p.Name] = $v
    }
    $row
  }
}
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($line -eq $null) { break }
  $resp = @{ ok = $true }
  try {
    $q = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($line)) | ConvertFrom-Json
    switch ($q.op) {
      'query' {
        $searcher = New-Object System.Management.ManagementObjectSearcher((Get-Scope $q.namespace), (New-Object System.Management.ObjectQuery($q.wql)))
        $resp.value = @(ConvertTo-Rows @($searcher.Get()))
      }
      'reg_create_key' { $resp.value = [int](Get-Reg).CreateKey($HKLM, $q.key).ReturnValue }
      'reg_set' { $resp.value = [int](Get-Reg).SetStringValue($HKLM, $q.key, $q.name, $q.value).ReturnValue }
      'reg_get' { $x = (Get-Reg).GetStringValue($HKLM, $q.key, $q.name); $resp.rv = [int]$x.ReturnValue; $resp.value = $x.sValue }
      'reg_delete_value' { $resp.value = [int](Get-Reg).DeleteValue($HKLM, $q.key, $q.name).ReturnValue }
      'reg_delete_key' { $resp.value = [int](Get-Reg).DeleteKey($HKLM, $q.key).ReturnValue }
      'create' {
        if (-not $script:proc) { $script:proc = Get-Class 'root\cimv2' 'Win32_Process' }
        $in = $script:proc.GetMethodParameters('Create')
        $in['CommandLine'] = $q.command_line
        $in['CurrentDirectory'] = 'C:\'
        $p = $script:proc.InvokeMethod('Create', $in, $null)
        $resp.value = @{ rv = [int]$p['ReturnValue']; pid = [int]$p['ProcessId'] }
      }
      default { throw ('unknown request ' + $q.op) }
    }
  } catch { $resp = @{ ok = $false; error = $_.Exception.Message } }
  $json = $resp | ConvertTo-Json -Compress -Depth 8
  [Console]::Out.WriteLine([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json)))
  [Console]::Out.Flush()
}
"""


class _PowershellBackend:
    name = WMI_BACKEND_POWERSHELL

    def __init__(self, access: RemoteAccess, *, request_timeout: float) -> None:
        self._access = access
        self._timeout = request_timeout
        env = os.environ.copy()
        env["DBABRAIN_WMI_HOST"] = access.host
        env["DBABRAIN_WMI_USER"] = wmi_run.split_login(access.username).qualified
        env["DBABRAIN_WMI_PASSWORD"] = access.password
        try:
            self._proc = subprocess.Popen(
                [powershell_executable(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-EncodedCommand", encode_powershell_command(_POWERSHELL_SERVER)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="ascii", errors="replace", env=env,
            )
        except FileNotFoundError as exc:
            raise RemoteExecError(f"WMI from a Windows node needs a local PowerShell. {POWERSHELL_NOT_FOUND_HINT}",
                                  method=access.method, host=access.host) from exc
        self._answers: queue.Queue[str | None] = queue.Queue()
        self._stderr: list[str] = []
        threading.Thread(target=self._pump, args=(self._proc.stdout, self._answers), daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()

    @staticmethod
    def _pump(stream, answers: "queue.Queue[str | None]") -> None:
        for line in stream:
            answers.put(line.strip())
        answers.put(None)

    def _drain(self) -> None:
        for line in self._proc.stderr:
            self._stderr.append(line)

    def _call(self, op: str, **fields: Any) -> Any:
        request = base64.b64encode(json.dumps({"op": op, **fields}).encode("utf-8")).decode("ascii")
        try:
            self._proc.stdin.write(request + "\n")
            self._proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise RemoteConnectError(f"the local PowerShell driving WMI to {self._access.host} has ended: "
                                     f"{''.join(self._stderr)[-500:] or exc}",
                                     method=self._access.method, host=self._access.host) from exc
        try:
            line = self._answers.get(timeout=self._timeout)
        except queue.Empty:
            self.close()
            raise RemoteConnectError(f"WMI request '{op}' to {self._access.host} gave no answer in {self._timeout:.0f} s",
                                     method=self._access.method, host=self._access.host) from None
        if line is None:
            raise RemoteConnectError(f"the local PowerShell driving WMI to {self._access.host} has ended: "
                                     f"{''.join(self._stderr)[-500:]}", method=self._access.method, host=self._access.host)
        answer = json.loads(base64.b64decode(line).decode("utf-8"))
        if not answer.get("ok"):
            raise _classify(RuntimeError(answer.get("error") or "no reason given"), self._access, op)
        return answer

    def query(self, namespace: str, wql: str) -> list[dict[str, Any]]:
        value = self._call("query", namespace=namespace, wql=wql).get("value")
        if value is None:
            return []
        return [dict(row) for row in (value if isinstance(value, list) else [value])]

    def reg_create_key(self, key: str) -> int:
        return int(self._call("reg_create_key", key=key)["value"])

    def reg_set(self, key: str, name: str, value: str) -> int:
        return int(self._call("reg_set", key=key, name=name, value=value)["value"])

    def reg_get(self, key: str, name: str) -> str | None:
        answer = self._call("reg_get", key=key, name=name)
        return answer.get("value") if int(answer.get("rv") or 0) == 0 else None

    def reg_delete_value(self, key: str, name: str) -> None:
        self._call("reg_delete_value", key=key, name=name)

    def reg_delete_key(self, key: str) -> None:
        self._call("reg_delete_key", key=key)

    def create_process(self, command_line: str) -> tuple[int, int]:
        value = self._call("create", command_line=command_line)["value"]
        return int(value["rv"]), int(value["pid"])

    def close(self) -> None:
        proc = getattr(self, "_proc", None)
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.stdin.close()
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001 - closing; nothing left to report to.
            proc.kill()


# --------------------------------------------------------------------------- #
# Backend: impacket (Linux node)
# --------------------------------------------------------------------------- #
class _ImpacketBackend:
    name = WMI_BACKEND_IMPACKET

    def __init__(self, access: RemoteAccess, *, request_timeout: float) -> None:
        try:
            from impacket.dcerpc.v5.dcom import wmi  # type: ignore[import-not-found]
            from impacket.dcerpc.v5.dcomrt import DCOMConnection  # type: ignore[import-not-found]
            from impacket.dcerpc.v5.dtypes import NULL  # type: ignore[import-not-found]
        except ImportError as exc:
            from dbabrain.lib.packaging import install_hint

            raise RemoteExecError(f"WMI from a Linux node needs impacket: `{install_hint('wmi')}`.",
                                  method=access.method, host=access.host) from exc
        self._access = access
        self._wmi = wmi
        self._null = NULL
        login = wmi_run.split_login(access.username)
        self._dcom = DCOMConnection(access.host, login.user, access.password, login.domain, "", "",
                                    oxidResolver=True)
        interface = self._dcom.CoCreateInstanceEx(wmi.CLSID_WbemLevel1Login, wmi.IID_IWbemLevel1Login)
        self._level1 = wmi.IWbemLevel1Login(interface)
        self._services: dict[str, Any] = {}

    def _service(self, namespace: str):
        if namespace not in self._services:
            self._services[namespace] = self._level1.NTLMLogin("//./" + namespace.replace("\\", "/"),
                                                               self._null, self._null)
        return self._services[namespace]

    def _registry(self):
        provider, _ = self._service("root\\default").GetObject("StdRegProv")
        return provider

    def query(self, namespace: str, wql: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        enum = self._service(namespace).ExecQuery(wql)
        try:
            while True:
                try:
                    batch = enum.Next(0xFFFFFFFF, 1)
                except Exception as exc:  # noqa: BLE001 - impacket ends an enumeration by raising S_FALSE.
                    if "S_FALSE" in str(exc):
                        break
                    raise
                if not batch:
                    break
                for obj in batch:
                    rows.append({name: prop.get("value") for name, prop in obj.getProperties().items()})
        finally:
            enum.RemRelease()
        return rows

    def reg_create_key(self, key: str) -> int:
        return int(self._registry().CreateKey(wmi_run.HKEY_LOCAL_MACHINE, key).ReturnValue)

    def reg_set(self, key: str, name: str, value: str) -> int:
        return int(self._registry().SetStringValue(wmi_run.HKEY_LOCAL_MACHINE, key, name, value).ReturnValue)

    def reg_get(self, key: str, name: str) -> str | None:
        out = self._registry().GetStringValue(wmi_run.HKEY_LOCAL_MACHINE, key, name)
        return out.sValue if int(out.ReturnValue) == 0 else None

    def reg_delete_value(self, key: str, name: str) -> None:
        self._registry().DeleteValue(wmi_run.HKEY_LOCAL_MACHINE, key, name)

    def reg_delete_key(self, key: str) -> None:
        self._registry().DeleteKey(wmi_run.HKEY_LOCAL_MACHINE, key)

    def create_process(self, command_line: str) -> tuple[int, int]:
        process, _ = self._service("root\\cimv2").GetObject("Win32_Process")
        out = process.Create(command_line, "C:\\", None)
        return int(out.ReturnValue), int(out.ProcessId)

    def close(self) -> None:
        for service in self._services.values():
            try:
                service.RemRelease()
            except Exception:  # noqa: BLE001 - closing.
                pass
        try:
            self._level1.RemRelease()
        finally:
            self._dcom.disconnect()


def _open_backend(access: RemoteAccess):
    """PowerShell on a Windows node, impacket elsewhere - the node decides, never the host."""
    timeout = max(float(REQUEST_TIMEOUT_FLOOR_SECONDS), float(access.timeout_seconds or 0) * 2)
    if sys.platform == "win32":
        return _PowershellBackend(access, request_timeout=timeout)
    try:
        return _ImpacketBackend(access, request_timeout=timeout)
    except RemoteExecError:
        raise
    except Exception as exc:  # noqa: BLE001 - impacket raises its own types for a refused login.
        raise _classify(exc, access, "connect") from exc


# --------------------------------------------------------------------------- #
# The session
# --------------------------------------------------------------------------- #
class WmiSession(RemoteSession):
    """A WMI session to one Windows host. Commands run under ``cmd.exe``; see the module docstring."""

    def __init__(self, access: RemoteAccess, *, backend: Any = None) -> None:
        super().__init__(access)
        self._backend = backend
        self._windows_directory: str | None = None

    @property
    def backend(self):
        if self._backend is None:
            self._backend = _open_backend(self.access)
        return self._backend

    def close(self) -> None:
        if self._backend is not None:
            self._backend.close()
            self._backend = None

    # -- reading ---------------------------------------------------------- #
    def query(self, wql: str, *, namespace: str = "root\\cimv2") -> list[dict[str, Any]]:
        """The rows of one WQL ``SELECT`` - nothing is started on the host."""
        return self.backend.query(namespace, wql)

    def windows_directory(self) -> str:
        if self._windows_directory is None:
            rows = self.query("SELECT WindowsDirectory FROM Win32_OperatingSystem")
            if not rows or not rows[0].get("WindowsDirectory"):
                raise RemoteExecError(f"{self.access.host} did not say where Windows is installed",
                                      method=self.access.method, host=self.access.host)
            self._windows_directory = str(rows[0]["WindowsDirectory"])
        return self._windows_directory

    def _alive(self, pid: int) -> bool:
        return bool(self.query(f"SELECT ProcessId FROM Win32_Process WHERE ProcessId={int(pid)}"))

    # -- running ---------------------------------------------------------- #
    def run(
        self,
        command: str | Sequence[str],
        *,
        timeout_seconds: int | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        stdin: str | bytes | None = None,
        check: bool = False,
        on_output: Any = None,
    ) -> RemoteResult:
        text = subprocess.list2cmdline([str(part) for part in command]) if isinstance(command, (list, tuple)) else str(command)
        result = self._run_cmd(wmi_run.cmd_script(text, env=env, cwd=cwd), shown=text,
                               timeout_seconds=timeout_seconds, stdin=stdin)
        if on_output is not None:
            # The output comes back whole, when the command has ended.
            for line in (result.stdout or "").splitlines(keepends=True):
                on_output(line)
        return result.check() if check else result

    def run_script(
        self,
        script: str | Path,
        *,
        shell: str | None = None,
        timeout_seconds: int | None = None,
        env: dict[str, str] | None = None,
        check: bool = False,
        stdin: str | bytes | None = None,
    ) -> RemoteResult:
        if (shell or SHELL_CMD) not in (SHELL_CMD, wmi_run.SCRIPT_VBSCRIPT):
            # Windows 2003 has no PowerShell, and a host reached over WMI is one that may not.
            raise RemoteExecError(f"over WMI a script runs under cmd.exe or cscript; a {shell} script cannot",
                                  method=self.access.method, host=self.access.host)
        body = script.read_text(encoding="utf-8-sig") if isinstance(script, Path) else str(script)
        if shell == wmi_run.SCRIPT_VBSCRIPT:
            # The environment is still set by cmd, and the script reads it from the process.
            result = self._run_cmd(wmi_run.cmd_script(wmi_run.vbscript_launcher(), env=env),
                                   shown="<vbscript>", timeout_seconds=timeout_seconds, stdin=stdin,
                                   vbscript=body)
        else:
            result = self._run_cmd(wmi_run.cmd_script(body, env=env), shown="<cmd script>",
                                   timeout_seconds=timeout_seconds, stdin=stdin)
        return result.check() if check else result

    def _run_cmd(self, script_text: str, *, shown: str, timeout_seconds: int | None,
                 stdin: str | bytes | None, vbscript: str = "") -> RemoteResult:
        access = self.access
        if stdin is not None:
            # A process started over WMI has no stdin to hand it; refused rather than dropped, so a
            # secret meant for stdin is never quietly lost - nor moved into the script.
            raise RemoteExecError("a script's stdin is offered over SSH and locally, not over WMI",
                                  method=access.method, host=access.host)
        timeout = self._timeout(timeout_seconds)
        started = time.monotonic()
        run_id = uuid.uuid4().hex
        key = wmi_run.run_key(run_id)
        base = wmi_run.runner_base(self.windows_directory(), run_id)
        backend = self.backend
        pid = 0
        try:
            if backend.reg_create_key(key) != 0 or backend.reg_set(key, "script", script_text) != 0 or (
                    vbscript and backend.reg_set(key, "vbs", vbscript) != 0):
                raise RemoteExecError(f"could not write the script into HKLM\\{key} on {access.host}",
                                      method=access.method, host=access.host)
            rv, pid = backend.create_process(wmi_run.runner_command_line(key=key, base=base))
            if rv != 0:
                raise RemoteExecError(f"Win32_Process.Create answered {rv} on {access.host}",
                                      method=access.method, host=access.host)
            exit_text = self._wait(backend, key, pid, timeout=timeout, started=started, base=base)
            stdout = backend.reg_get(key, "stdout") or ""
        finally:
            self._forget(backend, key)
        try:
            exit_code = int(str(exit_text).strip())
        except ValueError:
            exit_code = -1
        return RemoteResult(method=access.method, host=access.host, command=shown, exit_code=exit_code,
                            stdout=stdout, stderr="", duration_seconds=round(time.monotonic() - started, 3),
                            backend=getattr(backend, "name", ""))

    def _wait(self, backend, key: str, pid: int, *, timeout: int | None, started: float, base: str) -> str:
        """The run's exit code, once its runner has written it.

        A runner that is gone without writing one ended abnormally - killed on the host, or cmd.exe
        never started; its exit code is not knowable, so that is an error, not a guess."""
        delay = _POLL_FIRST_SECONDS
        while True:
            exit_text = backend.reg_get(key, "rc")
            if exit_text is not None:
                return exit_text
            if not self._alive(pid):
                exit_text = backend.reg_get(key, "rc")
                if exit_text is not None:
                    return exit_text
                raise RemoteExecError(f"the runner (pid {pid}) on {self.access.host} ended without an exit code",
                                      method=self.access.method, host=self.access.host)
            if timeout is not None and time.monotonic() - started > timeout:
                self._stop(backend, pid, base)
                raise RemoteCommandTimeoutError(
                    f"WMI command timed out after {timeout} seconds on {self.access.host}.",
                    method=self.access.method, host=self.access.host,
                    duration_seconds=round(time.monotonic() - started, 3))
            time.sleep(delay)
            delay = min(_POLL_MAX_SECONDS, delay * 2)

    def _stop(self, backend, pid: int, base: str) -> None:
        """A run past its deadline: its runner and every process under it, then its files.
        ``taskkill /T`` is on every Windows since XP, so the tree goes in one call."""
        for command_line in (f"taskkill.exe /F /T /PID {int(pid)}", wmi_run.cleanup_command_line(base)):
            try:
                backend.create_process(command_line)
            except RemoteExecError:
                pass
            time.sleep(_STOP_PAUSE_SECONDS)

    @staticmethod
    def _forget(backend, key: str) -> None:
        for name in ("script", "vbs", "stdout", "rc"):
            try:
                backend.reg_delete_value(key, name)
            except RemoteExecError:
                pass
        try:
            backend.reg_delete_key(key)
        except RemoteExecError:
            pass
