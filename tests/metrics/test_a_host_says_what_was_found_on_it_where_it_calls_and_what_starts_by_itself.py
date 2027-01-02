"""What an antivirus found on a host, where the host calls out to, and what starts on it by itself.

2026-12-29: a trojan came to the operator over Telegram, a spreadsheet's name on a self-extracting archive. Read without running it: it makes
a service that ``cmd.exe`` starts from the account's own folder at every start, ends the antivirus, and calls one address. Asked what of that a
server would have shown, the answer was a service installed in the last week and an antivirus switched off - and nothing of the finding itself,
of the call, or of what starts by itself. The address had to be looked for by hand, on 84 hosts, for the moment of the look.

So what must hold: a finding that still stands is told, and one that was dealt with too, for a day; a state the antivirus does not name is asked
of the file and never taken for dealt with; a connection to an address the estate watches is told; what starts for the whole machine and can be
replaced by somebody who is no administrator, or lies in an account's own folder, is told; and no command line leaves a host.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

import pytest
from conftest import present_copies

from dbabrain.metrics.collectors.store import inventory_change

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors" / "os"
BASH, POWERSHELL = shutil.which("bash"), shutil.which("powershell")
THREATS, CONNECTIONS, AUTOSTART = "038_security_host_threats", "039_security_host_connections", "040_security_host_autostart"
CODES = ("SECURITY_HOST_THREATS", "SECURITY_HOST_CONNECTIONS", "SECURITY_HOST_AUTOSTART", "SECURITY_HOST_AUTOSTART_CHANGE")
NOW = 1798574400            # 2026-12-29 20:00:00 UTC
SECRETS = "Hunter2|SECRET123|Summer2026"


def _linux(name, **env):
    if BASH is None:
        pytest.skip("needs bash")
    done = subprocess.run([BASH, (COLLECTORS / "linux" / f"{name}.sh").as_posix()], capture_output=True, text=True, encoding="utf-8", timeout=120,
                          env={**os.environ, "TZ": "UTC", **{key: str(value) for key, value in env.items()}})
    assert done.returncode == 0, done.stderr
    return {row["metric_item"]: row for row in json.loads(done.stdout)}, done.stdout


def _facts(row):
    return dict(part.split("=", 1) for part in row["message"].split(" | "))


def _text(name):
    return (COLLECTORS / "windows" / f"{name}.ps1").read_text(encoding="utf-8")


def _ps1(name):
    return re.sub(r"\s+", " ", " ".join(line for line in _text(name).splitlines() if not line.lstrip().startswith("#")))


def _powershell(script, given=""):
    if POWERSHELL is None:
        pytest.skip("needs Windows PowerShell")
    # By a file: Windows takes no command line longer than 32,767 characters, and a collector's functions are longer.
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "asked.ps1"
        file.write_text(script, encoding="utf-8-sig")
        done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(file)], input=given,
                              capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _functions(name, first, last):
    """The collector's own functions from ``first`` up to the line ``last`` begins."""
    text = _text(name)
    return text[text.index(first):text.index(last)]


# -- what the antivirus found ------------------------------------------------------------------------------------------- #
def test_a_finding_that_stands_is_an_error_one_dealt_with_today_a_warning_and_an_old_one_is_kept_for_reading():
    said = _powershell(_functions(THREATS, "function Get-Became(", "function Get-Place(") + _functions(THREATS, "function Get-Grade(", "$rows = @();") + """
foreach ($id in 1, 2, 3, 4, 5, 6, 102, 103, 104, 105, 107) { $b = Get-Became $id; "$id=$($b[0])/$($b[1])" }
"grades=" + ((Get-Grade $true 'found, nothing done' 60 86400), (Get-Grade $false 'quarantined' 60 86400), (Get-Grade $false 'quarantined' 90000 86400), (Get-Grade $false 'allowed' 60 86400) -join ',')
""").strip().splitlines()
    became = dict(line.split("=", 1) for line in said if not line.startswith("grades"))

    assert {id for id, word in became.items() if word.endswith("/True")} == {"1", "102", "103", "104", "105", "107"}, "only seen, or what was tried failed"
    assert became["3"] == "quarantined/False" and became["4"] == "removed/False" and became["5"] == "allowed/False"
    assert said[-1] == "grades=ERROR,WARNING,LOGGING,LOGGING"


def test_a_state_defender_does_not_name_is_asked_of_the_file_and_never_taken_for_dealt_with():
    code = _ps1(THREATS)

    assert 'default { return @("state $([int]$Id)", $null) }' in code
    assert "if ($null -eq $became[1]) {" in code and "$stands = ($there -eq 'yes') -or (-not [bool]$found.ActionSuccess)" in code
    assert "$stands = $stands -or [bool]$active[$id]" in code, "and a threat that is active now stands whatever its record says"


def test_a_command_line_a_finding_names_is_not_kept():
    asked = ["file:_C:\\Users\\anna\\Downloads\\invoice.rar", "containerfile:_C:\\Users\\anna\\x.rar->inner.com",
             "CmdLine:_C:\\Program Files\\Git\\bin\\bash.exe -c mysql -pHunter2 && echo SECRET123\nnext line", "webfile:_https://203.0.113.9/get.php?token=SECRET123|pid:1"]
    said = json.loads(_powershell("function Get-Clean($Text) { return (([string]$Text) -replace '[|\\r\\n\\t]', ' ').Trim() }\n"
                                  + _functions(THREATS, "function Get-Place(", "function Get-Grade(")
                                  + "\n$asked = [Console]::In.ReadToEnd() | ConvertFrom-Json\nConvertTo-Json -Compress @($asked | ForEach-Object { $p = Get-Place $_; , @($p[0], $p[1], [string]$p[2]) })",
                                  json.dumps(asked)))

    assert said[0] == ["file", "C:\\Users\\anna\\Downloads\\invoice.rar", "C:\\Users\\anna\\Downloads\\invoice.rar"]
    assert said[1][2] == "C:\\Users\\anna\\x.rar", "the archive is the file that is asked whether it is still there"
    assert said[2][:2] == ["cmdline", "a command of C:\\Program Files\\Git\\bin\\bash.exe, not kept"] and said[3][1] == "https://203.0.113.9/get.php"
    assert not re.search(SECRETS, json.dumps(said))


def test_what_another_product_found_is_said_to_be_unread_and_a_host_with_none_says_so():
    code = _ps1(THREATS)

    assert """New-MetricRow "scanner:$name" 'not read' 'unreadable'""" in code and "New-MetricRow 'scanner:none' 'none found' 'scanner'" in code
    assert "New-MetricRow 'threat' 'unreadable' 'unreadable' (\"Defender's history is not read: \"" in code


def _clamav(tmp_path):
    logs, home = tmp_path / "logs", tmp_path / "home"
    logs.mkdir(), home.mkdir()
    (home / "still_here.bin").write_text("x", encoding="utf-8")
    (logs / "clamav.log").write_text("\n".join([
        "Mon Dec 28 10:00:00 2026 -> SelfCheck: Database status OK.",
        f"Tue Dec 29 13:27:11 2026 -> {home.as_posix()}/still_here.bin: Win.Trojan.Agent-1 FOUND",
        f"Tue Dec 29 13:27:12 2026 -> {home.as_posix()}/gone.bin: Unix.Malware.Mirai-7 FOUND",
        f"Tue Dec 01 08:00:00 2026 -> {home.as_posix()}/old.bin: Eicar-Signature FOUND",
        f"Tue Oct 06 08:00:00 2026 -> {home.as_posix()}/older.bin: Eicar-Signature FOUND", ""]), encoding="utf-8")
    return logs


def test_on_linux_a_finding_is_asked_of_the_file_itself(tmp_path):
    rows, _ = _linux(THREATS, CLAMAV_LOGS=_clamav(tmp_path).as_posix(), SCANNERS="clamav rkhunter", NOW=NOW)
    by = {_facts(row)["what"]: row for item, row in rows.items() if item.startswith("threat:")}

    assert {name: (row["status"], row["metric_value"]) for name, row in by.items()} == {
        "Win.Trojan.Agent-1": ("ERROR", "found, still there"), "Unix.Malware.Mirai-7": ("WARNING", "found, gone since"),
        "Eicar-Signature": ("LOGGING", "found, gone since")}, "the one of October is older than the days that are read"
    assert rows["scanner:rkhunter"]["metric_unit"] == "unreadable", "what it found is not read, and that is no 'none'"
    assert _facts(rows["threats"]) | {"account": ""} == {"still_standing": "1", "gone_and_recent": "1", "recent_seconds": "86400", "days_read": "30",
                                                         "read_from": "ClamAV", "not_read": "rkhunter", "account": ""}


def test_a_host_no_scanner_is_on_says_that_nothing_looks():
    rows, _ = _linux(THREATS, SCANNERS="")

    assert list(rows) == ["scanner:none", "threats"] and rows["threats"]["metric_value"] == "0"


# -- where a host calls out to ------------------------------------------------------------------------------------------ #
SS = """LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=900,fd=3))
LISTEN 0 244 0.0.0.0:5432 0.0.0.0:* users:(("postgres",pid=1200,fd=6))
ESTAB 0 0 192.0.2.115:22 192.0.2.93:51234 users:(("sshd",pid=4711,fd=4))
ESTAB 0 0 192.0.2.115:40122 203.0.113.57:9090 users:(("kworker-u8",pid=6660,fd=5))
ESTAB 0 0 192.0.2.115:40124 203.0.113.57:9090 users:(("kworker-u8",pid=6660,fd=6))
SYN-SENT 0 1 192.0.2.115:40200 198.51.100.133:443 users:(("apt",pid=700,fd=9))
ESTAB 0 0 192.0.2.115:51000 10.0.0.250:1433
ESTAB 0 0 192.0.2.115:51002 10.0.0.197:1433
ESTAB 0 0 127.0.0.1:40000 127.0.0.1:5432 users:(("psql",pid=1,fd=3))
ESTAB 0 0 192.0.2.115:41000 192.0.2.115:5433 users:(("python3",pid=77,fd=4))
ESTAB 0 0 [2001:db8::5]:50000 [2001:db8:ffff::1]:443 users:(("curl",pid=5,fd=3))"""


def test_a_connection_the_host_opened_is_a_row_and_those_it_took_or_made_to_itself_are_counted():
    rows, _ = _linux(CONNECTIONS, SS=SS)

    assert sorted(rows) == ["connections", "private:not read:1433", "public:apt:198.51.100.133:443", "public:curl:2001:db8:ffff::1:443",
                            "public:kworker-u8:203.0.113.57:9090"]
    assert rows["public:kworker-u8:203.0.113.57:9090"]["metric_value"] == "2" and rows["public:apt:198.51.100.133:443"]["status"] == "LOGGING", \
        "a call that is only being tried is one all the same"
    assert _facts(rows["private:not read:1433"]) | {"detail": ""} == {
        "kind": "private", "program": "not read", "to": "10.0.0.197 10.0.0.250", "port": "1433", "connections": "2", "hosts": "2", "watched": "no", "detail": ""}
    said = _facts(rows["connections"])
    assert (said["opened"], said["taken"], said["to_itself"], said["public_addresses"], said["watched"]) == ("6", "1", "2", "3", "none named")


def _containers(tmp_path):
    for name, lines in {
            "web": """LISTEN 0 128 0.0.0.0:8080 0.0.0.0:* users:(("python",pid=11,fd=3))
ESTAB 0 0 172.18.0.5:8080 172.18.0.1:51000 users:(("python",pid=11,fd=4))
ESTAB 0 0 172.18.0.5:41000 203.0.113.80:443 users:(("python",pid=11,fd=5))
ESTAB 0 0 172.18.0.5:41002 172.18.0.5:8080 users:(("python",pid=11,fd=6))""",
            "store": "ESTAB 0 0 172.18.0.6:22 10.0.0.9:1433 users:((\"psql\",pid=12,fd=3))"}.items():
        (tmp_path / name).write_text(lines + "\n", encoding="utf-8", newline="\n")
    return tmp_path.as_posix()


def test_what_a_container_calls_is_read_in_its_own_network_and_named_by_it(tmp_path):
    """The worker held a line to the internet from a container all day, and its page said that the host had opened nothing."""
    alone, _ = _linux(CONNECTIONS, SS=SS)
    rows, _ = _linux(CONNECTIONS, SS=SS, CONTAINER_SS=_containers(tmp_path), HOST_WATCHED_ADDRESSES="203.0.113.80")

    # The host listens on 22 and the container does not: its own port 22 is no listener's.
    assert set(rows) - set(alone) == {"public:python in container web:203.0.113.80:443", "private:psql in container store:1433"}
    assert set(alone) <= set(rows), "the host's own rows are the ones they were"
    seen = rows["public:python in container web:203.0.113.80:443"]
    assert seen["status"] == "WARNING" and _facts(seen)["program"] == "python in container web"
    before, said = _facts(alone["connections"]), _facts(rows["connections"])
    assert [int(said[name]) - int(before[name]) for name in ("opened", "taken", "to_itself")] == [2, 1, 1] and said["networks_of_containers"] == "2"


def test_on_linux_a_connection_that_has_just_ended_is_not_called_unread():
    rows, _ = _linux(CONNECTIONS, SS=SS + "\nTIME-WAIT 0 0 192.0.2.115:51004 10.0.0.250:1433")

    assert rows["private:a connection just ended:1433"]["metric_value"] == "1" and rows["private:not read:1433"]["metric_value"] == "2"


def test_containers_that_cannot_be_entered_are_said_and_are_no_nought():
    text = (COLLECTORS / "linux" / f"{CONNECTIONS}.sh").read_text(encoding="utf-8")

    assert len(re.findall(r'emit "containers" "unreadable" "unreadable"', text)) == 2, "no root or no nsenter, and one that did not let the read in"
    assert "lsns -n -t net" in text and "{{.Name}}" in text, "the networks are the kernel's; the engines are asked for names"


@pytest.mark.parametrize("watched, warned", [
    ("203.0.113.57", {"public:kworker-u8:203.0.113.57:9090"}),
    ("198.51.100.0/24, 10.0.0.197", {"public:apt:198.51.100.133:443", "private:not read:1433"}),
    ("2001:DB8:FFFF::1", {"public:curl:2001:db8:ffff::1:443"}),
    ("none", set()), ("203.0.113.58 203.0.114.0/24", set())])
def test_a_connection_to_an_address_the_estate_watches_is_the_warning(watched, warned):
    rows, _ = _linux(CONNECTIONS, SS=SS, HOST_WATCHED_ADDRESSES=watched)

    assert {item for item, row in rows.items() if row["status"] == "WARNING"} == warned
    assert _facts(rows["connections"])["watched_seen"] == str(len(warned))


def test_on_windows_a_listener_is_told_by_its_remote_end_and_a_watched_network_is_the_warning(tmp_path, monkeypatch):
    if POWERSHELL is None:
        pytest.skip("needs Windows PowerShell")
    fixture = tmp_path / "netstat.json"
    fixture.write_text(json.dumps({
        "netstat": ["Aktive Verbindungen", "  Proto  Lokale Adresse         Remoteadresse          Status           PID",
                    "  TCP    0.0.0.0:1433           0.0.0.0:0              ABHÖREN         2000", "  TCP    [::]:445               [::]:0                 ABHÖREN         4",
                    "  TCP    192.0.2.245:1433       192.0.2.20:51234       HERGESTELLT     2000", "  TCP    192.0.2.245:55012      203.0.113.57:9090      HERGESTELLT     6660",
                    "  TCP    192.0.2.245:55013      203.0.113.57:9090      SYN_GESENDET    6660", "  TCP    192.0.2.245:55100      10.0.0.3:445           HERGESTELLT     4",
                    "  TCP    192.0.2.245:55200      198.51.100.9:443       WARTEND         0", "  TCP    127.0.0.1:55300        127.0.0.1:1433         HERGESTELLT     900",
                    "  UDP    0.0.0.0:123            *:*                                    1100"],
        "services": [{"Name": "MSSQLSERVER", "ProcessId": 2000}, {"Name": "W32Time", "ProcessId": 1100}],
        "processes": [{"Name": "sqlservr.exe", "ProcessId": 2000}, {"Name": "RuntimeBroker.exe", "ProcessId": 6660}, {"Name": "ssms.exe", "ProcessId": 900}]}), encoding="utf-8")
    done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(COLLECTORS / "windows" / f"{CONNECTIONS}.ps1")],
                          capture_output=True, text=True, timeout=120, env={**os.environ, "CONNECTIONS_FIXTURE": str(fixture), "HOST_WATCHED_ADDRESSES": "203.0.113.0/24"})
    assert done.returncode == 0, done.stderr
    rows = {row["metric_item"]: row for row in json.loads(done.stdout)}

    assert sorted(rows) == ["connections", "private:System:445", "public:RuntimeBroker:203.0.113.57:9090", "public:a connection just ended:198.51.100.9:443"]
    assert (rows["public:RuntimeBroker:203.0.113.57:9090"]["status"], rows["public:RuntimeBroker:203.0.113.57:9090"]["metric_value"]) == ("WARNING", "2")
    said = _facts(rows["connections"])
    assert (said["opened"], said["taken"], said["to_itself"], said["watched_seen"]) == ("4", "1", "1", "1")


# -- what starts by itself ---------------------------------------------------------------------------------------------- #
UNITS = """Id=cron.service
UnitFileState=enabled
User=
FragmentPath=/usr/lib/systemd/system/cron.service
ExecStart={ path=/usr/sbin/cron ; argv[]=/usr/sbin/cron -f -P $EXTRA_OPTS ; ignore_errors=no ; start_time=[n/a] }

Id=app.service
UnitFileState=enabled
User=
FragmentPath=/etc/systemd/system/app.service
ExecStart={ path=/opt/app/server ; argv[]=/opt/app/server --token=SECRET123 ; ignore_errors=no ; start_time=[n/a] }

Id=web.service
UnitFileState=enabled
User=www-data
FragmentPath=/etc/systemd/system/web.service
ExecStart={ path=/usr/bin/python3 ; argv[]=/usr/bin/python3 /home/anna/job.py ; ignore_errors=no ; start_time=[n/a] }

Id=apt-daily.timer
UnitFileState=enabled
Unit=apt-daily.service
FragmentPath=/usr/lib/systemd/system/apt-daily.timer

Id=apt-daily.service
UnitFileState=static
User=
FragmentPath=/usr/lib/systemd/system/apt-daily.service
ExecStart={ path=/usr/lib/apt/apt.systemd.daily ; argv[]=/usr/lib/apt/apt.systemd.daily update ; ignore_errors=no ; start_time=[n/a] }"""
OWNERS = """/opt/backup root staff 775
/home/anna/bin/miner anna anna 755
/home/anna/bin anna anna 755
/home/anna/job.py anna anna 644
/home/anna anna anna 755
/etc/cron.daily/evil anna anna 755
/opt/app root root 757
/var/spool/cron/crontabs/anna anna crontab 600
/var/spool/cron/crontabs/root root crontab 600
/var/spool/cron/crontabs root crontab 1730
"""


def _host(tmp_path):
    root = tmp_path / "root"
    files = {
        "etc/crontab": "SHELL=/bin/sh\n# m h dom mon dow user command\n17 *\t* * *\troot\tcd / && run-parts --report /etc/cron.hourly\n"
                       "25 6\t* * *\troot\ttest -x /usr/sbin/anacron || { cd / && run-parts --report /etc/cron.daily; }\n",
        "etc/cron.d/backup": "0 2 * * * root /opt/backup/run.sh --password=Hunter2 /opt/backup/extra.py\n",
        "etc/cron.d/sysstat": "5-55/10 * * * * root command -v debian-sa1 > /dev/null && debian-sa1 1 1\n",
        "var/spool/cron/crontabs/anna": "@reboot /home/anna/bin/miner --pool x:3333 --pass Summer2026\n*/5 * * * * /usr/bin/python3 /home/anna/job.py\n",
        "var/spool/cron/crontabs/root": "0 3 * * * /usr/sbin/logrotate /etc/logrotate.conf\n",
        "etc/rc.local": "#!/bin/sh\n/opt/app/server --once\nexit 0\n", "etc/ld.so.preload": "/usr/local/lib/libhide.so\n"}
    for name in ("etc/cron.daily/logrotate", "etc/cron.daily/evil", "opt/backup/run.sh", "opt/backup/extra.py", "usr/sbin/cron", "usr/sbin/logrotate", "usr/bin/python3", "usr/bin/test",
                 "home/anna/bin/miner", "home/anna/job.py", "usr/local/lib/libhide.so", "opt/app/server", "usr/lib/apt/apt.systemd.daily"):
        files[name] = "#!/bin/sh\necho x\n"
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8", newline="\n")
    (root / "etc/rc.local").chmod(0o755)                # systemd runs it only where it is executable; Git Bash takes every script for that
    (tmp_path / "owners").write_text(OWNERS, encoding="utf-8", newline="\n")
    return {"UNITS": UNITS, "ROOT": root.as_posix(), "OWNERS": (tmp_path / "owners").as_posix()}


def test_on_linux_what_runs_as_root_and_another_account_can_replace_is_the_warning(tmp_path):
    rows, raw = _linux(AUTOSTART, **_host(tmp_path))
    graded = {item: (row["status"], _facts(row)["holder"]) for item, row in rows.items() if row["metric_unit"] == "autostart" and "(root's own places)" not in item}

    assert graded == {
        "unit:app.service": ("WARNING", "everybody"),                                 # its folder is open to everybody
        "cron:/etc/cron.d/backup:run.sh": ("WARNING", "the group staff"),            # a group that is not root's writes its folder
        "cron:/etc/cron.daily/evil": ("WARNING", "the owner anna"),                  # root runs a script that is anna's
        "unit:web.service": ("LOGGING", "the owner anna"),                           # it runs as www-data, not as root
        "cron:/var/spool/cron/crontabs/anna:miner": ("LOGGING", "the owner anna"),
        "cron:/var/spool/cron/crontabs/anna:python3": ("LOGGING", "the owner anna"),
        # Root's own crontab: the folder of the crontabs lets a group add a file and, by its sticky bit, nobody replace another's.
        "cron:/var/spool/cron/crontabs/root:logrotate": ("LOGGING", ""),
        "boot:/etc/rc.local": ("LOGGING", ""), "boot:preload:/usr/local/lib/libhide.so": ("LOGGING", "")}
    assert {item: row["metric_value"].split(",")[0] for item, row in rows.items() if "(root's own places)" in item} == {
        "unit:(root's own places)": "1 entry", "timer:(root's own places)": "1 entry", "cron:(root's own places)": "4 entries"}
    assert rows["sections"]["metric_value"] == "unit|timer|cron|boot" and _facts(rows["autostart"])["warnings"] == "3"
    assert not re.search(SECRETS + "|3333", raw), "of a line only its program is kept"


def test_only_a_program_that_carries_another_has_the_files_of_its_line_looked_at(tmp_path):
    rows, _ = _linux(AUTOSTART, **_host(tmp_path))

    assert rows["cron:/etc/cron.d/backup:run.sh"]["metric_value"] == "/opt/backup/run.sh", "what a program is given is its own business"
    assert rows["unit:web.service"]["metric_value"] == "/usr/bin/python3 > /home/anna/job.py", "an interpreter runs the file it is given"


def test_an_entry_that_comes_among_roots_own_is_another_value_of_their_row(tmp_path):
    host = _host(tmp_path)
    before, _ = _linux(AUTOSTART, **host)
    (Path(host["ROOT"]) / "etc/cron.daily/zz-new").write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
    after, _ = _linux(AUTOSTART, **host)

    def read(rows):
        return {"collected_at": "x", "items": {item: {"metric_value": row["metric_value"], "metric_unit": row["metric_unit"], "result_id": 1} for item, row in rows.items()}}

    assert [(change["kind"], change["item"]) for change in inventory_change.changes(read(before), read(after))] == [("changed", "cron:(root's own places)")]
    assert "/etc/cron.daily/zz-new" in _facts(after["cron:(root's own places)"])["names"]


MAIN = "$script:rows = @(); $script:own = @{};"


def _windows_entries(calls):
    """The collector's own functions, asked for entries that are made up: no service, task or key of this machine is read."""
    text = _text(AUTOSTART)
    start = text.index(MAIN)
    state = text[start:text.index("\n", text.index("$script:admins = @()", start))]
    script = (text[text.index("function New-MetricRow("):start] + state + "\n$script:homes = @{ 'c:\\users\\anna' = 'CORP\\anna' }\n" + calls
              + "\nConvertTo-Json -Compress @($script:rows | ForEach-Object { , @($_.metric_item, $_.metric_value, $_.status, $_.message) })\n'OWN=' + (($script:own.Keys | Sort-Object) -join ',')")
    out = _powershell(script).strip().splitlines()
    return {row[0]: row[1:] for row in json.loads(out[0])}, out[-1]


def test_a_service_that_cmd_starts_from_an_accounts_own_folder_is_the_warning():
    rows, own = _windows_entries(
        """function Get-Maker($Path) { 'Microsoft Corporation' }
Add-Entry 'service' 'ganam' 'service' 'cmd.exe /c cd /d "C:\\Users\\anna\\AppData\\Local\\Programs\\bauk" && start "" "C:\\Users\\anna\\AppData\\Local\\Programs\\bauk\\soilure.exe" --key=Hunter2' $true 'LocalSystem' 'with Windows'
Add-Entry 'service' 'Dhcp' 'service' 'C:\\Windows\\System32\\svchost.exe -k LocalServiceNetworkRestricted -p' $true 'NT Authority\\LocalService' 'with Windows' "$env:windir\\System32\\dhcpcore.dll"
Add-Entry 'run' 'CORP\\anna:Chat' 'run key' '"C:\\Users\\anna\\AppData\\Local\\Chat\\chat.exe" --hidden' $false 'CORP\\anna' 'at a sign-in'
Add-Entry 'service' 'odd' 'service' 'C:\\Windows\\System32\\<x>\\arguments.txt -k' $true 'LocalSystem' 'with Windows'""")
    value, status, message = rows["service:ganam"]
    said = dict(part.split("=", 1) for part in message.split(" | "))

    assert status == "WARNING" and value.lower().endswith("\\system32\\cmd.exe > c:\\users\\anna\\appdata\\local\\programs\\bauk\\soilure.exe")
    assert (said["through"], said["account"], said["for"], said["is_there"], said["owner"]) == ("cmd", "LocalSystem", "the whole machine", "no", "CORP\\anna")
    assert "lies in the profile of CORP\\anna" in said["detail"] and "Hunter2" not in json.dumps(rows), "of a command only its program and the files it names"
    assert rows["run:CORP\\anna:Chat"][1] == "LOGGING", "what starts for its own account from its own folder is its own"
    assert "service:Dhcp" not in rows and own == "OWN=service", "a service of the Windows folder is counted with the others"
    assert "service:odd" not in rows, "a path Windows would refuse is asked without an error, and the others went on"
    assert "catch { $script:total++ $script:rows += New-MetricRow \"${Section}:$Name\" 'not understood' 'autostart'" in _ps1(AUTOSTART), \
        "and one that cannot be understood at all is a row that says so"


@pytest.mark.parametrize("maker, own_row", [("Microsoft Corporation", False), ("Action1 Corporation", True), ("", True)])
def test_a_program_in_the_windows_folder_that_is_no_part_of_windows_is_a_row_of_its_own(maker, own_row):
    """A remote management agent installs itself under C:\\Windows, and 55 hosts counted it among Windows' own services."""
    rows, _ = _windows_entries(f"""function Get-Maker($Path) {{ '{maker}' }}
Add-Entry 'service' 'Agent' 'service' 'C:\\Windows\\Agent\\agent.exe' $true 'LocalSystem' 'with Windows'""")

    assert ("service:Agent" in rows) == own_row
    if own_row:
        assert rows["service:Agent"][1] == "LOGGING" and f"made by {maker or 'nobody it names'}" in rows["service:Agent"][2]


def _own_services(services, installed):
    """The row of Windows' own services, of services and an installation that are made up."""
    listed = ", ".join("@{ Name = '%s'; PathName = 'C:\\Windows\\System32\\%s.exe'; StartName = 'LocalSystem' }" % (name, name.split("_")[0]) for name in services)
    kept = "; ".join("'%s' = @{ Type = %d; Start = %d; Command = 'C:\\Windows\\System32\\%s.exe' }" % (name, kind, start, name.split("_")[0])
                     for name, (kind, start) in installed.items())
    rows, _ = _windows_entries("function Get-Maker($Path) { 'Microsoft Corporation' }\n" + f"Add-Services @({listed}) @{{ {kept} }}\n$script:rows = @($script:own['service'] | ForEach-Object {{ New-MetricRow $_[0] $_[1] 'autostart' '' }})")
    return {item: row[0].lower() for item, row in rows.items()}


def test_a_service_of_a_signed_in_account_is_one_entry_whoever_is_signed_in():
    """Every sign-in made copies under another name (cbdhsvc_168016), and each was a change of what starts by itself."""
    installed = {"Dhcp": (0x20, 2), "cbdhsvc": (0x60, 2), "PenService": (0x60, 3), "cbdhsvc_168016": (0xE0, 2), "cbdhsvc_141c1cd1": (0xE0, 2)}
    nobody = _own_services(["Dhcp"], {name: kept for name, kept in installed.items() if "_" not in name})

    assert set(nobody) == {"Dhcp", "cbdhsvc"}, "the pattern starts by itself with nobody signed in; one that is on demand does not"
    assert _own_services(["Dhcp", "cbdhsvc_168016", "cbdhsvc_141c1cd1"], installed) == nobody


def test_what_a_wrapper_starts_is_asked_for_and_the_wrapper_too():
    """Eight services of one host were nssm.exe; everybody could rewrite the run.bat that one of them ran as an administrator, and the page did not say so."""
    code = _ps1(AUTOSTART)
    behind = code[code.index("function Get-Behind("):code.index("function Get-Asked")]
    assert "@('nssm.exe', 'srvany.exe') -notcontains" in behind and "'Application'" in behind and "'AppDirectory'" in behind and "'AppParameters'" in behind
    assert "$script:carriers -contains (Get-Leaf $found[0]).ToLower()" in behind and "Select-Object -Skip 1" in behind, "the shell that only carries the file is not named in its place"
    assert "$files = @($full) + @($Behind)" in code and "-and -not @($Behind).Count) { 1 } else { 0 }" in code, "none of them is left out of who may replace it"
    assert "(Get-Behind $service.Name $service.PathName)" in code and "'service@2|" in code


@pytest.mark.parametrize("stated, named", [(None, ["BITS", "TrustedInstaller"]), ("BITS, wuauserv", ["BITS", "wuauserv"]), ("x' OR Name LIKE '%", ["OR", "Name", "LIKE"])])
def test_a_service_windows_switches_by_itself_is_asked_for_while_it_is_on_demand_too(stated, named, monkeypatch):
    """BITS is automatic while a transfer waits and on demand after it: 26 of 67 hosts told a change of nothing in half a day."""
    monkeypatch.delenv("HOST_SWITCHED_SERVICES", raising=False)
    if stated:
        monkeypatch.setenv("HOST_SWITCHED_SERVICES", stated)
    rows, _ = _windows_entries("$script:rows = @(New-MetricRow 'asked' (Get-Asked) 'x' '')")

    assert rows["asked"][0] == "StartMode='Auto'" + "".join(f" OR (StartMode='Manual' AND Name='{name}')" for name in named)


@pytest.mark.parametrize("machine, writers, whose, status, why", [
    (True, ["BUILTIN\\Users"], "", "WARNING", "can be replaced by BUILTIN\\Users"),
    (True, [], "CORP\\anna", "WARNING", "lies in the profile of CORP\\anna"),
    (True, [], "", "LOGGING", "only administrators can replace its program"),
    (False, ["CORP\\anna"], "CORP\\anna", "LOGGING", "it starts for the account it belongs to")])
def test_only_what_starts_for_the_whole_machine_is_graded(machine, writers, whose, status, why):
    said = _powershell(_functions(AUTOSTART, "function Get-Verdict(", "function Add-Entry(") +
                       f"\n$v = Get-Verdict ${'true' if machine else 'false'} @({', '.join(chr(39) + one + chr(39) for one in writers)}) '{whose}'; $v[0]; $v[1]").strip().splitlines()

    assert said[0] == status and why in said[1]


def test_adding_a_file_beside_a_program_replaces_nothing_and_is_no_warning():
    text = _text(AUTOSTART)
    start = text.index(MAIN)
    said = json.loads(_powershell(text[text.index("function New-MetricRow("):start] + text[start:text.index("\n", text.index("$script:admins = @()", start))] + r"""
function Test-There($Path) { return $true }
function Rule($Who, $Rights, $Flags = 0) { New-Object PSObject -Property @{ AccessControlType = 'Allow'; FileSystemRights = $Rights; PropagationFlags = $Flags; IdentityReference = $Who } }
$script:acls = @{
    'C:\DBA\Scripts\run.ps1' = @((Rule 'BUILTIN\Users' 0x1200A9)); 'C:\DBA\Scripts' = @((Rule 'BUILTIN\Users' 0x1200A9), (Rule 'BUILTIN\Users' 4), (Rule 'BUILTIN\Users' 2))
    'C:\JMIF\jsl.exe' = @((Rule 'NT AUTHORITY\Authenticated Users' 0x1301BF)); 'C:\JMIF' = @((Rule 'BUILTIN\Users' 0x1200A9))
    'C:\xampp\bin\httpd.exe' = @((Rule 'S-1-5-32-544' 0x1F01FF)); 'C:\xampp\bin' = @((Rule 'Everyone' 0x1F01FF))
    'C:\Program Files\App\app.exe' = @((Rule 'BUILTIN\Users' 0x1200A9)); 'C:\Program Files\App' = @((Rule 'BUILTIN\Users' 0x10000000 2), (Rule 'S-1-5-18' 0x1F01FF))
}
function Get-Acl { param($LiteralPath) New-Object PSObject -Property @{ Access = $script:acls[$LiteralPath] } }
$out = @{}
foreach ($path in 'C:\DBA\Scripts\run.ps1', 'C:\JMIF\jsl.exe', 'C:\xampp\bin\httpd.exe', 'C:\Program Files\App\app.exe') { $who = Get-Writers $path; $out[$path] = @{ replace = @($who.replace); beside = @($who.beside); grade = (Get-Verdict $true $who.replace '')[0] } }
ConvertTo-Json -Compress -Depth 4 $out"""))

    assert said["C:\\DBA\\Scripts\\run.ps1"] == {"replace": [], "beside": ["BUILTIN\\Users"], "grade": "LOGGING"}, "what Windows gives Users in a folder made under C:\\"
    assert said["C:\\JMIF\\jsl.exe"]["replace"] == ["NT AUTHORITY\\Authenticated Users"] and said["C:\\JMIF\\jsl.exe"]["grade"] == "WARNING"
    assert said["C:\\xampp\\bin\\httpd.exe"] == {"replace": ["Everyone"], "beside": [], "grade": "WARNING"}, "a file anybody may take out of its folder"
    assert said["C:\\Program Files\\App\\app.exe"] == {"replace": [], "beside": [], "grade": "LOGGING"}, "a right for what is made inside a folder is none on the folder"


def _shortcut(target, arguments=""):
    """A shortcut's bytes with its program in LinkInfo and nothing else, as another account's lies in its Startup folder."""
    base = target.encode("cp1252") + b"\0"
    info = struct.pack("<7I", 28 + len(base) + 1, 28, 1, 0, 28, 0, 28 + len(base)) + base + b"\0"
    head = struct.pack("<I16sI", 76, bytes.fromhex("0114020000000000c000000000000046"), 0x2 | 0x20 | 0x80)
    return head.ljust(76, b"\0") + info + struct.pack("<H", len(arguments)) + arguments.encode("utf-16-le")


def test_a_shortcut_of_another_account_is_told_with_the_program_its_own_file_names(tmp_path):
    """Windows, asked for it, answered the AppData of the account that read: a program of the Administrator's, looked for in dbabrain's folder."""
    link, broken = tmp_path / "Ground.lnk", tmp_path / "none.lnk"
    link.write_bytes(_shortcut(r"C:\Users\anna\AppData\Roaming\Ground.exe", "-q now"))
    broken.write_bytes(b"no shortcut")
    rows, _ = _windows_entries(f"$script:rows = @((New-MetricRow 'link' ((Read-Link '{link}') -join '>') 'x' ''), (New-MetricRow 'none' ((Read-Link '{broken}') -join '>') 'x' ''))")
    assert rows["link"][0] == r"C:\Users\anna\AppData\Roaming\Ground.exe>-q now" and rows["none"][0] == ">"


def test_a_variable_of_an_account_is_that_accounts_folder_and_unknown_it_is_not_asked():
    rows, _ = _windows_entries("""Add-Entry 'run' 'hers' 'run key' '"%APPDATA%\\x\\y.exe" -k' $false 'CORP\\anna' 'at a sign-in' $null 'C:\\Users\\anna'
Add-Entry 'run' 'machine' 'run key' '"%LocalAppData%\\x\\y.exe"' $true '' 'at a sign-in'
Add-Entry 'run' 'windows' 'run key' '"%ProgramData%\\x\\y.exe"' $true '' 'at a sign-in'""")
    assert rows["run:hers"][0].replace("\\\\", "\\") == r"C:\Users\anna\AppData\Roaming\x\y.exe" and "is_there=no " in rows["run:hers"][2] and "owner=CORP" in rows["run:hers"][2]
    assert rows["run:machine"][0].upper().startswith("%LOCALAPPDATA%") and "is_there=not asked" in rows["run:machine"][2], "whoever signs in has another one"
    assert rows["run:windows"][0].lower().startswith("c:") and "%" not in rows["run:windows"][0]
    code = _ps1(AUTOSTART)
    assert "$item.GetValue($value, '', 'DoNotExpandEnvironmentNames')" in code and "(Get-Home ([string]$as.UserId))" in code


def test_who_may_replace_a_program_is_judged_as_who_is_signed_in_is():
    def power(name):
        text = _text(name)
        return text[text.index("function Get-Sid("):].split("\n}\n")[0] + text[text.index("function Get-Power("):].split("\n}\n")[0]

    assert power(AUTOSTART) == power("036_security_host_sessions")
    code = _ps1(AUTOSTART)
    assert "if ([int]$rule.PropagationFlags -band 2) { continue }" in code, "a right for what is made inside a folder is none on the folder"
    assert "$Sid -eq 'S-1-5-18' -or $Sid -eq 'S-1-5-32-544' -or $Sid -eq 'S-1-3-0'" in code


@pytest.mark.parametrize("name", [THREATS, CONNECTIONS, AUTOSTART])
def test_no_file_reads_a_command_line_of_a_running_program_or_changes_the_host(name):
    code = _ps1(name)

    assert not re.search(r"CommandLine|Set-ItemProperty|Remove-Item|Stop-Process|Stop-Service|Set-Service|New-Service|sc\.exe|schtasks|Remove-MpThreat|Start-MpScan", code, re.I)
    shell = (COLLECTORS / "linux" / f"{name}.sh").read_text(encoding="utf-8")
    assert not re.search(r"\brm |\bkill\b|systemctl (stop|disable|enable|start|mask)|crontab -[re]|chmod|chown|/proc/\d*/?cmdline", shell)


# -- the catalogue and the files ---------------------------------------------------------------------------------------- #
def _catalogue(path):
    return {entry["metric_code"]: entry for entry in json.loads((ROOT / path).read_text(encoding="utf-8"))["metrics"] if entry["metric_code"] in CODES}


def test_each_metric_is_stated_alike_in_every_copy_for_both_systems():
    shipped = _catalogue("dbabrain/metrics/catalogue/metric_definitions.json")

    assert tuple(shipped) == CODES
    for copy in present_copies("data/metric_definitions.example.json", "data/metric_definitions.json"):
        assert _catalogue(copy) == shipped, copy
    for code in CODES[:3]:
        files = {variant["platform"]: variant["file"] for variant in shipped[code]["variants"]}
        assert set(files) == {"windows", "linux"}
        for file in files.values():
            assert (COLLECTORS.parent / file).is_file()
            ahead = ROOT / "assets" / "metrics" / file
            assert not ahead.exists() or ahead.read_bytes() == (COLLECTORS.parent / file).read_bytes(), "a copy a node is handed ahead of the package is the shipped one"
    assert shipped["SECURITY_HOST_CONNECTIONS"]["collector_env"] == {"HOST_WATCHED_ADDRESSES": "none"}, "nobody is watched until the estate names one"


def test_the_change_of_what_starts_by_itself_compares_the_rows_that_are_warnings_too():
    change = _catalogue("dbabrain/metrics/catalogue/metric_definitions.json")["SECURITY_HOST_AUTOSTART_CHANGE"]

    assert change["file"] == "store/inventory_change.py" and change["store_reads"]["metric_code"] == "SECURITY_HOST_AUTOSTART"
    assert set(change["store_reads"]["statuses"]) == {"OK", "LOGGING", "WARNING"}, "or an entry that became a warning would read as one that went"
    assert {change["collector_env"][f"CHANGE_{kind}_STATUS"] for kind in ("ADDED", "REMOVED", "CHANGED")} == {"LOGGING"}
