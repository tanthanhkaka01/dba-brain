"""Which ports a host listens on, on which addresses and held by what - not only whether the ports somebody named answer.

``OS_TCP_PORT_STATUS`` probes the ports a target is told of; a port nobody named was seen by nothing. ``SECURITY_HOST_LISTENERS`` lists
them all, on Linux, Windows and Windows 2003 over WMI, in one form.

What must hold, because each has cost another tool its reader's trust: a restart is no change (no process id in a row; a port the system
gave out by itself is named by its program); losing the right to see who holds a socket is no change either; a port bound to this host
alone is told from one the network can reach; and what was not read is said, never an empty list.
"""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from dbabrain.metrics.collectors.store.inventory_change import evaluate

COLLECTORS = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors" / "os"
LINUX = COLLECTORS / "linux" / "032_security_host_listeners.sh"
WINDOWS = COLLECTORS / "windows" / "032_security_host_listeners.ps1"
WMI = COLLECTORS / "windows_wmi" / "032_security_host_listeners.vbs"
BASH = shutil.which("bash")
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")

SS = """Netid State  Recv-Q Send-Q Local Address:Port  Peer Address:PortProcess
udp   UNCONN 0      0      127.0.0.53%lo:53         0.0.0.0:*    users:(("systemd-resolve",pid=600,fd=13))
udp   UNCONN 0      0            0.0.0.0:41234      0.0.0.0:*    users:(("chronyd",pid=700,fd=5))
tcp   LISTEN 0      128          0.0.0.0:22         0.0.0.0:*    users:(("sshd",pid=800,fd=3),("systemd",pid=1,fd=90))
tcp   LISTEN 0      128             [::]:22            [::]:*    users:(("sshd",pid=800,fd=4))
tcp   LISTEN 0      4096       127.0.0.1:6010       0.0.0.0:*    users:(("sshd",pid=900,fd=7))
tcp   LISTEN 0      4096      192.0.2.10:5432       0.0.0.0:*    users:(("postgres",pid=950,fd=7))
tcp   LISTEN 0      4096         0.0.0.0:40001      0.0.0.0:*    users:(("rpc.statd",pid=990,fd=7))
tcp   LISTEN 0      4096         0.0.0.0:40555      0.0.0.0:*    users:(("rpc.statd",pid=990,fd=8))"""
NO_ROOT = re.sub(r"\s+users:.*", "", SS)
DOCKER = """store|0.0.0.0:5433->5432/tcp, [::]:5433->5432/tcp
app|127.0.0.1:9000->9000/tcp, 8080/tcp
quiet|"""


@functools.lru_cache(maxsize=None)
def _linux(ss=SS, docker=DOCKER, port_range="32768 60999", **firewall):
    if BASH is None:
        pytest.skip("needs bash")
    done = subprocess.run([BASH, LINUX.as_posix()], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "SS_OUTPUT": ss, "DOCKER_OUTPUT": docker, "PORT_RANGE": port_range, **firewall})
    assert done.returncode == 0, done.stderr
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


def _let_in(rows):
    return {item: said.group(1) for item, row in rows.items() if (said := re.search(r", let_in=([^,]*)", row["message"]))}


def _values(rows, section):
    return {item: row["metric_value"] for item, row in rows.items() if item.startswith(section + ":")}


# -- Linux --------------------------------------------------------------------------------------------------------- #
def test_a_port_says_whether_the_network_can_reach_it_or_this_host_alone():
    assert _values(_linux(), "listen") == {"listen:udp:53": "loopback", "listen:tcp:22": "any", "listen:tcp:6010": "loopback", "listen:tcp:5432": "address"}


def test_a_row_says_the_port_the_program_and_the_addresses_and_no_process_id():
    rows = _linux(UFW_OUTPUT=UFW)
    assert rows["listen:tcp:22"]["message"] == "protocol=tcp, port=22, scope=any, let_in=every address, program=sshd systemd, addresses=0.0.0.0 ::"
    assert not any("pid" in row["message"] or "800" in row["message"] for row in rows.values())


def test_ports_the_system_gave_out_are_one_row_a_program_and_reach():
    """SQL Server's own door for administrators, on this host alone, stood in one row with a port on every address, as "any"."""
    rows = _linux()
    assert _values(rows, "dynamic") == {"dynamic:tcp:rpc.statd:any": "any"} and "port=40001 40555" in rows["dynamic:tcp:rpc.statd:any"]["message"]
    both = _linux(SS + '\ntcp   LISTEN 0 5 127.0.0.1:40777 0.0.0.0:* users:(("rpc.statd",pid=990,fd=9))')
    assert _values(both, "dynamic") == {"dynamic:tcp:rpc.statd:any": "any", "dynamic:tcp:rpc.statd:loopback": "loopback"}
    assert "dynamic@2" in rows["sections"]["metric_value"].split("|"), "listed another way than before 2.11: a baseline, not news"


def test_a_restart_changes_no_item_and_no_value():
    after = SS.replace("40001", "51002").replace("40555", "33333").replace("pid=800", "pid=4242").replace("pid=990", "pid=5151")
    compared = lambda rows: {item: row["metric_value"] for item, row in rows.items() if row["metric_unit"] != "summary"}
    assert compared(_linux()) == compared(_linux(after))


def test_a_port_docker_publishes_is_a_row_with_its_container_and_one_it_does_not_is_none():
    published = {item: row for item, row in _linux().items() if item.startswith("published:")}
    assert {item: row["metric_value"] for item, row in published.items()} == {"published:tcp:5433": "any, store", "published:tcp:9000": "loopback, app"}
    assert "container_port=5432" in published["published:tcp:5433"]["message"]


def test_without_root_the_ports_stay_and_the_programs_are_said_to_be_unread():
    rows = _linux(NO_ROOT)
    assert _values(rows, "listen") == _values(_linux(), "listen") and _values(rows, "owner") == {}
    assert rows["owner"]["metric_unit"] == "unreadable" and "program=not read" in rows["listen:tcp:22"]["message"]
    assert rows["dynamic"]["metric_unit"] == "unreadable" and "40001 40555" in rows["dynamic"]["message"]


def test_every_row_is_an_inventory_and_the_count_is_a_summary():
    rows = _linux()
    assert {row["status"] for row in rows.values()} == {"LOGGING"}
    assert rows["listeners"]["metric_unit"] == "summary" and "udp_client_sockets_not_listed=1" in rows["listeners"]["message"]


def test_a_port_a_container_publishes_is_counted_once_though_two_rows_name_it():
    """The page said eleven ports on every address over a table of six: Docker's proxy listens on each one it publishes."""
    proxy = SS + '\ntcp   LISTEN 0 4096 0.0.0.0:5433 0.0.0.0:* users:(("docker-proxy",pid=70,fd=7))'
    rows = _linux(proxy, UFW_OUTPUT=UFW)
    assert {"listen:tcp:5433", "published:tcp:5433"} <= set(rows)
    said = dict(part.split("=", 1) for part in rows["listeners"]["message"].split(", "))
    ports = {item.split(":", 1)[1] for item in rows if item.split(":")[0] in ("listen", "dynamic", "published")}
    assert rows["listeners"]["metric_value"] == str(len(ports)) and said["on_every_address"] == "3", "22, 5433 and the two of rpc.statd in one row"
    assert said["let_in_from_every_address"] == "2", "22 by its rule and 5433 beside the firewall"


# -- who the firewall lets in ---------------------------------------------------------------------------------------- #
UFW = """Status: active
Default: deny (incoming), allow (outgoing), deny (routed)

To                         Action      From
--                         ------      ----
22/tcp (OpenSSH)           ALLOW IN    Anywhere
5432/tcp                   ALLOW IN    192.0.2.0/24               # the apps, and theirs
5432/tcp                   ALLOW IN    198.51.100.7
22/tcp (OpenSSH (v6))      ALLOW IN    Anywhere (v6)"""
FIREWALLD = """public (active)
  target: default
  interfaces: eth0
  sources:
  services: ssh
  ports: 40000-40100/tcp
service ssh
  ports: 22/tcp"""
IPTABLES = """-P INPUT DROP
-A INPUT -i lo -j ACCEPT
-A INPUT -m state --state RELATED,ESTABLISHED -j ACCEPT
-A INPUT -p tcp -m tcp --dport 22 -j ACCEPT
-A INPUT -s 192.0.2.0/24 -p tcp -m multiport --dports 5432,5433 -m comment --comment "the apps -j DROP" -j ACCEPT
-A INPUT -p tcp -m tcp --dport 40555 -j some_chain"""


def test_the_words_of_each_linux_firewall_say_who_may_reach_a_port():
    said = _let_in(_linux(UFW_OUTPUT=UFW))
    assert (said["listen:tcp:22"], said["listen:tcp:5432"]) == ("every address", "from 192.0.2.0/24 198.51.100.7")
    assert said["dynamic:tcp:rpc.statd:any"] == "nobody: no rule" and said["listen:tcp:6010"] == "this host alone"
    said = _let_in(_linux(FIREWALLD_OUTPUT=FIREWALLD))
    assert (said["listen:tcp:22"], said["listen:tcp:5432"]) == ("every address", "nobody: no rule")
    assert said["dynamic:tcp:rpc.statd:any"] == "40001: every address; 40555: nobody: no rule", "two ports let in differently are each said"


def test_a_rule_that_is_not_understood_whole_is_never_told_as_open():
    said = _let_in(_linux(IPTABLES_OUTPUT=IPTABLES))
    assert (said["listen:tcp:22"], said["listen:tcp:5432"]) == ("every address", "from 192.0.2.0/24")
    assert said["dynamic:tcp:rpc.statd:any"] == "40001: nobody: no rule; 40555: not sure: a rule of iptables is not understood"


def test_what_docker_publishes_passes_beside_the_firewall_and_without_root_nothing_is_said():
    assert _let_in(_linux(UFW_OUTPUT=UFW))["published:tcp:5433"] == "every address: Docker opens it beside the firewall"
    own = "-N DOCKER-USER\n-A DOCKER-USER -s 192.0.2.0/24 -j ACCEPT"
    assert _let_in(_linux(UFW_OUTPUT=UFW, DOCKER_USER_OUTPUT=own))["published:tcp:5433"] == "not sure: the chain DOCKER-USER has rules of its own"
    assert _let_in(_linux(IPTABLES_OUTPUT="-P INPUT ACCEPT"))["listen:tcp:22"] == "every address: the firewall is off"
    if os.name == "nt":  # no root and no sudo here
        assert set(_let_in(_linux()).values()) == {"not read", "this host alone"}


# -- what a change of it is told as ---------------------------------------------------------------------------------- #
LOUD = {"CHANGE_ADDED_STATUS": "LOGGING", "CHANGE_REMOVED_STATUS": "LOGGING", "CHANGE_CHANGED_STATUS": "LOGGING"}


def _changes(before, after):
    reads = [{"collected_at": at, "items": {item: {"metric_value": row["metric_value"], "metric_unit": row["metric_unit"], "result_id": n} for n, (item, row) in enumerate(rows.items())}}
             for at, rows in (("2026-12-25T10:00:00Z", after), ("2026-12-25T09:00:00Z", before))]
    rows = evaluate({"metric_code": "SECURITY_HOST_LISTENERS", "as_of": "2026-12-25T10:00:05Z", "state": "ok", "reads": reads}, LOUD)
    return [row["metric_item"] for row in rows if row["metric_unit"] == "change"]


def test_a_new_port_is_a_change_and_losing_the_right_to_see_programs_is_none():
    opened = SS + '\ntcp   LISTEN 0 5 0.0.0.0:4444 0.0.0.0:* users:(("nc",pid=1,fd=3))'
    assert _changes(_linux(), _linux(opened)) == ["change:added:listen:tcp:4444", "change:added:owner:tcp:4444"]
    assert _changes(_linux(), _linux(NO_ROOT)) == []


def test_a_port_opened_from_this_host_to_every_address_is_a_change():
    assert _changes(_linux(), _linux(SS.replace("127.0.0.1:6010", "0.0.0.0:6010"))) == ["change:changed:listen:tcp:6010"]


# -- Windows ------------------------------------------------------------------------------------------------------------- #
NETSTAT = """
Aktive Verbindungen

  Proto  Lokale Adresse         Remoteadresse          Status           PID
  TCP    0.0.0.0:135            0.0.0.0:0              ABHOEREN         900
  TCP    0.0.0.0:1433           0.0.0.0:0              ABHOEREN         2000
  TCP    [::]:1433              [::]:0                 ABHOEREN         2000
  TCP    127.0.0.1:6789         0.0.0.0:0              ABHOEREN         3000
  TCP    192.0.2.5:139          0.0.0.0:0              ABHOEREN         4
  TCP    192.0.2.5:1433         192.0.2.9:51000        HERGESTELLT      2000
  TCP    0.0.0.0:49664          0.0.0.0:0              ABHOEREN         700
  UDP    0.0.0.0:123            *:*                                     950
  UDP    [fe80::1%5]:546        *:*                                     950
  UDP    0.0.0.0:60123          *:*                                     3000
""".splitlines()
FIXTURE = {"netstat": NETSTAT, "range": ["Startport        : 49152", "Anzahl von Ports : 16384"],
           "services": [{"Name": "RpcSs", "ProcessId": 900}, {"Name": "RpcEptMapper", "ProcessId": 900}, {"Name": "MSSQLSERVER", "ProcessId": 2000}, {"Name": "W32Time", "ProcessId": 950}],
           "processes": [{"Name": "svchost.exe", "ProcessId": 900}, {"Name": "sqlservr.exe", "ProcessId": 2000}, {"Name": "agent.exe", "ProcessId": 3000},
                         {"Name": "lsass.exe", "ProcessId": 700}, {"Name": "svchost.exe", "ProcessId": 950}]}


def _windows(tmp_path, **over):
    if POWERSHELL is None:
        pytest.skip("needs PowerShell")
    path = tmp_path / "fixture.json"
    path.write_text(json.dumps({**FIXTURE, **over}), encoding="utf-8")
    done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(WINDOWS)], capture_output=True, text=True, timeout=60,
                          env={**os.environ, **({} if os.name == "nt" else {"SystemRoot": r"C:\Windows"}), "LISTENERS_FIXTURE": str(path)})     # PowerShell on Linux has none
    assert done.returncode == 0, done.stderr
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


def test_windows_is_read_whatever_its_language_and_an_open_connection_is_no_listener(tmp_path):
    rows = _windows(tmp_path)
    assert _values(rows, "listen") == {"listen:tcp:135": "any", "listen:tcp:139": "address", "listen:tcp:1433": "any", "listen:tcp:6789": "loopback",
                                       "listen:udp:123": "any", "listen:udp:546": "address"}
    assert _values(rows, "dynamic") == {"dynamic:tcp:lsass:any": "any"}


def test_a_runtimes_port_says_which_service_started_it(tmp_path):
    """Five ports of one host were "python" and two "node", and not which."""
    chain = [{"Name": "javaw.exe", "ProcessId": 44, "ParentProcessId": 900, "ExecutablePath": r"D:\jdk\bin\javaw.exe"}, {"Name": "nssm.exe", "ProcessId": 40}, {"Name": "cmd.exe", "ProcessId": 41, "ParentProcessId": 40}, {"Name": "python.exe", "ProcessId": 42, "ParentProcessId": 41},
             {"Name": "node.exe", "ProcessId": 43, "ParentProcessId": 9999, "ExecutablePath": r"D:\app\node.exe"}]
    rows = _windows(tmp_path, processes=[*FIXTURE["processes"], *chain], services=[*FIXTURE["services"], {"Name": "OrdersApi", "ProcessId": 40}],
                    netstat=[*NETSTAT, "  TCP    0.0.0.0:8000           0.0.0.0:0              ABHOEREN        42", "  TCP    0.0.0.0:3000           0.0.0.0:0              ABHOEREN        43",
                             "  TCP    0.0.0.0:8099           0.0.0.0:0              ABHOEREN        44"])
    assert "program=javaw in D:\\jdk\\bin," in rows["listen:tcp:8099"]["message"], "what is opened at the desktop hangs under services Windows keeps in one process"
    assert "program=python of the service OrdersApi," in rows["listen:tcp:8000"]["message"] and "program=node in D:\\app," in rows["listen:tcp:3000"]["message"]
    assert rows["owner:tcp:8000"]["metric_value"] == "python", "what a change is told of stays the program"
    assert "CommandLine" not in WINDOWS.read_text(encoding="utf-8"), "it can hold a password"


SVCHOST, SQL = r"C:\Windows\system32\svchost.exe", r"C:\Program Files\MSSQL\sqlservr.exe"
RULES = {
    "SQL-In": f"v2.30|Action=Allow|Active=TRUE|Dir=In|Protocol=6|LPort=1433|RA4=192.0.2.0/255.255.255.0|RA42=LocalSubnet|App={SQL}|Name=SQL, for the apps|",
    "Epmap": "v2.30|Action=Allow|Active=TRUE|Dir=In|Protocol=6|LPort=RPC-EPMap|App=%SystemRoot%\\system32\\svchost.exe|Svc=RpcSs|Name=@x.dll,-1|",
    "Https": "v2.30|Action=Allow|Active=TRUE|Dir=In|Protocol=6|LPort2_10=IPHTTPSIn|App=System|Name=IPHTTPS|",
    "Cortana": "v2.30|Action=Allow|Active=TRUE|Dir=In|Profile=Domain|LUOwn=S-1-5-21-1|AppPkgId=S-1-15-2-1|Name=Cortana|",
    "Off": "v2.30|Action=Allow|Active=FALSE|Dir=In|Protocol=6|Name=everything, switched off|",
    "Home": "v2.30|Action=Allow|Active=TRUE|Dir=In|Protocol=6|Profile=Private|Name=on another network|",
    "Out": "v2.30|Action=Allow|Active=TRUE|Dir=Out|Protocol=6|Name=what goes out|",
}
DOMAIN = {"name": "Domain", "on": True, "blocks": True, "shut": False, "own_rules": True}


def _rules(tmp_path, more=None, network=None, source="host"):
    given = {"networks": [{**DOMAIN, **(network or {})}], "rules": [{"from": source, "name": n, "text": t} for n, t in {**RULES, **(more or {})}.items()]}
    processes = [{**one, "ExecutablePath": {900: SVCHOST, 2000: SQL}.get(one["ProcessId"])} for one in FIXTURE["processes"]]
    return _let_in(_windows(tmp_path, firewall=given, processes=processes))


def test_a_windows_port_says_who_the_rules_in_force_let_in(tmp_path):
    said = _rules(tmp_path)
    assert said["listen:tcp:1433"] == "from 192.0.2.0/255.255.255.0 LocalSubnet" and said["listen:tcp:135"] == "every address"
    assert said["listen:tcp:139"] == "nobody: no rule", "neither an app package's rule, one switched off, one of another network, nor one for port 443"
    assert said["listen:tcp:6789"] == "this host alone"
    blocked = _rules(tmp_path, {"No": "v2.30|Action=Block|Active=TRUE|Dir=In|Protocol=6|LPort=1433|Name=no|"})
    assert blocked["listen:tcp:1433"] == "nobody: a rule blocks it", "a block counts before what lets in"


def test_a_windows_rule_with_a_condition_nobody_here_knows_is_said_to_be_unsure(tmp_path):
    said = _rules(tmp_path, {"Odd": "v2.30|Action=Allow|Active=TRUE|Dir=In|Protocol=6|LPort=139|IFType=Wireless|Name=over the air|"})
    assert said["listen:tcp:139"] == "not sure: rule 'over the air'"


def test_a_firewall_that_is_off_or_a_policy_that_leaves_the_hosts_rules_out_is_said(tmp_path):
    assert _rules(tmp_path, network={"on": False})["listen:tcp:139"] == "every address: the firewall is off"
    assert _rules(tmp_path, network={"own_rules": False})["listen:tcp:1433"] == "nobody: no rule"
    assert _rules(tmp_path, network={"own_rules": False}, source="policy")["listen:tcp:1433"].startswith("from 192.0.2.0")
    assert set(_let_in(_windows(tmp_path, firewall={"networks": [], "rules": []})).values()) == {"not read", "this host alone"}


def test_the_two_windows_collectors_read_the_firewall_with_one_text():
    """Ports and defences are read by two scripts that share no file on a host."""
    ports, defences = (re.search(r"# >>> what the firewall lets in\n.*# <<< what the firewall lets in\n", (COLLECTORS / "windows" / name).read_text(encoding="utf-8"), re.S).group(0)
                       for name in ("032_security_host_listeners.ps1", "035_security_host_defences.ps1"))
    assert ports == defences


def test_a_windows_port_is_held_by_its_service_a_shared_process_by_its_name_and_the_kernel_by_system(tmp_path):
    held = _values(_windows(tmp_path), "owner")
    assert (held["owner:tcp:1433"], held["owner:tcp:135"], held["owner:tcp:139"], held["owner:tcp:6789"]) == ("MSSQLSERVER", "svchost", "System", "agent")
    assert "services=RpcEptMapper RpcSs" in _windows(tmp_path)["listen:tcp:135"]["message"]


def test_a_netstat_that_was_not_understood_is_no_empty_list(tmp_path):
    rows = _windows(tmp_path, netstat=["nothing here"])
    assert list(rows) == ["listen"] and rows["listen"]["metric_unit"] == "unreadable" and rows["listen"]["status"] == "LOGGING"


def test_windows_2003_reads_the_same_command_in_the_same_words():
    """cscript runs the file on Windows alone, so its words are held here; the two were compared on one host when it was written."""
    text = WMI.read_text(encoding="ascii")
    for said in ('"listen:" & proto', '"dynamic:" & proto', '"owner:" & bits(1)', '"unreadable", "unreadable", "LOGGING"', "netstat.exe", '"0.0.0.0:0"', "MaxUserPort"):
        assert said in text, said
    for fact in ("protocol=", ", port=", ", scope=", ", program=", ", addresses=", ", services=", "on_every_address=", "udp_client_sockets_not_listed=", ", let_in=", "listen|dynamic@2|owner"):
        assert fact in text and fact in WINDOWS.read_text(encoding="utf-8"), fact


@pytest.mark.skipif(sys.platform != "win32", reason="cscript is Windows' own")
def test_the_windows_2003_file_runs_and_finds_a_port_this_test_opens():
    import socket
    with socket.socket() as door:
        for port in range(20123, 20200):
            try:
                door.bind(("127.0.0.1", port))
                break
            except OSError:
                continue
        door.listen()
        done = subprocess.run(["cscript.exe", "//nologo", str(WMI)], capture_output=True, text=True, timeout=60)
    rows = {row["metric_item"]: row for row in json.loads(done.stdout)}
    assert rows[f"listen:tcp:{port}"]["metric_value"] == "loopback"
