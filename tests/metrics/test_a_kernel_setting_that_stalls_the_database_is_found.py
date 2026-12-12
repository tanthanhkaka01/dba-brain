"""A Linux kernel memory setting that stalls the database, or hands its shortage to the OOM killer, is found.

The operator, 2026-12-10: compare dbabrain with the well-known OS metrics and SRE practice and build
what is missing. Oracle's preinstall, PostgreSQL's "Managing Kernel Resources" and the SQL Server on
Linux guide all read the same kernel settings first: transparent huge pages, overcommit, NUMA zone
reclaim, huge pages held for an SGA. Each one wrong costs stalls or a killed postmaster with no
error of its own, and dbabrain read none of them.

OS_KERNEL_DB_SETTINGS grades the four that have one right answer and reports the three every vendor
sets its own way (swappiness and the dirty ratios) - graded, the kernel defaults would read WARNING on
every host. The labs of 2026-12-11 (three Ubuntu hosts) read madvise, 0, 0, no huge pages: OK.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "dbabrain" / "metrics" / "collectors" / "os" / "linux" / "027_os_kernel_db_settings.sh"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
BASH = shutil.which("bash")

UBUNTU = {
    "enabled": "always [madvise] never",
    "defrag": "always defer defer+madvise [madvise] never",
    "overcommit_memory": "0",
    "zone_reclaim_mode": "0",
    "hugepages": (0, 0, 0),
}


def _definition(path: Path = CATALOGUE) -> dict:
    return next(m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]
                if m["metric_code"] == "OS_KERNEL_DB_SETTINGS")


def _run(tmp_path: Path, **kernel) -> dict[str, dict]:
    if not BASH:
        pytest.skip("needs bash")
    state = {**UBUNTU, **kernel}
    proc, sys = tmp_path / "proc", tmp_path / "sys"
    vm, thp = proc / "sys" / "vm", sys / "kernel" / "mm" / "transparent_hugepage"
    vm.mkdir(parents=True)
    if state["enabled"] is not None:
        thp.mkdir(parents=True)
        (thp / "enabled").write_text(state["enabled"] + "\n", encoding="utf-8", newline="\n")
        (thp / "defrag").write_text(state["defrag"] + "\n", encoding="utf-8", newline="\n")
    values = {"overcommit_memory": state["overcommit_memory"], "overcommit_ratio": "50",
              "zone_reclaim_mode": state["zone_reclaim_mode"], "swappiness": "60", "dirty_ratio": "20",
              "dirty_background_ratio": "10"}
    for name, value in values.items():
        (vm / name).write_text(value + "\n", encoding="utf-8", newline="\n")
    total, free, reserved = state["hugepages"]
    (proc / "meminfo").write_text(
        f"MemTotal:       16384000 kB\nHugePages_Total:   {total}\nHugePages_Free:    {free}\n"
        f"HugePages_Rsvd:    {reserved}\nHugepagesize:       2048 kB\n", encoding="utf-8", newline="\n")
    environment = {**os.environ, "OS_PROC_ROOT": proc.as_posix(), "OS_SYS_ROOT": sys.as_posix()}
    done = subprocess.run([BASH, SCRIPT.as_posix()], capture_output=True, text=True, timeout=60, env=environment)
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


def test_it_reads_linux_hosts_and_its_file_exists():
    assert _definition()["variants"] == [
        {"platform": "linux", "name": "linux_bash", "file": "os/linux/027_os_kernel_db_settings.sh"}]
    assert SCRIPT.is_file()
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definition(copy) == _definition()


def test_an_ubuntu_host_as_installed_is_all_ok_and_reports_what_is_not_graded(tmp_path):
    rows = _run(tmp_path)
    assert {name: row["status"] for name, row in rows.items()} == {
        "transparent_hugepage": "OK", "transparent_hugepage_defrag": "OK", "overcommit_memory": "OK",
        "zone_reclaim_mode": "OK", "hugepages": "OK", "swappiness": "OK", "dirty_ratio": "OK",
        "dirty_background_ratio": "OK"}
    assert rows["transparent_hugepage"]["metric_value"] == "madvise"
    assert rows["swappiness"]["metric_value"] == "60" and "not graded" in rows["swappiness"]["message"]


def test_transparent_huge_pages_always_is_a_warning_for_use_and_for_defrag(tmp_path):
    rows = _run(tmp_path, enabled="[always] madvise never", defrag="[always] defer defer+madvise madvise never")
    assert rows["transparent_hugepage"]["status"] == "WARNING"
    assert rows["transparent_hugepage_defrag"]["status"] == "WARNING"


def test_a_kernel_that_never_refuses_memory_or_reclaims_its_node_is_a_warning(tmp_path):
    rows = _run(tmp_path, overcommit_memory="1", zone_reclaim_mode="1")
    assert rows["overcommit_memory"]["status"] == "WARNING"
    assert rows["zone_reclaim_mode"]["status"] == "WARNING"
    assert _run(tmp_path / "strict", overcommit_memory="2")["overcommit_memory"]["status"] == "OK"


def test_huge_pages_reserved_and_none_taken_is_a_warning_and_taken_is_ok(tmp_path):
    held = _run(tmp_path, hugepages=(4096, 4096, 0))["hugepages"]
    assert held["status"] == "WARNING" and "held_mb=8192" in held["message"]
    assert _run(tmp_path / "used", hugepages=(4096, 120, 0))["hugepages"]["status"] == "OK"
    assert _run(tmp_path / "reserved", hugepages=(4096, 4096, 4000))["hugepages"]["status"] == "OK", \
        "reserved: an SGA starting up has claimed them"


def test_a_kernel_without_transparent_huge_pages_says_so(tmp_path):
    rows = _run(tmp_path, enabled=None)
    assert rows["transparent_hugepage"]["metric_value"] == "n/a"
    assert rows["transparent_hugepage"]["status"] == "OK" and "transparent_hugepage_defrag" not in rows
