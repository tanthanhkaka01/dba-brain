"""Who is signed in on a host, and where on it the password of an account lies.

2026-12-29: six servers were known to hold a forgotten session of the domain's Administrator - found by asking for that name. Asked by what an account
may do, a domain administrator was signed in on 49 of 69 servers, most of them as an account whose name says nothing (a service account in Domain
Admins), and SQL Server ran as it on eleven. So what must hold: an account is judged by its groups and never by its name; one nobody can judge is
'not known' and never 'ordinary'; the machine's own Administrator is not the domain's; and no password, hash or command line leaves the host.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

COLLECTORS = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors" / "os"
BASH, POWERSHELL = shutil.which("bash"), shutil.which("powershell")
SESSIONS, CREDENTIALS = "036_security_host_sessions", "037_security_host_credentials"
DOMAIN = "S-1-5-21-1-2-3"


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


# -- what an account may do -------------------------------------------------------------------------------------------- #
def _power(name, cases):
    """The collector's own Get-Power, asked for each (account, sid, groups Windows wrote down for it, None where it wrote none)."""
    if POWERSHELL is None:
        pytest.skip("needs Windows PowerShell")
    text = (COLLECTORS / "windows" / f"{name}.ps1").read_text(encoding="utf-8")
    function = text[text.index("function Get-Power("):]
    function = function[:function.index("\n}\n") + 3]
    asked = json.dumps([{"account": a, "sid": s, "groups": g} for a, s, g in cases])
    script = function + """
$env:COMPUTERNAME = 'DB01'; $script:admins = @('S-1-5-21-9-9-9-1105')
function Get-ItemProperty { param($Path, $ErrorAction) foreach ($c in $script:cases) { if ($c.sid -and $Path -like "*\\$($c.sid)\\GroupMembership" -and $null -ne $c.groups) {
  $o = New-Object PSObject; $o | Add-Member NoteProperty Count $c.groups.Count; $i = 0; foreach ($g in $c.groups) { $o | Add-Member NoteProperty "Group$i" $g; $i++ }; return $o } } }
$script:cases = [Console]::In.ReadToEnd() | ConvertFrom-Json
foreach ($c in $script:cases) { (Get-Power $c.account $c.sid)[0] }
"""
    done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script], input=asked, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout.split("\n")[:len(cases)]


@pytest.mark.parametrize("name", [SESSIONS, CREDENTIALS])
def test_an_account_is_judged_by_its_groups_and_not_by_its_name(name):
    ordinary = ["S-1-1-0", f"{DOMAIN}-513"]
    said = [line.strip() for line in _power(name, [
        ("CORP\\svc_erp", f"{DOMAIN}-31140", [*ordinary, f"{DOMAIN}-512"]),
        ("CORP\\architect", f"{DOMAIN}-1200", [*ordinary, f"{DOMAIN}-519"]),
        ("CORP\\Administrator", f"{DOMAIN}-500", None),
        ("DB01\\Administrator", "S-1-5-21-9-9-9-500", None),
        ("CORP\\anna", f"{DOMAIN}-1105", ordinary),
        ("CORP\\ops", f"{DOMAIN}-1300", [*ordinary, "S-1-5-32-544"]),
        ("CORP\\new", f"{DOMAIN}-1400", None),
        ("CORP\\gone", None, None),
        ("DB01\\khoa", "S-1-5-21-9-9-9-1105", None),
    ])]
    assert said == ["domain admin", "domain admin", "domain admin", "administrator of this host", "ordinary", "administrator of this host",
                    "not known", "not known", "administrator of this host"]


def test_the_two_files_judge_an_account_by_the_same_words():
    def power(name):
        text = (COLLECTORS / "windows" / f"{name}.ps1").read_text(encoding="utf-8")
        return text[text.index("function Get-Sid("):].split("\n}\n")[0] + text[text.index("function Get-Power("):].split("\n}\n")[0]

    assert power(SESSIONS) == power(CREDENTIALS)


# -- the sessions ------------------------------------------------------------------------------------------------------- #
def test_only_a_domain_administrator_left_behind_is_a_warning_and_never_on_a_domain_controller():
    code = _ps1(SESSIONS)
    assert code.count("'WARNING'") == 1
    assert "if ($power[0] -eq 'domain admin') { $strong++ if ($role -ge 4) {" in code and "elseif ($idle -ge $limit) { $status = 'WARNING'" in code


def test_a_session_list_that_is_refused_is_said_and_is_not_nobody():
    code = _ps1(SESSIONS)
    assert "$count = 'not read'" in code and "New-MetricRow 'session' 'unreadable' 'unreadable'" in code


@pytest.mark.parametrize("line, signed", [
    ("anna     pts/0        2026-12-29 09:12 00:14        4711 (192.0.2.7)", "2026-12-29"),
    ("anna     pts/0        Dec 29 09:12 00:14        4711 (192.0.2.7)", "-12-29"),
])
def test_a_terminal_is_one_row_however_the_host_writes_its_date(line, signed):
    row = next(row for item, row in _linux(SESSIONS, WHO=line, TZ="UTC").items() if item.startswith("session:"))
    said = _facts(row)
    assert (row["metric_value"], said["account"], said["from"], said["at"], said["left_for"]) == ("840", "anna", "192.0.2.7", "pts/0", "0 h 14 min")
    assert signed in said["signed_in"]


def test_a_terminal_at_the_console_and_inside_tmux_keeps_its_columns():
    rows = _linux(SESSIONS, WHO="root     tty1         Dec 11 02:26 00:05     1752823\ndev      pts/2        Nov 26 02:25 .     3149575 (tmux(3149575).%0)", TZ="UTC")
    said = {_facts(row)["account"]: _facts(row)["from"] for item, row in rows.items() if item.startswith("session:")}
    assert said == {"root": "at the console", "dev": "tmux(3149575).%0"}


LOGIND = """Name=anna
Timestamp=Tue 2026-12-29 09:12:40 UTC
TTY=pts/0
RemoteHost=192.0.2.7
Leader=4711
Class=user
State=active

Name=dev
Timestamp=Wed 2026-12-30 08:00:44 UTC
TTY=
RemoteHost=192.0.2.12
Leader=4712
Class=user
State=active

Name=dev
Timestamp=Wed 2026-12-30 08:00:44 UTC
TTY=
Class=manager
State=active

Name=bob
Timestamp=Tue 2026-12-29 07:00:00 UTC
TTY=pts/3
Class=user
State=closing
"""


def test_a_host_without_utmp_is_asked_through_logind():
    """Ubuntu 26.04 has no /run/utmp and a who that prints nothing and ends with 0: 26 reads of a host said nobody, with somebody signed in."""
    rows = _linux(SESSIONS, LOGINCTL=LOGIND, TZ="UTC")
    [(item, row)] = [(item, row) for item, row in rows.items() if item.startswith("session:")]
    said = _facts(row)
    assert item == "session:anna#pts/0#2026-12-29T09:12:00Z" and (said["from"], said["at"]) == ("192.0.2.7", "pts/0")


def test_a_session_without_a_terminal_is_counted_and_not_listed():
    """A tunnel, a copy, a program's own connection: dbabrain's is one."""
    assert _facts(_linux(SESSIONS, LOGINCTL=LOGIND, TZ="UTC")["sessions"])["without_a_terminal"] == "1"


def test_who_is_believed_only_where_it_has_a_file_to_read():
    code = (COLLECTORS / "linux" / f"{SESSIONS}.sh").read_text(encoding="utf-8")
    assert "[ -e /run/utmp ] || [ -e /var/run/utmp ]" in code and "neither who (there is no /run/utmp) nor loginctl answers here" in code


def test_an_administrator_of_the_host_left_behind_is_counted():
    """192.0.2.248: left_behind=0, over an administrator of the host disconnected for 15 days."""
    code = _ps1(SESSIONS)
    assert "elseif ($power[0] -eq 'administrator of this host' -and $one.State -eq 4 -and $idle -ge $limit) { $leftHere++" in code
    assert "administrators_of_this_host_left_behind=$leftHere" in code


def test_nobody_signed_in_is_nought_and_no_session():
    rows = _linux(SESSIONS, WHO="")
    assert list(rows) == ["sessions"] and rows["sessions"]["metric_value"] == "0"


# -- what containers were given ---------------------------------------------------------------------------------------- #
def _containers(tmp_path, *held, users="dev"):
    return _linux(CREDENTIALS, HOMES="", FSTAB="", TICKETS=(tmp_path / "none").as_posix(), CONTAINERS="\n".join(held), USERS_OF_THE_ENGINE=users)


def test_a_container_that_was_given_a_password_is_a_row_with_the_names_alone(tmp_path):
    rows = _containers(tmp_path, "/shop|||PATH SHOP_DB_PASSWORD SHOP_API_KEY PWD LANG ", "/plain|||PATH HOME ", "/file|||POSTGRES_PASSWORD_FILE ")
    said = _facts(rows["container:shop"])
    assert (said["what"], said["account"], said["state"]) == ("shop: SHOP_API_KEY SHOP_DB_PASSWORD", "root dev", "password in clear")
    assert [item for item in rows if item.startswith("container:")] == ["container:shop"], "one that names a file holds no password"


def test_a_settings_file_beside_the_compose_file_is_read_for_its_names(tmp_path):
    (tmp_path / "shop.env").write_text("# SHOP_DB_PASSWORD=old\nSHOP_DB_PASSWORD=hunter2\nSHOP_PORT=80\nEMPTY_TOKEN=\n", encoding="utf-8", newline="\n")
    folder = re.sub(r"^([A-Za-z]):", lambda drive: "/" + drive.group(1).lower(), tmp_path.as_posix())      # as Git Bash names a drive
    rows = _containers(tmp_path, f"/shop|{folder}||PATH ")
    [row] = [row for item, row in rows.items() if item.startswith("file:")]
    assert _facts(row)["detail"].startswith("names SHOP_DB_PASSWORD") and "TOKEN" not in row["message"]
    assert "hunter2" not in str(rows)


def test_the_engine_is_never_asked_for_a_value():
    code = (COLLECTORS / "linux" / f"{CREDENTIALS}.sh").read_text(encoding="utf-8")
    [names] = [line for line in code.splitlines() if line.startswith("names=")]
    assert "{{$said := split . \"=\"}}" in names and "{{index $said 0}}" in names and names.count("index $said 1") == 1 and "{{if index $said 1}}" in names


# -- what lies on the host ------------------------------------------------------------------------------------------------ #
def test_a_managed_account_is_no_password_that_lies_there():
    code = _ps1(CREDENTIALS)
    assert r"if ($one[0] -match '\$$') { $power = @('managed by Windows'" in code


def test_only_a_task_saved_with_its_password_keeps_one():
    assert "if ($as.LogonType -eq 1 -or $as.LogonType -eq 6)" in _ps1(CREDENTIALS)


def test_a_part_that_is_not_read_is_named_in_the_summary():
    code = _ps1(CREDENTIALS)
    for part in ("'services'", "'tasks'", "'IIS'", "'programs'"):
        assert f"$unread += {part}" in code


@pytest.mark.parametrize("name", [SESSIONS, CREDENTIALS])
def test_neither_file_reads_a_password_a_hash_or_a_command_line(name):
    code = _ps1(name)
    assert not re.search(r"CommandLine|GetAttribute\('password'\)|lsass|sekurlsa|SAM\\\\SAM|SECURITY\\\\Policy", code, re.I)
    if name == CREDENTIALS:       # the one password it looks for is asked whether it is there, and nothing else
        assert code.count("'DefaultPassword'") == 1 and "if (-not [string]::IsNullOrEmpty([string](Get-Registry $winlogon 'DefaultPassword')))" in code


def test_on_linux_a_secret_everybody_may_read_is_the_warning_and_none_is_printed(tmp_path):
    home = tmp_path / "anna"
    (home / ".ssh").mkdir(parents=True)
    (home / ".pgpass").write_text("db01:5432:*:app:Summer2026!\n", encoding="utf-8")
    (home / ".ssh" / "id_ed25519").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nc2VjcmV0\n-----END OPENSSH PRIVATE KEY-----\n", encoding="utf-8")
    (home / ".ssh" / "notes.txt").write_text("no key\n", encoding="utf-8")
    fstab = tmp_path / "fstab"
    fstab.write_text("//nas/backup /mnt/nas cifs username=svc,password=Hunter2!,uid=0 0 0\nUUID=1 / ext4 defaults 0 1\n", encoding="utf-8")
    rows = _linux(CREDENTIALS, HOMES=home.as_posix(), FSTAB=fstab.as_posix(), TICKETS=tmp_path.as_posix(), KEYGEN="yes")
    kinds = {_facts(row)["kind"]: row for item, row in rows.items() if item != "credentials"}
    assert set(kinds) == {"private SSH key", "password file", "share"} and rows["credentials"]["metric_value"] == "3"
    assert kinds["share"]["status"] == "WARNING" and kinds["private SSH key"]["metric_value"] == "no passphrase"
    assert not re.search("Summer2026|Hunter2|c2VjcmV0", json.dumps(rows))


def test_a_home_that_cannot_be_looked_at_is_counted():
    assert 'homes_not_read=$closed' in (COLLECTORS / "linux" / f"{CREDENTIALS}.sh").read_text(encoding="utf-8")
