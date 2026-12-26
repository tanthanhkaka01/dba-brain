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
def _linux(ss=SS, docker=DOCKER, port_range="32768 60999"):
    if BASH is None:
        pytest.skip("needs bash")
    done = subprocess.run([BASH, LINUX.as_posix()], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "SS_OUTPUT": ss, "DOCKER_OUTPUT": docker, "PORT_RANGE": port_range})
    assert done.returncode == 0, done.stderr
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


def _values(rows, section):
    return {item: row["metric_value"] for item, row in rows.items() if item.startswith(section + ":")}


# -- Linux --------------------------------------------------------------------------------------------------------- #
def test_a_port_says_whether_the_network_can_reach_it_or_this_host_alone():
    assert _values(_linux(), "listen") == {"listen:udp:53": "loopback", "listen:tcp:22": "any", "listen:tcp:6010": "loopback", "listen:tcp:5432": "address"}


def test_a_row_says_the_port_the_program_and_the_addresses_and_no_process_id():
    rows = _linux()
    assert rows["listen:tcp:22"]["message"] == "protocol=tcp, port=22, scope=any, program=sshd systemd, addresses=0.0.0.0 ::"
    assert not any("pid" in row["message"] or "800" in row["message"] for row in rows.values())


def test_ports_the_system_gave_out_are_one_row_a_program():
    rows = _linux()
    assert _values(rows, "dynamic") == {"dynamic:tcp:rpc.statd": "any"} and "port=40001 40555" in rows["dynamic:tcp:rpc.statd"]["message"]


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
                          env={**os.environ, "LISTENERS_FIXTURE": str(path)})
    assert done.returncode == 0, done.stderr
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


def test_windows_is_read_whatever_its_language_and_an_open_connection_is_no_listener(tmp_path):
    rows = _windows(tmp_path)
    assert _values(rows, "listen") == {"listen:tcp:135": "any", "listen:tcp:139": "address", "listen:tcp:1433": "any", "listen:tcp:6789": "loopback",
                                       "listen:udp:123": "any", "listen:udp:546": "address"}
    assert _values(rows, "dynamic") == {"dynamic:tcp:lsass": "any"}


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
    for fact in ("protocol=", ", port=", ", scope=", ", program=", ", addresses=", ", services=", "on_every_address=", "udp_client_sockets_not_listed="):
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
