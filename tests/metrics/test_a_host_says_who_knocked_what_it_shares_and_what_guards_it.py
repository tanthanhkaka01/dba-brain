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


KEYS_ALONE = """1766620000.1 db1 sshd-session[10]: Connection closed by authenticating user dev 192.0.2.93 port 50000 [preauth]
1766620100.2 db1 sshd-session[11]: Invalid user Summer2026! from 192.0.2.94 port 50001
1766620100.3 db1 sshd-session[11]: Connection closed by invalid user Summer2026! 192.0.2.94 port 50001 [preauth]
1766620200.4 db1 sshd-session[12]: error: Refused by key options
1766620200.5 db1 sshd-session[12]: Disconnected from authenticating user backup 192.0.2.95 port 50002 [preauth]
1766620300.6 db1 sshd-session[13]: Authentication tried for dev with correct key but not from a permitted host (host=192.0.2.96, ip=192.0.2.96, required=192.0.2.0/28).
1766620300.7 db1 sshd-session[13]: Accepted publickey for dev from 192.0.2.96 port 50003 ssh2: ED25519 SHA256:x
1766620400.8 db1 sshd-session[14]: User oracle from 192.0.2.97 not allowed because not listed in AllowUsers
1766620400.9 db1 sshd-session[14]: Connection closed by invalid user oracle 192.0.2.97 port 50004 [preauth]"""


def test_a_host_that_takes_keys_alone_tells_whom_it_refused():
    """sshd writes no "Failed" there: a host said 0 on a day it had refused four, and 95 in a month."""
    rows = _linux(LOGONS, LOGON_LINES=KEYS_ALONE)
    said = {item[len("source:"):]: (row["metric_value"], _facts(row)["account"], _facts(row)["reason"]) for item, row in rows.items() if item.startswith("source:")}
    assert said["192.0.2.93"] == ("1", "dev", "no key or password that is taken")
    assert said["192.0.2.94"] == ("1", "none that exists", "no such account")
    assert said["192.0.2.95"] == ("1", "backup", "a key that is not taken from there")
    assert said["192.0.2.97"][0] == "1" and rows["logons"]["metric_value"] == "4"


def test_a_connection_that_was_let_in_after_all_is_no_refusal():
    assert "source:192.0.2.96" not in _linux(LOGONS, LOGON_LINES=KEYS_ALONE)


def test_the_sign_ins_of_a_program_do_not_fill_the_limit(tmp_path):
    """A host dbabrain signs in to 5,000 times a day: its 12 refusals stood under *cut=yes*, and those of the morning would have been cut off."""
    if BASH is None:
        pytest.skip("needs bash")
    code = (COLLECTORS / "linux" / f"{LOGONS}.sh").read_text(encoding="utf-8")
    assert code.count("| of_the_refused") == 2 and code.count('tail -n "$most"') == 1, "each of the two ways to the log goes through it"
    many = "".join(f"176662{n:04d}.1 db1 sshd-session[{1000 + n}]: Accepted publickey for ops from 192.0.2.50 port {n} ssh2\n" for n in range(300))
    script = tmp_path / "f.sh"
    script.write_bytes(('most=20\n' + code[code.index("of_the_refused() {"):code.index("may=$as_root")] + "\nof_the_refused\n").encode("utf-8"))
    kept = subprocess.run([BASH, script.as_posix()], input=(KEYS_ALONE + "\n" + many).encode("utf-8"), capture_output=True, timeout=60).stdout.decode("utf-8").splitlines()
    assert len(kept) == 9 and [line for line in kept if "Accepted" in line] == [line for line in KEYS_ALONE.splitlines() if "Accepted" in line]


def test_a_process_number_that_is_given_out_again_takes_no_refusal_back():
    """Four refusals of a month were gone from two hosts: days later another connection under the same number was let in."""
    refused = "1766620000.1 db1 sshd-session[10]: Connection closed by authenticating user dev 192.0.2.93 port 50000 [preauth]"
    days_later = "\n1767000000.2 db1 sshd-session[10]: Accepted publickey for ops from 192.0.2.50 port 40000 ssh2: ED25519 SHA256:x"
    refused_again = "\n1767200000.3 db1 sshd-session[10]: Connection closed by invalid user bob 192.0.2.93 port 50009 [preauth]"
    rows = _linux(LOGONS, LOGON_LINES=refused + days_later + refused_again)
    assert rows["source:192.0.2.93"]["metric_value"] == "2" and rows["logons"]["metric_value"] == "2"


def test_a_port_that_is_typed_as_a_name_is_no_port():
    """The name is the visitor's to choose, and the port is what the line ends with."""
    said = _linux(LOGONS, LOGON_LINES="1766620000.1 db1 sshd[7]: Invalid user a port 1 from 192.0.2.9 port 50000\n"
                                      "1766620001.1 db1 sshd[7]: Connection closed by invalid user a port 1 192.0.2.9 port 50000 [preauth]")
    assert said["source:192.0.2.9"]["metric_value"] == "1"


def test_a_connection_with_a_failed_line_is_counted_once():
    both = SSHD + "\n1766620200.4 db1 sshd-session[2]: Connection closed by invalid user Summer2026! 192.0.2.9 port 50002 [preauth]"
    assert _linux(LOGONS, LOGON_LINES=both)["logons"]["metric_value"] == "4"


def test_on_windows_the_machine_that_asked_is_named_as_it_calls_itself():
    """2,161 failed logons of a day, told by addresses that DHCP gives out."""
    code = _ps1(LOGONS)
    assert "$machine = Get-Clean $p[13].Value" in code and ' | machine=" + (& $said $one.machine 4)' in code
    assert "$p[5].Value" in code[code.index("else { $name = Get-Clean"):], "the account's name is still shown of one that exists alone"


def _pam(tmp_path, auth="auth required pam_unix.so\n", password="password required pam_unix.so\n", **files):
    (tmp_path / "pam").mkdir()
    (tmp_path / "security").mkdir()
    (tmp_path / "pam" / "common-auth").write_text(auth, encoding="utf-8", newline="\n")
    (tmp_path / "pam" / "common-password").write_text(password, encoding="utf-8", newline="\n")
    for name, text in files.items():
        (tmp_path / "security" / f"{name}.conf").write_text(text, encoding="utf-8", newline="\n")
    rows = _linux(DEFENCES, PAM_DIR=(tmp_path / "pam").as_posix(), SECURITY_DIR=(tmp_path / "security").as_posix())
    return rows["way_in:account lockout"]["metric_value"], rows["way_in:password length"]["metric_value"]


def test_when_a_linux_host_locks_an_account_is_said(tmp_path):
    assert _pam(tmp_path, auth="auth required pam_faillock.so preauth\n", password="password requisite pam_pwquality.so retry=3\n",
                faillock="# deny = 9\ndeny = 5\nunlock_time = 900\n", pwquality="minlen = 14\n") == ("after 5 wrong passwords", "14 characters")


def test_a_linux_host_that_never_locks_one_says_so(tmp_path):
    assert _pam(tmp_path) == ("never locked", "6 characters")


NET_ACCOUNTS = "Abmelden erzwingen:   Nie\nMin (Tage):  0\nMax:  42\nMinimale Kennwortlaenge:   0\nVerlauf:  Keine\nSperrschwelle:   {tries}\nDauer:  30\nFenster:   20\nRolle:  SERVER"


@pytest.mark.parametrize("tries, state", [("Nie", "never locked"), ("10", "after 10 wrong passwords")])
def test_a_windows_hosts_password_rules_are_read_whatever_its_language(tries, state):
    if not shutil.which("powershell"):
        pytest.skip("needs PowerShell")
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(COLLECTORS / "windows" / f"{DEFENCES}.ps1")], capture_output=True, text=True,
                          timeout=120, env={**os.environ, "NET_ACCOUNTS": NET_ACCOUNTS.format(tries=tries)})
    rows = {row["metric_item"]: row["metric_value"] for row in json.loads(done.stdout)}
    assert (rows["way_in:account lockout"], rows["way_in:password length"]) == (state, "none at all is taken")


def test_a_name_no_account_has_is_counted_and_never_shown():
    rows = _linux(LOGONS, LOGON_LINES=SSHD)
    assert _facts(rows["source:192.0.2.9"])["names_no_account_has"] == "1"
    assert "Summer2026" not in json.dumps(rows)


def test_windows_keeps_a_name_only_when_the_account_exists():
    code = _ps1(LOGONS)
    assert "if ($code -eq 'C0000064' -or $why -like '0x*') { $one.guessed[([string]$p[6].Value + '\\' + [string]$p[5].Value)] = 1 } else { $name =" in code
    assert 'names_no_account_has=" + $one.guessed.Count +' in code and code.count("$one.guessed") == 2, "how many there were, and none of them"


def test_each_attempt_is_told_in_its_hour_so_that_reads_that_overlap_are_not_added_up():
    """Read every hour over the last day: seven reads that each said 12 were the same twelve."""
    rows = _linux(LOGONS, LOGON_LINES=SSHD + "\n1709164800.0 db1 sshd[9]: Failed password for root from 192.0.2.8 port 22 ssh2")
    assert _facts(rows["source:192.0.2.9"])["by_hour"] == "2025-12-24T23x3" and _facts(rows["source:192.0.2.8"])["by_hour"] == "2024-02-29T00x1"
    assert _facts(rows["logons"])["by_hour"] == "yes"
    code = _ps1(LOGONS)
    assert "$hour = $event.TimeCreated.ToUniversalTime().ToString('yyyy-MM-ddTHH')" in code and '" | by_hour=" + (@($one.hour.Keys | Sort-Object' in code
    assert '$told = if ($total -is [int]) { "covers_seconds=$covers | by_hour=yes | " } else { \'\' }' in code and "window_seconds=$window | ${told}cut=$cut" in code
    assert "Get-WinEvent -LogName Security -Oldest -MaxEvents 1" in code


def test_a_name_tried_twice_is_one_name():
    twice = SSHD + "\n1766620210.3 db1 sshd-session[2]: Failed password for invalid user Summer2026! from 192.0.2.9 port 50002 ssh2"
    said = _facts(_linux(LOGONS, LOGON_LINES=twice)["source:192.0.2.9"])
    assert (said["names_no_account_has"], said["by_hour"]) == ("1", "2025-12-24T23x4")


def test_a_quiet_log_is_nought_and_no_source():
    rows = _linux(LOGONS, LOGON_LINES="")
    assert list(rows) == ["logons"] and rows["logons"]["metric_value"] == "0"


def test_a_log_this_login_may_not_read_is_never_a_quiet_one():
    """Windows' own answer for both is 'no events were found': the right is asked first, and the audit policy after."""
    code = _ps1(LOGONS)
    assert code.index("Assert-Readable 'Security'") < code.index("Id = 4625") and code.index("Assert-Readable 'System'") < code.index("Id = 104")
    assert "GetLogInformation(" in code and "if ($policy -match 'No Auditing|^Success$') { $total = 'not audited'" in code and "'audit:logon' 'off' 'setting'" in code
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


def test_what_guards_the_antivirus_is_a_row_and_remote_desktop_says_who_the_firewall_lets_in():
    """"Defender: on" was the whole of it on a server where one command of any administrator's program switches it off."""
    code = _ps1(DEFENCES)
    assert "$guarded = $defender.IsTamperProtected" in code and "'antivirus:WinDefend tamper protection' $state" in code
    assert "if ($null -eq $guarded) { 'not in this Windows' }" in code, "an older Windows has no such thing, which is not 'off'"
    assert "let_in=$let | detail=port $port" in code and "'PortNumber'" in code, "the port somebody moved it to, not 3389 by heart"


def test_a_linux_host_answers_whatever_it_has():
    rows = _linux(DEFENCES)
    assert rows and {row["status"] for row in rows.values()} == {"LOGGING"} and any(item.startswith("firewall") for item in rows)


#: What the collector asks a Linux host for, answered by a stand-in of each command. ``active``: the services that run.
UFW = Path("/etc/ufw/ufw.conf")
STAND_INS = {
    "id": 'case "$1" in -u) echo "${AS:-0}" ;; *) echo root ;; esac', "iptables": 'printf "%s" "${RULES:-}"', "nft": 'printf "%s" "${NFT:-}"', "sudo": "exit 1",
    "systemctl": 'case "$1" in is-active) case " ${ACTIVE:-} " in *" $3 "*) exit 0 ;; *) exit 3 ;; esac ;; list-unit-files) case " ${INSTALLED:-} " in *" ${3%.service} "*) echo "$3 enabled" ;; esac ;; esac',
}


def _guarded(folder, **host):
    """The rows of the kind ``firewall`` that say nothing at all is in force, on a host that answers so."""
    if BASH is None:
        pytest.skip("needs bash")
    if UFW.is_file() and re.search(r"(?im)^ENABLED=yes", UFW.read_text(encoding="utf-8")):
        pytest.skip("this machine's own ufw is switched on, and is in force")
    for name, answer in STAND_INS.items():
        (folder / name).write_text(f"#!/bin/bash\n{answer}\n", encoding="utf-8", newline="\n")
        (folder / name).chmod(0o755)
    done = subprocess.run([BASH, "-c", 'PATH="$(cd "$1" && pwd):$PATH"; export PATH; . "$2"', "bash", folder.as_posix(), (COLLECTORS / "linux" / f"{DEFENCES}.sh").as_posix()],
                          capture_output=True, text=True, timeout=60, env={**os.environ, **host})
    assert done.returncode == 0, done.stderr
    rows = [row for row in json.loads(done.stdout) if row["metric_item"].startswith("firewall:")]
    # No stand-in hides a ufw this machine has: switched off, its row stands where "none" does on a host without one.
    rows = [row for row in rows if row["metric_item"] != "firewall:ufw"] or [{**row, "metric_item": "firewall:none"} for row in rows]
    assert rows, "no row says anything of a firewall"
    return [row["metric_item"] for row in rows if _facts(row).get("in_force") == "none"]


@pytest.mark.parametrize(("host", "said_by"), [
    ({"RULES": "-P INPUT ACCEPT\n"}, ["firewall:iptables"]),
    ({"RULES": "-P INPUT ACCEPT\n", "INSTALLED": "firewalld"}, ["firewall:iptables"]),
    ({"INSTALLED": "firewalld"}, ["firewall:firewalld"]),
    ({}, ["firewall:none"]),
    ({"RULES": "-P INPUT DROP\n"}, []),
    ({"RULES": "-P INPUT ACCEPT\n-A INPUT -s 192.0.2.7/32 -j DROP\n"}, []),
    ({"RULES": "-P INPUT ACCEPT\n", "INSTALLED": "firewalld", "ACTIVE": "firewalld"}, []),
    ({"RULES": "-P INPUT ACCEPT\n", "NFT": "table inet own {\n chain in {\n  type filter hook input priority 0; policy drop;\n"}, []),
    ({"AS": "1000"}, [])],
    ids=["no rule", "firewalld stopped", "firewalld stopped, no iptables", "no tool at all", "a policy that drops", "one rule", "firewalld", "rules of nftables' own", "a login that may not read them"])
def test_a_linux_host_says_that_no_firewall_is_in_force_only_where_none_is(tmp_path, host, said_by):
    """iptables lists no rule on a host that firewalld or nftables guards, and a login without root sees none anywhere."""
    assert _guarded(tmp_path, **host) == said_by
