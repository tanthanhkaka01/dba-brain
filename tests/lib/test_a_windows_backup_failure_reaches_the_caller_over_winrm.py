"""A SQL Server backup that fails on a Windows host must say so to the worker that ran it.

Over WinRM the script runs in a remoting pipeline with no console (pypsrp attaches no host): there
``$Host.UI.WriteErrorLine`` writes nowhere and ``exit 1`` arrives as 0. On 2026-12-10 a production server's
DIFF of one database failed that way, every 30 minutes from 03:00 to 06:00, and the worker could only
say "exited 0 without printing RESULT=ok" - the engine's reason was gone. Off the console the
script's error line is now a non-terminating error record: the pipeline's error stream carries it,
the pipeline counts as failed, and the loop still reaches the next database.

These run the script's own ``Write-Stderr`` in Windows PowerShell - once in a runspace with no host
(the WinRM case), once on the console - so they need ``powershell.exe`` and are skipped elsewhere.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.lib.paths import resolve_tool_path

PS1 = resolve_tool_path("assets/backup/sqlserver/mssql_backup_database.ps1")
POWERSHELL = shutil.which("powershell.exe") or shutil.which("powershell")

pytestmark = pytest.mark.skipif(POWERSHELL is None, reason="needs Windows PowerShell")


def _write_stderr() -> str:
    """The script's own function, as it ships."""
    found = re.search(r"^function Write-Stderr\(\$text\) \{\n.*?^\}\n", PS1.read_text(encoding="utf-8").replace(
        "\r\n", "\n"), re.S | re.M)
    assert found, "the script defines Write-Stderr"
    return found.group(0)


def _body() -> str:
    return ("$ErrorActionPreference = 'Stop'\n" + _write_stderr()
            + "'before'\nWrite-Stderr 'ERROR backup failed: APP (diff) - Msg 3035'\n'after'\n")


def _run(tmp_path: Path, driver: str) -> subprocess.CompletedProcess:
    (tmp_path / "body.ps1").write_text(_body(), encoding="utf-8")
    script = tmp_path / "driver.ps1"
    script.write_text(driver, encoding="utf-8")
    return subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                           str(script), str(tmp_path / "body.ps1")],
                          capture_output=True, text=True, timeout=120)


def test_off_the_console_the_failure_is_an_error_record_and_the_loop_goes_on(tmp_path):
    driver = """param($body)
$ps = [powershell]::Create()
[void]$ps.AddScript((Get-Content -Raw -LiteralPath $body))
$out = $ps.Invoke()
'OUT=' + ($out -join '|')
'ERR=' + (($ps.Streams.Error | ForEach-Object { $_.ToString() }) -join '|')
'HAD=' + $ps.HadErrors
"""
    result = _run(tmp_path, driver)
    lines = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)

    assert lines.get("OUT") == "before|after", result.stdout + result.stderr
    assert lines.get("ERR") == "ERROR backup failed: APP (diff) - Msg 3035"
    assert lines.get("HAD") == "True", "the pipeline counts as failed - the caller's exit code"


def test_on_the_console_the_line_goes_to_stderr_as_before(tmp_path):
    result = _run(tmp_path, "param($body)\n. $body\n")

    assert result.stdout.split() == ["before", "after"]
    assert result.stderr.strip() == "ERROR backup failed: APP (diff) - Msg 3035"
