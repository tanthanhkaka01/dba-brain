"""The SQL Server backup script runs on Windows PowerShell 3.0 (ORD 518).

A Windows Server 2012 host runs PowerShell 3.0, and its first FULL died 0.7 s in: `Get-Command
sqlcmd.exe` answered three copies, and a 3.0 ApplicationInfo has `.Path` but neither `.Source` nor `.FullName`,
so the path the script called with `&` was empty - "The expression after '&' in a pipeline element produced a
object that was not valid". The next line it would have reached, `New-TemporaryFile`, is a 5.0 cmdlet. A backup
script runs on whatever the host has; these hold it to what 3.0 can do, and run its sqlcmd lookup the way 3.0
answers it.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "dbabrain/common/backup_scripts/sqlserver/mssql_backup_database.ps1"

#: What PowerShell 3.0 does not have: cmdlets of 4.0 / 5.0, classes and `::new()` (5.0), `??` (7).
LATER_THAN_3 = {
    "New-TemporaryFile": r"^(?!\s*#).*\bNew-TemporaryFile\b",
    "Get-FileHash": r"^(?!\s*#).*\bGet-FileHash\b",
    "Compress-Archive": r"\bCompress-Archive\b",
    "Expand-Archive": r"\bExpand-Archive\b",
    "::new()": r"::new\(",
    "a class": r"^\s*class\s+\w+",
    "using namespace": r"^\s*using\s+namespace\b",
    "??": r"^(?!\s*#).*\?\?",
}


def _code() -> str:
    return SCRIPT.read_text(encoding="utf-8")


@pytest.mark.parametrize("feature", sorted(LATER_THAN_3))
def test_the_script_uses_nothing_powershell_3_lacks(feature):
    found = [n for n, line in enumerate(_code().splitlines(), 1) if re.search(LATER_THAN_3[feature], line)]
    assert not found, f"{feature} on line(s) {found}"


def test_the_path_of_sqlcmd_is_never_read_from_source_alone():
    code = "\n".join(line for line in _code().splitlines() if not line.lstrip().startswith("#"))
    assert "$sqlcmd.Source" not in code and "$sqlcmd.FullName" not in code
    assert "@(Get-Command sqlcmd.exe -CommandType Application -ErrorAction SilentlyContinue)[0]" in code


def _lookup_block() -> str:
    code = _code()
    start = code.index("$sqlcmdPath = $null")
    end = code.index("if (-not $sqlcmdPath)", start)
    return code[start:end]


POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")


@pytest.mark.skipif(not POWERSHELL, reason="no PowerShell on this machine")
@pytest.mark.parametrize("found, expected", [
    # PowerShell 3.0's ApplicationInfo: Path only - three of them, as on ORD 518's host.
    ("@([pscustomobject]@{ Path = 'C:\\odbc130\\sqlcmd.exe' }, [pscustomobject]@{ Path = 'C:\\x86\\sqlcmd.exe' },"
     " [pscustomobject]@{ Path = 'C:\\sql100\\sqlcmd.exe' })[0]", "C:\\odbc130\\sqlcmd.exe"),
    # PowerShell 5.1's ApplicationInfo has Source as well.
    ("[pscustomobject]@{ Source = 'C:\\odbc170\\sqlcmd.exe' }", "C:\\odbc170\\sqlcmd.exe"),
    # A copy found by Test-Path is a FileInfo.
    ("[pscustomobject]@{ FullName = 'C:\\Program Files\\sqlcmd.exe' }", "C:\\Program Files\\sqlcmd.exe"),
])
def test_the_lookup_answers_one_path_however_the_host_s_powershell_describes_sqlcmd(found, expected):
    command = f"$sqlcmd = {found}\n{_lookup_block()}\nWrite-Output $sqlcmdPath"
    done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", command],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == expected
