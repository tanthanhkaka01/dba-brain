"""A Linux host is graded by what its signals say, not by counts since boot or a share that is normal.

The operator, 2026-12-11: do all of the 2.1.0 OS audit (audits/20261211_audit_metrics_os_linux_gap.md).
It found Linux collectors that read the wrong thing: an unreadable journal read as "0 events, OK", a
count of error lines graded with no regard for what they said, interface errors counted since boot,
SQL Server's memory share graded as if it were a leak, THP warned where Microsoft's own profile sets
it, a stale NFS mount costing every disk row, and none of failed systemd units, fstab mounts that did
not come up, or a container killed for memory. Each test below runs the shipped script under bash
against a fake /proc, /sys or /etc and fake commands on PATH, so every figure is worked out by hand.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors"
LINUX = COLLECTORS / "os" / "linux"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8", newline="\n")
    return root


def _fake(tmp_path: Path, name: str, body: str) -> None:
    fake = tmp_path / "bin" / name
    fake.parent.mkdir(parents=True, exist_ok=True)
    fake.write_bytes(("#!/bin/bash\n" + body).encode("utf-8"))
    fake.chmod(0o755)


def _run(tmp_path: Path, script: Path, **env: str) -> dict[str, dict]:
    work = tmp_path / "cwd"
    work.mkdir(exist_ok=True)
    # The engine's facts come from the test alone, never from the shell that runs it.
    inherited = {k: v for k, v in os.environ.items() if not k.startswith(("DBABRAIN_DB_", "OS_"))}
    environment = {**inherited, "OS_SAMPLE_SECONDS": "0", **env,
                   "PATH": str(tmp_path / "bin") + os.pathsep + os.environ.get("PATH", "")}
    # Through a file: a script passed as an argument would go through the Windows argv rules first.
    done = subprocess.run([BASH, script.as_posix()], capture_output=True, env=environment, cwd=work, timeout=60)
    assert done.returncode == 0, done.stderr
    return {row["metric_item"]: row for row in json.loads(done.stdout.decode("utf-8"))}


# --------------------------------------------------------------------------- #
# OS_EVENTLOG_CRITICAL: graded by what the kernel said
# --------------------------------------------------------------------------- #
def _journal(tmp_path: Path, *, boot: str, kernel: str, errors: str = "") -> None:
    # `-k -b -n 1` is the readability check, `-k -p 4` the signal window, `-p 3` the error count;
    # %b turns the \n json.dumps wrote back into the newlines journalctl prints.
    _fake(tmp_path, "journalctl", f"""args="$*"
case "$args" in
  *"-k -b -n 1"*) printf '%b' {json.dumps(boot)} ;;
  *"-k -p 4"*) printf '%b' {json.dumps(kernel)} ;;
  *) printf '%b' {json.dumps(errors)} ;;
esac
""")


def test_a_journal_the_login_cannot_read_is_said_to_be_not_read_and_never_counted_as_no_event(tmp_path):
    _journal(tmp_path, boot="", kernel="", errors="")
    rows = _run(tmp_path, LINUX / "012_os_eventlog_critical.sh")

    assert list(rows) == ["journal"]
    assert rows["journal"]["metric_value"] == "n/a" and rows["journal"]["status"] == "LOGGING"
    assert rows["journal"]["message"].startswith("not read:")


def test_one_disk_error_in_the_kernel_log_is_a_storage_signal_and_the_error_count_only_context(tmp_path):
    _journal(tmp_path, boot="Linux version 6.8.0",
             kernel="blk_update_request: I/O error, dev sdb, sector 2048 op 0x1:(WRITE)\n",
             errors="2026-12-11T01:00:00+0000 host app[1]: e1\n2026-12-11T01:01:00+0000 host app[1]: e2\n")
    rows = _run(tmp_path, LINUX / "012_os_eventlog_critical.sh")

    storage = rows["signal:storage"]
    assert (storage["metric_value"], storage["status"]) == ("1", "WARNING")
    assert "dev sdb" in storage["message"]
    assert rows["signal:hardware"]["status"] == "OK" and rows["signal:hung_task"]["status"] == "OK"
    # Two error lines of any kind are context, not a finding: the signal rows grade.
    assert rows["journal"]["status"] == "LOGGING" and "graded=no" in rows["journal"]["message"]


def test_errors_past_the_critical_count_in_the_window_are_critical(tmp_path):
    kernel = "".join(f"EXT4-fs error (device dm-0): ext4_find_entry:1455: inode #{n}\n" for n in range(10))
    _journal(tmp_path, boot="Linux version 6.8.0", kernel=kernel)
    rows = _run(tmp_path, LINUX / "012_os_eventlog_critical.sh")

    assert (rows["signal:filesystem"]["metric_value"], rows["signal:filesystem"]["status"]) == ("10", "CRITICAL")
    assert _run(tmp_path, LINUX / "012_os_eventlog_critical.sh",
                OS_EVENT_SIGNAL_CRITICAL_COUNT="11")["signal:filesystem"]["status"] == "WARNING"


# --------------------------------------------------------------------------- #
# OS_SERVICE_STATUS: every failed unit, not only the named ones
# --------------------------------------------------------------------------- #
def test_a_failed_systemd_unit_is_a_warning_and_one_the_operator_ignores_is_named_but_not_counted(tmp_path):
    _fake(tmp_path, "systemctl", """case "$1" in
  list-units) printf 'backup-sync.service loaded failed failed Backup sync\\nsnapd.refresh.timer loaded failed failed x\\n' ;;
  is-system-running) echo degraded ;;
  is-active) echo active ;;
esac
""")
    rows = _run(tmp_path, LINUX / "005_os_service_status.sh", OS_SERVICE_NAMES="",
                OS_FAILED_UNITS_IGNORE="snapd.*")

    failed = rows["failed_units"]
    assert (failed["metric_value"], failed["status"]) == ("1", "WARNING")
    assert "backup-sync.service" in failed["message"] and "system_state=degraded" in failed["message"]
    assert "ignored=snapd.refresh.timer" in failed["message"]


def test_no_failed_unit_is_one_ok_row(tmp_path):
    _fake(tmp_path, "systemctl", """case "$1" in
  is-system-running) echo running ;;
esac
""")
    rows = _run(tmp_path, LINUX / "005_os_service_status.sh", OS_SERVICE_NAMES="")
    assert (rows["failed_units"]["metric_value"], rows["failed_units"]["status"]) == ("0", "OK")


# --------------------------------------------------------------------------- #
# OS_FILESYSTEM_HEALTH: a mount fstab asks for that did not come up
# --------------------------------------------------------------------------- #
def test_a_mount_fstab_asks_for_that_is_not_mounted_is_a_warning_and_a_required_one_critical(tmp_path):
    proc = _write(tmp_path / "proc", {"mounts": "/dev/sda1 / ext4 rw 0 0\n"})
    etc = _write(tmp_path / "etc", {"fstab": (
        "# a comment\n"
        "UUID=1 / ext4 defaults 0 1\n"
        "//nas/backup /mnt/backup cifs credentials=/root/c 0 0\n"
        "/dev/sdc1 /data xfs defaults 0 2\n"
        "/dev/sdd1 /media/usb ext4 noauto 0 0\n"
        "/swap.img none swap sw 0 0\n"
        "proc /proc proc defaults 0 0\n")})
    rows = _run(tmp_path, LINUX / "025_os_filesystem_health.sh", OS_PROC_ROOT=proc.as_posix(),
                OS_SYS_ROOT=(tmp_path / "sys").as_posix(), OS_ETC_ROOT=etc.as_posix(), OS_REQUIRED_MOUNTS="/data")

    assert (rows["/mnt/backup"]["metric_value"], rows["/mnt/backup"]["status"]) == ("missing", "WARNING")
    assert rows["/data"]["status"] == "CRITICAL" and "OS_REQUIRED_MOUNTS" in rows["/data"]["message"]
    # noauto, swap and the kernel's own filesystems are not expected to be mounted.
    assert "/media/usb" not in rows and "none" not in rows and "/proc" not in rows


# --------------------------------------------------------------------------- #
# OS_KERNEL_DB_SETTINGS: SQL Server's own advice on a SQL Server host
# --------------------------------------------------------------------------- #
def _kernel_roots(tmp_path: Path, *, thp: str, max_map: str, numa: str, nodes: int) -> dict[str, str]:
    sys_files = {"kernel/mm/transparent_hugepage/enabled": thp,
                 "kernel/mm/transparent_hugepage/defrag": "always defer [madvise] never\n"}
    for n in range(nodes):
        sys_files[f"devices/system/node/node{n}/cpulist"] = "0\n"
    sys_root = _write(tmp_path / "sys", sys_files)
    proc = _write(tmp_path / "proc", {"sys/vm/max_map_count": max_map, "sys/kernel/numa_balancing": numa})
    return {"OS_PROC_ROOT": proc.as_posix(), "OS_SYS_ROOT": sys_root.as_posix()}


def test_transparent_huge_pages_always_is_right_on_a_sql_server_host_and_a_low_map_count_is_not(tmp_path):
    roots = _kernel_roots(tmp_path, thp="[always] madvise never\n", max_map="65530\n", numa="1\n", nodes=2)
    rows = _run(tmp_path, LINUX / "027_os_kernel_db_settings.sh", DBABRAIN_DB_TYPE="sqlserver", **roots)

    assert rows["transparent_hugepage"]["status"] == "OK"
    assert (rows["max_map_count"]["metric_value"], rows["max_map_count"]["status"]) == ("65530", "WARNING")
    assert rows["numa_balancing"]["status"] == "WARNING"


def test_the_same_kernel_under_another_engine_keeps_the_old_advice(tmp_path):
    roots = _kernel_roots(tmp_path, thp="[always] madvise never\n", max_map="65530\n", numa="1\n", nodes=2)
    rows = _run(tmp_path, LINUX / "027_os_kernel_db_settings.sh", DBABRAIN_DB_TYPE="postgresql", **roots)

    assert rows["transparent_hugepage"]["status"] == "WARNING"
    assert rows["max_map_count"]["status"] == "OK" and rows["numa_balancing"]["status"] == "OK"


def test_transparent_huge_pages_never_on_a_sql_server_host_is_reported_not_graded(tmp_path):
    roots = _kernel_roots(tmp_path, thp="always madvise [never]\n", max_map="262144\n", numa="0\n", nodes=1)
    rows = _run(tmp_path, LINUX / "027_os_kernel_db_settings.sh", OS_THP_ADVICE="sqlserver", **roots)

    assert rows["transparent_hugepage"]["status"] == "LOGGING"
    assert rows["max_map_count"]["status"] == "OK"


# --------------------------------------------------------------------------- #
# OS_NETWORK: errors in the sample, and a link that went down
# --------------------------------------------------------------------------- #
def _nic(root: Path, name: str, *, state: str, flags: str, rx: int, tx: int, errors: int,
         errors_since_boot: int = 0) -> None:
    base = f"class/net/{name}"
    _write(root, {f"{base}/device/vendor": "0x8086\n", f"{base}/operstate": state + "\n", f"{base}/flags": flags + "\n",
                  f"{base}/speed": "1000\n", f"{base}/statistics/rx_packets": f"{rx}\n",
                  f"{base}/statistics/tx_packets": f"{tx}\n",
                  f"{base}/statistics/rx_errors": f"{errors_since_boot + errors}\n",
                  f"{base}/statistics/tx_errors": "0\n", f"{base}/statistics/rx_bytes": "0\n",
                  f"{base}/statistics/tx_bytes": "0\n", f"{base}/statistics/rx_dropped": "0\n",
                  f"{base}/statistics/tx_dropped": "0\n"})


def _ip(tmp_path: Path, addresses: dict[str, str]) -> None:
    cases = "".join(f"  *{name}*) echo '2: {name}    inet {ip}/24 brd x scope global {name}' ;;\n"
                    for name, ip in addresses.items())
    _fake(tmp_path, "ip", f'case "$*" in\n{cases}esac\n')


def test_errors_are_graded_as_a_share_of_the_packets_in_the_sample_not_since_boot(tmp_path):
    before, after = tmp_path / "before", tmp_path / "after"
    # eth0: 5 errors in 200 packets in the sample = 2.5 %; eth1: a million errors since boot, none now.
    _nic(before, "eth0", state="up", flags="0x1003", rx=1000, tx=1000, errors=0)
    _nic(after, "eth0", state="up", flags="0x1003", rx=1100, tx=1100, errors=5)
    _nic(before, "eth1", state="up", flags="0x1003", rx=5000, tx=5000, errors=0, errors_since_boot=1_000_000)
    _nic(after, "eth1", state="up", flags="0x1003", rx=6000, tx=6000, errors=0, errors_since_boot=1_000_000)
    _ip(tmp_path, {"eth0": "10.0.0.5", "eth1": "10.0.1.5"})
    rows = _run(tmp_path, LINUX / "011_os_network.sh", OS_SYS_ROOT=before.as_posix(), OS_SYS_ROOT_AFTER=after.as_posix())

    assert rows["eth0"]["status"] == "WARNING" and "error_percent=2.50" in rows["eth0"]["message"]
    assert rows["eth1"]["status"] == "OK" and "errors_since_boot=1000000" in rows["eth1"]["message"]


def test_a_few_errors_in_a_quiet_sample_are_not_a_finding(tmp_path):
    before, after = tmp_path / "before", tmp_path / "after"
    _nic(before, "eth0", state="up", flags="0x1003", rx=10, tx=10, errors=0)
    _nic(after, "eth0", state="up", flags="0x1003", rx=20, tx=20, errors=2)
    _ip(tmp_path, {"eth0": "10.0.0.5"})
    rows = _run(tmp_path, LINUX / "011_os_network.sh", OS_SYS_ROOT=before.as_posix(), OS_SYS_ROOT_AFTER=after.as_posix())
    assert rows["eth0"]["status"] == "OK"


def test_a_link_down_on_an_interface_holding_an_address_is_a_warning_and_a_spare_port_is_not(tmp_path):
    root = tmp_path / "sys"
    _nic(root, "eth0", state="up", flags="0x1003", rx=1, tx=1, errors=0)
    _nic(root, "eth1", state="down", flags="0x1003", rx=1, tx=1, errors=0)
    _nic(root, "eth2", state="down", flags="0x1003", rx=1, tx=1, errors=0)
    _nic(root, "eth3", state="down", flags="0x1002", rx=1, tx=1, errors=0)
    _ip(tmp_path, {"eth0": "10.0.0.5", "eth1": "10.0.9.5"})
    rows = _run(tmp_path, LINUX / "011_os_network.sh", OS_SYS_ROOT=root.as_posix())

    assert rows["eth1"]["status"] == "WARNING" and "10.0.9.5" in rows["eth1"]["message"]
    assert rows["eth2"]["status"] == "LOGGING" and rows["eth3"]["status"] == "LOGGING"


# --------------------------------------------------------------------------- #
# OS_DISK_USAGE: a stale network mount is its own row
# --------------------------------------------------------------------------- #
def test_a_network_mount_whose_server_is_gone_is_one_unknown_row_and_the_local_disks_still_read(tmp_path):
    proc = _write(tmp_path / "proc", {"mounts": "/dev/sda1 / ext4 rw 0 0\nnas:/backup /mnt/backup nfs4 rw 0 0\n"})
    # `exec`: timeout must kill the process holding the pipe, or the script waits for sleep.
    _fake(tmp_path, "df", """case "$*" in
  *-l*) printf 'Filesystem Type 1024-blocks Used Available Capacity Mounted on\\n/dev/sda1 ext4 1000 500 500 50%% /\\n' ;;
  *) exec sleep 30 ;;
esac
""")
    rows = _run(tmp_path, LINUX / "003_os_disk_usage.sh", OS_PROC_ROOT=proc.as_posix(), OS_DF_TIMEOUT_SECONDS="1")

    assert rows["/mnt/backup"]["status"] == "UNKNOWN" and "stale" in rows["/mnt/backup"]["message"]
    assert rows["/"]["status"] == "OK"


# --------------------------------------------------------------------------- #
# Memory: a database engine holds memory by design
# --------------------------------------------------------------------------- #
def test_a_database_process_holding_most_of_the_memory_is_logged_and_any_other_is_a_warning(tmp_path):
    _fake(tmp_path, "ps", "printf 'sqlservr 8000000 75.0\\njava 7000000 65.0\\nbash 1000 0.1\\n'\n")
    rows = _run(tmp_path, LINUX / "014_os_process_top_memory.sh")

    assert rows["sqlservr"]["status"] == "LOGGING" and "graded=LOGGING not WARNING" in rows["sqlservr"]["message"]
    assert rows["java"]["status"] == "WARNING" and rows["bash"]["status"] == "OK"


def test_memory_used_on_a_sql_server_host_is_logged_and_on_any_other_host_graded(tmp_path):
    proc = _write(tmp_path / "proc", {"meminfo": "MemTotal: 1000000 kB\nMemAvailable: 30000 kB\n"
                                                 "SwapTotal: 0 kB\nSwapFree: 0 kB\n"})
    sql = _run(tmp_path, LINUX / "002_os_memory_usage.sh", OS_PROC_ROOT=proc.as_posix(), DBABRAIN_DB_TYPE="sqlserver")
    other = _run(tmp_path, LINUX / "002_os_memory_usage.sh", OS_PROC_ROOT=proc.as_posix(), DBABRAIN_DB_TYPE="oracle")

    assert sql["memory_usage"]["status"] == "LOGGING" and "sql_server_host=yes" in sql["memory_usage"]["message"]
    assert other["memory_usage"]["status"] == "CRITICAL" and "sql_server_host=no" in other["memory_usage"]["message"]


def test_a_sqlservr_process_on_the_host_is_read_when_the_target_does_not_say(tmp_path):
    proc = _write(tmp_path / "proc", {"meminfo": "MemTotal: 1000000 kB\nMemAvailable: 100000 kB\n",
                                      "4242/comm": "sqlservr\n"})
    rows = _run(tmp_path, LINUX / "002_os_memory_usage.sh", OS_PROC_ROOT=proc.as_posix())
    assert rows["memory_usage"]["status"] == "LOGGING"


# --------------------------------------------------------------------------- #
# DOCKER_CONTAINER_STATS: killed for memory, and the image's own health check
# --------------------------------------------------------------------------- #
FAKE_DOCKER = """docker() {
    case "$*" in
        *OOMKilled*) printf 'running|true|%s|0|2026-01-01T00:00:00.000000000Z|%s|%s|%s|%s\\n' \\
            "$FAKE_RESTARTING" "$FAKE_OOM" "$FAKE_HEALTH" "$FAKE_EXIT" "$FAKE_ERROR" ;;
        inspect*) printf '0|0|0|\\n' ;;
        stats*) printf '1.50%%|10.00%%|100MiB / 1GiB|1kB / 2kB|0B / 0B|7\\n' ;;
    esac
}
"""


def _docker(tmp_path: Path, *, oom: str = "false", health: str = "", restarting: str = "false") -> dict[str, dict]:
    runnable = tmp_path / "collector.sh"
    script = (COLLECTORS / "docker" / "009_docker_container_stats.sh").read_bytes().replace(b"\r\n", b"\n")
    runnable.write_bytes(FAKE_DOCKER.encode() + script)
    environment = {**os.environ, "DOCKER_CONTAINER": "db_lab", "FAKE_OOM": oom, "FAKE_HEALTH": health,
                   "FAKE_RESTARTING": restarting, "FAKE_EXIT": "0", "FAKE_ERROR": ""}
    done = subprocess.run([BASH, str(runnable)], capture_output=True, env=environment, timeout=60)
    return {row["metric_item"].split(":", 1)[1]: row for row in json.loads(done.stdout.decode("utf-8"))}


def test_a_container_the_kernel_killed_for_memory_is_a_warning_and_critical_while_it_restarts(tmp_path):
    assert _docker(tmp_path)["oom_killed"]["status"] == "OK"
    assert _docker(tmp_path, oom="true")["oom_killed"]["status"] == "WARNING"
    assert _docker(tmp_path, oom="true", restarting="true")["oom_killed"]["status"] == "CRITICAL"


def test_an_unhealthy_container_is_critical_and_one_without_a_health_check_has_no_row(tmp_path):
    assert _docker(tmp_path, health="unhealthy")["health"]["status"] == "CRITICAL"
    assert _docker(tmp_path, health="healthy")["health"]["status"] == "OK"
    assert "health" not in _docker(tmp_path)
