"""Who failed to log on to a host, which folders it shares and with whom, and whether its firewall and antivirus are on.

Three lists of the server page (2.9.0.21). The operator: *collect it all; the state of one database and its OS must be seen*. Each was tried on real
hosts first, and two of the answers were wrong in the way this work is about: Windows tells a login that may not read the Security log that *no
events were found*, word for word as for a quiet one, and a host that writes no failed logon down has none to show. Both read as nobody trying.

What must hold besides: a name typed at a failed logon is kept only when an account has it - people type their password there; and "anyone may write" is
said only when the share and the folder both let them.
"""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

COLLECTORS = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors" / "os"
BASH = shutil.which("bash")
LOGONS, SHARES, DEFENCES = "033_security_host_logons", "034_security_host_shares", "035_security_host_defences"


@functools.lru_cache(maxsize=None)
def _linux(name, **env):
    if BASH is None:
        pytest.skip("needs bash")
    done = subprocess.run([BASH, (COLLECTORS / "linux" / f"{name}.sh").as_posix()], capture_output=True, text=True, timeout=60, env={**os.environ, **env})
    assert done.returncode == 0, done.stderr
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


def _facts(row):
    return dict(part.split("=", 1) for part in row["message"].split(" | "))


def _ps1(name):
    lines = (COLLECTORS / "windows" / f"{name}.ps1").read_text(encoding="utf-8").splitlines()
    return re.sub(r"\s+", " ", " ".join(line for line in lines if not line.lstrip().startswith("#")))


# -- failed logons ----------------------------------------------------------------------------------------------------- #
SSHD = """1766620000.1 db1 sshd[1]: Failed password for root from 192.0.2.9 port 50000 ssh2
1766620100.2 db1 sshd[1]: Failed password for root from 192.0.2.9 port 50001 ssh2
1766620200.3 db1 sshd-session[2]: Failed password for invalid user Summer2026! from 192.0.2.9 port 50002 ssh2
1766620300.4 db1 sshd[3]: Failed publickey for backup from 2001:db8::7 port 40000 ssh2"""


def test_an_address_is_one_row_with_how_often_when_and_which_accounts():
    rows = _linux(LOGONS, LOGON_LINES=SSHD)
    assert {item: row["metric_value"] for item, row in rows.items() if item.startswith("source:")} == {"source:192.0.2.9": "3", "source:2001:db8::7": "1"}
    said = _facts(rows["source:192.0.2.9"])
    assert (said["account"], said["first"], said["last"], said["way"]) == ("root", "2025-12-24T23:46:40Z", "2025-12-24T23:50:00Z", "SSH password")


def test_a_name_no_account_has_is_counted_and_never_shown():
    rows = _linux(LOGONS, LOGON_LINES=SSHD)
    assert _facts(rows["source:192.0.2.9"])["names_no_account_has"] == "1"
    assert "Summer2026" not in json.dumps(rows)


def test_windows_keeps_a_name_only_when_the_account_exists():
    code = _ps1(LOGONS)
    assert "if ($code -eq 'C0000064' -or $why -like '0x*') { $one.unknown++ } else { $name =" in code


def test_a_quiet_log_is_nought_and_no_source():
    rows = _linux(LOGONS, LOGON_LINES="")
    assert list(rows) == ["logons"] and rows["logons"]["metric_value"] == "0"


def test_a_log_this_login_may_not_read_is_never_a_quiet_one():
    """Windows' own answer for both is 'no events were found': the right is asked first, and the audit policy after."""
    code = _ps1(LOGONS)
    assert code.index("Assert-Readable 'Security'") < code.index("Id = 4625") and code.index("Assert-Readable 'System'") < code.index("Id = 104")
    assert "GetLogInformation(" in code and "if ($policy -match 'No Auditing|^Success$') { $total = 'not audited'" in code
    linux = (COLLECTORS / "linux" / f"{LOGONS}.sh").read_text(encoding="utf-8")
    assert linux.index('elif [ "$may" = no ]') < linux.index("journalctl -q"), "a login outside adm is shown its own messages alone, and no error"


def test_an_installed_service_is_shown_without_its_arguments():
    code = _ps1(LOGONS)
    assert "if ($command -match '^\"([^\"]+)\"') { $command = $Matches[1] }" in code


# -- shares --------------------------------------------------------------------------------------------------------------- #
EXPORTS = """/backup *(rw,sync,no_root_squash) 192.0.2.4(rw)   # all of them
"/data/with space" 192.0.2.0/24(ro)
/pub
/etab *(ro,wdelay,root_squash)"""
SMB = """[global]
  guest ok = yes
[scans]
  path = /srv/scans
  guest ok = Yes
  read only = No
[print$]
  path = /var/lib
[team]
  path = /srv/team
  writeable = yes"""


def test_an_export_says_whether_every_host_may_write():
    rows = _linux(SHARES, EXPORTS=EXPORTS, SMB_CONF="")
    assert {item[10:]: row["metric_value"] for item, row in rows.items() if item.startswith("share:nfs")} == {
        "/backup *": "anyone writes", "/backup 192.0.2.4": "named hosts write", "/data/with space 192.0.2.0/24": "named hosts read", "/pub *": "anyone reads", "/etab *": "anyone reads"}
    assert "root of the client is root here" in rows["share:nfs /backup *"]["message"] and "anyone_writes=1" in rows["shares"]["message"]


def test_a_samba_share_is_open_when_it_lets_guests_in_itself():
    rows = _linux(SHARES, EXPORTS="", SMB_CONF=SMB)
    assert {item: row["metric_value"] for item, row in rows.items() if item.startswith("share:samba")} == {"share:samba scans": "anyone writes", "share:samba team": "named accounts only"}


@pytest.mark.parametrize("path", ["windows/034_security_host_shares.ps1", "windows_wmi/034_security_host_shares.vbs"])
def test_windows_says_anyone_writes_when_the_share_and_the_folder_both_let_them(path):
    code = re.sub(r"\s+", " ", (COLLECTORS / path).read_text(encoding="utf-8"))
    assert ("[math]::Min($throughShare, $throughFolder)" in code) if path.endswith("ps1") else ("If b < a Then a = b" in code)
    for sid in ("S-1-1-0", "S-1-5-7", "S-1-5-11", "S-1-5-32-545", "S-1-5-32-546", "-513", "-514"):
        assert sid in code, sid
    assert "'not read'" in code or '"not read"' in code


# -- what guards it --------------------------------------------------------------------------------------------------------- #
def test_the_firewall_is_read_as_it_is_in_force_and_says_what_off_means():
    code = _ps1(DEFENCES)
    assert "HNetCfg.FwPolicy2" in code and "if (-not $on) { 'every port that listens can be reached' }" in code


def test_a_defender_that_does_not_run_has_no_age():
    assert "[long]$defender.AntivirusSignatureAge -lt 65535" in _ps1(DEFENCES)


def test_a_linux_host_answers_whatever_it_has():
    rows = _linux(DEFENCES)
    assert rows and {row["status"] for row in rows.values()} == {"LOGGING"} and any(item.startswith("firewall") for item in rows)
