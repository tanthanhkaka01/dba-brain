"""How a command runs on a Windows host over WMI alone - the rules, not the connection.

Windows Server 2003 is still in the estate (the Oracle 8i hosts): it has no WinRM in its base
install, no OpenSSH server and no PowerShell, so neither ``ssh`` nor ``winrm`` reaches it. What it
does answer is DCOM on port 135 - WMI. ``cmd_access.method: "wmi"`` is that way in.

WMI can start a process (``Win32_Process.Create``) but hands nothing back: no stdout, no exit code.
The usual answer reads a file the command wrote over SMB, and that is closed twice here - Windows
2003 speaks only SMB1, and the master (Windows 11) has the SMB1 client switched off ("The specified
network name is no longer available", measured). So the round trip stays inside WMI:

1. the script goes into a registry value under :data:`RUN_KEY_ROOT` (``StdRegProv.SetStringValue``);
2. one ``Win32_Process.Create`` writes a small VBScript runner to ``%SystemRoot%\\Temp`` with ``echo``
   lines and starts it under ``cscript`` - both ship with every Windows since 2000;
3. the runner copies the script into a ``.cmd`` file, runs it with its output in a file, and writes
   the output and the exit code back into the same registry key; it deletes its three files;
4. the caller reads the two values (``StdRegProv.GetStringValue``) and deletes the key.

Nothing is left behind on a run that finishes. This module builds the text of each step; the
transport that carries it - PowerShell on a Windows node, impacket on Linux - is
``dbabrain.common.wmi``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "HKEY_LOCAL_MACHINE",
    "MAX_OUTPUT_CHARS",
    "RUN_KEY_ROOT",
    "SCRIPT_VBSCRIPT",
    "admin_share",
    "TRUNCATION_NOTE",
    "WmiLogin",
    "cleanup_command_line",
    "cmd_script",
    "escape_for_echo",
    "run_key",
    "runner_base",
    "runner_command_line",
    "runner_vbscript",
    "split_login",
    "vbscript_launcher",
]

#: A script that is VBScript rather than cmd (``WmiSession.run_script(shell=...)``): the OS metrics of
#: a Windows Server 2003 host are VBScript, run by ``cscript`` - 2003 has no PowerShell, and VBScript
#: reads WMI there the way the PowerShell scripts read it everywhere else.
SCRIPT_VBSCRIPT = "vbscript"

def admin_share(path: str) -> tuple[str, str]:
    """``D:\\a\\b.dmp`` as ``("D$", "a\\b.dmp")``: a local path on a Windows host, read over SMB through
    the drive's administrative share - which needs no share made on the host (no change to a database
    host). A path that is not ``<drive>:\\...`` is refused by name."""
    text = str(path or "").replace("/", "\\")
    if len(text) < 4 or text[1:3] != ":\\" or not text[0].isalpha():
        raise ValueError(f"not a local Windows path with a drive letter: {path!r}")
    rest = text[3:].strip("\\")
    if not rest:
        raise ValueError(f"a drive's root is not a file: {path!r}")
    return f"{text[0].upper()}$", rest

#: ``StdRegProv``'s handle for HKEY_LOCAL_MACHINE.
HKEY_LOCAL_MACHINE = 2147483650

#: Where a run keeps its script, output and exit code while it runs; one subkey per run.
RUN_KEY_ROOT = "SOFTWARE\\dbabrain\\run"

#: The runner keeps the tail of a longer output. A registry value is read back in one WMI call, and an
#: export log that ran for hours can be large; its end is where the verdict is.
MAX_OUTPUT_CHARS = 1_000_000
TRUNCATION_NOTE = "[dbabrain: output longer than {limit} characters; only its last part is kept]\r\n"

#: ``Win32_Process.Create`` takes the command line cmd.exe reads, and cmd.exe stops at 8191 characters.
MAX_COMMAND_LINE = 8191


@dataclass(frozen=True)
class WmiLogin:
    """A Windows login as WMI is handed it: ``domain`` is a machine name for a local account."""

    domain: str
    user: str

    @property
    def qualified(self) -> str:
        return f"{self.domain}\\{self.user}" if self.domain else self.user


def split_login(username: str) -> WmiLogin:
    """``ORACLE\\administrator`` -> ``("ORACLE", "administrator")``; ``user@domain`` kept whole.

    A local account on a host in a domain must be named with the host's *name* in front: on
    192.0.2.35 (machine ORACLE) ``ORACLE\\administrator`` logs in and ``192.0.2.35\\administrator``
    or ``.\\administrator`` is refused with "Access is denied" - the same password.
    """
    text = str(username or "").strip()
    if "\\" in text:
        domain, user = text.split("\\", 1)
        return WmiLogin(domain.strip(), user.strip())
    return WmiLogin("", text)


def run_key(run_id: str) -> str:
    return f"{RUN_KEY_ROOT}\\{run_id}"


def runner_base(windows_directory: str, run_id: str) -> str:
    """The path every file of a run starts with: ``<WindowsDirectory>\\Temp\\dbabrain_<id>``.

    ``%SystemRoot%\\Temp`` rather than the login's own temp folder: a process started over WMI has
    no loaded profile to put one in, and the system folder exists on every Windows."""
    return f"{str(windows_directory).rstrip(chr(92))}\\Temp\\dbabrain_{run_id}"


#: What may be the name of a variable handed to a script, over WMI as over SSH and WinRM (``common.remote_exec.shell_prelude``).
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def cmd_script(command: str, *, env: dict[str, str] | None = None, cwd: str | None = None) -> str:
    """A ``.cmd`` file's text: ``@echo off``, the environment, the folder, then the command.

    The values in ``env`` are written into the script - a registry value and a file on the host for
    as long as the run lasts, both removed when it ends. A secret handed this way is on that disk for
    that long; WMI offers no stdin to carry it instead."""
    lines = ["@echo off"]
    for name, value in (env or {}).items():
        if not ENV_NAME.fullmatch(str(name)):
            # Written into the script as it is: a name with a `"` and a `&` in it ends the `set` and is a command of its own.
            raise ValueError(f"{name!r} is not a variable name a shell can set")
        # `set "NAME=value"`: inside the quotes cmd reads & | < > ^ as text. A `%` in a .cmd file
        # starts an expansion even there, so it is doubled. A `"` cannot be carried at all.
        text = str(value)
        if '"' in text or "\n" in text or "\r" in text:
            raise ValueError(f"the value of {name} carries a double quote or a line break, which a cmd `set` cannot hold")
        lines.append(f'set "{name}={text.replace("%", "%%")}"')
    if cwd:
        lines.append(f'cd /d "{cwd}"')
    lines.extend(str(command).splitlines() or [""])
    return "\r\n".join(lines) + "\r\n"


def runner_vbscript(*, key: str, base: str, max_output_chars: int = MAX_OUTPUT_CHARS) -> list[str]:
    """The runner's lines. Each is echoed by cmd.exe, so none may carry ``%`` (expanded even when
    escaped on a command line); ``& | < > ^`` are caret-escaped by :func:`escape_for_echo`.
    ``On Error Resume Next`` so a failed delete never stops the exit code being written."""
    note = TRUNCATION_NOTE.format(limit=max_output_chars).replace("\r\n", "")
    return [
        "On Error Resume Next",
        'Set sh = CreateObject("WScript.Shell")',
        'Set fs = CreateObject("Scripting.FileSystemObject")',
        f'k = "HKLM\\{key}\\"',
        f'd = "{base}"',
        'Set f = fs.CreateTextFile(d + ".cmd", True, False)',
        'f.Write sh.RegRead(k + "script")',
        "f.Close",
        # A VBScript run carries its script in a second value, written beside the .cmd that starts
        # it (vbscript_launcher); a cmd run has no such value and RegRead leaves v empty.
        'v = ""',
        'v = sh.RegRead(k + "vbs")',
        "If Len(v) > 0 Then",
        'Set f = fs.CreateTextFile(d + ".m.vbs", True, False)',
        "f.Write v",
        "f.Close",
        "End If",
        # Out of the registry as soon as they are files: HKLM\SOFTWARE is readable by every local
        # user on NT 5, and the script carries its environment - a backup's password among it -
        # while the file sits in %SystemRoot%\Temp, where only its owner reads it.
        'sh.RegDelete k + "script"',
        'sh.RegDelete k + "vbs"',
        'rc = sh.Run("cmd.exe /Q /c " + d + ".cmd 1" + Chr(62) + d + ".out 2" + Chr(62) + Chr(38) + "1", 0, True)',
        'o = ""',
        'If fs.FileExists(d + ".out") Then',
        "Set t = fs.OpenTextFile(d + \".out\", 1)",
        "If Not t.AtEndOfStream Then o = t.ReadAll",
        "t.Close",
        "End If",
        f"If Len(o) > {max_output_chars} Then o = \"{note}\" + vbCrLf + Right(o, {max_output_chars})",
        'sh.RegWrite k + "stdout", o, "REG_SZ"',
        'sh.RegWrite k + "rc", CStr(rc), "REG_SZ"',
        'fs.DeleteFile d + ".cmd"',
        'fs.DeleteFile d + ".out"',
        'If fs.FileExists(d + ".m.vbs") Then fs.DeleteFile d + ".m.vbs"',
        "fs.DeleteFile WScript.ScriptFullName",
    ]


def escape_for_echo(line: str) -> str:
    """One line as ``echo`` must be given it inside ``cmd.exe /c``: cmd's own characters caret-escaped."""
    out = str(line).replace("^", "^^")
    for char in "&|<>":
        out = out.replace(char, "^" + char)
    return out


def runner_command_line(*, key: str, base: str, max_output_chars: int = MAX_OUTPUT_CHARS) -> str:
    """The one ``Win32_Process.Create`` command line: echo the runner into a file, then run it.

    ``echo line>file`` with no space before ``>``: a space there would end up in the file. Raises
    ``ValueError`` past cmd.exe's 8191 characters rather than letting cmd cut the runner short."""
    vbs = f"{base}.vbs"
    parts = []
    for index, line in enumerate(runner_vbscript(key=key, base=base, max_output_chars=max_output_chars)):
        if "%" in line:
            raise ValueError(f"runner line carries a '%', which cmd.exe would expand: {line!r}")
        parts.append(f"echo {escape_for_echo(line)}{'>' if index == 0 else '>>'}{vbs}")
    command = "cmd.exe /Q /c " + " & ".join(parts) + f" & cscript.exe //nologo //E:vbscript {vbs}"
    if len(command) > MAX_COMMAND_LINE:
        raise ValueError(f"the runner's command line is {len(command)} characters; cmd.exe stops at {MAX_COMMAND_LINE}")
    return command


def cleanup_command_line(base: str) -> str:
    """What removes a run's files when its runner was stopped before it could remove them itself."""
    return f"cmd.exe /Q /c del /f /q {base}.cmd {base}.out {base}.vbs {base}.m.vbs"


def vbscript_launcher() -> str:
    """The cmd line that runs a run's VBScript: the runner writes it as ``<base>.m.vbs``, beside the
    ``<base>.cmd`` this line is in, so ``%~dpn0`` (that .cmd's path without its extension) names it.
    ``//B`` is not used: a script error must reach the output, where the metric reports it."""
    return 'cscript.exe //nologo //E:vbscript "%~dpn0.m.vbs"'
