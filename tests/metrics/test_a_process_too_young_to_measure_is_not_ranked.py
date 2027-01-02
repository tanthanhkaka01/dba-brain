"""The processes that take a host's CPU and memory are named by what they take now, and shared memory is counted once.

`OS_PROCESS_TOP_CPU` read `ps`'s `%cpu`: CPU time over the process's whole life. On 2026-10-15 the top of an idle lab was
`ps` itself at 100 %, a process milliseconds old. On 2026-12-26 the worker's PostgreSQL read 77.5 % an hour after its
recovery, taking 3 % of one CPU at that moment; and of five rows named `python` the page kept the last one alone.
`OS_PROCESS_TOP_MEMORY` added up resident sizes: a PostgreSQL with 8 GB of shared buffers read as 65 GB, 208 % of its host.

Each test gives the two scripts a made-up `/proc`, so what they answer is held, not how they are written.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

LINUX = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors" / "os" / "linux"
CPU, MEMORY = LINUX / "013_os_process_top_cpu.sh", LINUX / "014_os_process_top_memory.sh"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

GB = 1024 * 1024


def _run(tmp_path: Path, script: Path, **env: str) -> list[dict]:
    # The ticks of a second are the kernel's: 100 on Linux, 1000 in the Git Bash these tests may run in.
    fake = tmp_path / "bin" / "getconf"
    fake.parent.mkdir(exist_ok=True)
    fake.write_bytes(b"#!/bin/bash\necho 100\n")
    fake.chmod(0o755)
    inherited = {k: v for k, v in os.environ.items() if not k.startswith("OS_")}
    done = subprocess.run([BASH, script.as_posix()], capture_output=True, cwd=tmp_path, timeout=60,
                          env={**inherited, "OS_SAMPLE_SECONDS": "0", **env,
                               "PATH": str(fake.parent) + os.pathsep + os.environ.get("PATH", "")})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.decode("utf-8"))


def _proc(root: Path, *, uptime: float, cpus: int, ticks: dict[int, tuple[str, int, int]]) -> str:
    """``ticks``: ``{pid: (name, user ticks, system ticks)}``, a tick a hundredth of a second."""
    root.mkdir()
    (root / "uptime").write_text(f"{uptime:.2f} 1.00\n", newline="\n")
    (root / "cpuinfo").write_text("".join(f"processor\t: {n}\n" for n in range(cpus)), newline="\n")
    for pid, (name, user, system) in ticks.items():
        (root / str(pid)).mkdir()
        (root / str(pid) / "stat").write_text(
            f"{pid} ({name}) S 1 1 1 0 -1 4194560 10 0 0 0 {user} {system} 0 0 20 0 1 0 100 1000 10\n", newline="\n")
    return root.as_posix()


def _two_reads(tmp_path: Path, before: dict, after: dict, *, seconds: float = 10, cpus: int = 4) -> dict[str, dict]:
    rows = _run(tmp_path, CPU, OS_PROC_ROOT=_proc(tmp_path / "before", uptime=1000, cpus=cpus, ticks=before),
                OS_PROC_ROOT_AFTER=_proc(tmp_path / "after", uptime=1000 + seconds, cpus=cpus, ticks=after))
    named = {row["metric_item"]: row for row in rows}
    assert len(named) == len(rows), "a name has more than one row: a page keeps the last of them"
    return named


def test_a_process_is_ranked_by_what_it_takes_now_not_over_its_life(tmp_path):
    rows = _two_reads(tmp_path, {10: ("postgres", 9_000_000, 0), 20: ("backup", 100, 0)},
                      {10: ("postgres", 9_000_040, 0), 20: ("backup", 1700, 400)})

    assert list(rows) == ["backup", "postgres"]
    # 2,000 ticks are 20 s of CPU in 10 s, on 4 CPUs: half of the host.
    assert float(rows["backup"]["metric_value"]) == 50 and float(rows["postgres"]["metric_value"]) == 1


def test_what_came_and_went_within_the_sample_is_a_row_of_its_own(tmp_path):
    """A database that starts a process a connection took 40 % of a host's busy time and stood at 0.6 %: the list never said how much it left out."""
    def busy(folder, ticks):
        (tmp_path / folder / "stat").write_text(f"cpu  {ticks} 0 0 900 50 0 0 0 0 0\n", newline="\n")

    before = _proc(tmp_path / "before", uptime=1000, cpus=4, ticks={10: ("python", 0, 0)})
    after = _proc(tmp_path / "after", uptime=1010, cpus=4, ticks={10: ("python", 800, 0)})
    busy("before", 0)
    busy("after", 2800)
    rows = {row["metric_item"]: row for row in _run(tmp_path, CPU, OS_PROC_ROOT=before, OS_PROC_ROOT_AFTER=after, OS_TOP_N="1")}
    assert (rows["python"]["metric_value"], rows["(came and went)"]["metric_value"], rows["(came and went)"]["status"]) == ("20.00", "50.00", "OK")
    assert "host_cpu_percent=70.00" in rows["(came and went)"]["message"]


def test_the_processes_of_one_name_are_one_row_that_names_the_busiest(tmp_path):
    rows = _two_reads(tmp_path, {pid: ("python", 0, 0) for pid in (11, 12, 13)},
                      {11: ("python", 100, 0), 12: ("python", 700, 0), 13: ("python", 200, 0)})

    assert float(rows["python"]["metric_value"]) == 25
    assert "process_count=3" in rows["python"]["message"] and "pid=12" in rows["python"]["message"]


def test_a_process_that_was_not_there_at_the_first_read_is_not_ranked(tmp_path):
    rows = _two_reads(tmp_path, {10: ("sqlservr", 0, 0)}, {10: ("sqlservr", 100, 0), 99: ("runc", 900, 0)})

    assert list(rows) == ["sqlservr"]


def test_a_name_with_blanks_and_brackets_does_not_move_the_fields_after_it(tmp_path):
    rows = _two_reads(tmp_path, {7: ("tmux: server (1) x", 0, 0)}, {7: ("tmux: server (1) x", 400, 0)})

    assert float(rows["tmux: server (1) x"]["metric_value"]) == 10


def test_one_name_that_takes_the_host_is_a_warning_and_an_idle_host_says_so(tmp_path):
    (tmp_path / "busy").mkdir()
    (tmp_path / "idle").mkdir()
    busy = _two_reads(tmp_path / "busy", {5: ("stress", 0, 0)}, {5: ("stress", 3700, 0)})
    idle = _two_reads(tmp_path / "idle", {5: ("sshd", 40, 0)}, {5: ("sshd", 40, 0)})

    assert busy["stress"]["status"] == "WARNING"
    assert list(idle) == ["top_cpu"] and idle["top_cpu"]["status"] == "OK"


def test_a_count_of_ticks_past_what_an_old_awk_prints_whole_is_still_told_apart(tmp_path):
    long_run = 3_000_000_000
    rows = _two_reads(tmp_path, {5: ("oracle", long_run, 0)}, {5: ("oracle", long_run + 400, 0)})

    assert float(rows["oracle"]["metric_value"]) == 10


def _memory(tmp_path: Path, processes: list[tuple[str, dict[str, int]]], *, total_kb: int) -> dict[str, dict]:
    root = tmp_path / "proc"
    root.mkdir()
    (root / "meminfo").write_text(f"MemTotal: {total_kb} kB\n", newline="\n")
    for pid, (name, sizes) in enumerate(processes, start=100):
        (root / str(pid)).mkdir()
        (root / str(pid) / "status").write_text(
            f"Name:\t{name}\nPid:\t{pid}\n" + "".join(f"{key}:\t{kb} kB\n" for key, kb in sizes.items()), newline="\n")
    return {row["metric_item"]: row for row in _run(tmp_path, MEMORY, OS_PROC_ROOT=root.as_posix())}


def _sizes(own: int, file: int, shared: int) -> dict[str, int]:
    return {"VmRSS": own + file + shared, "RssAnon": own, "RssFile": file, "RssShmem": shared}


def test_shared_memory_is_counted_once_for_all_the_processes_of_a_name(tmp_path):
    backends = [("postgres", _sizes(GB // 64, GB // 64, 8 * GB)) for _ in range(16)]
    rows = _memory(tmp_path, [*backends, ("java", _sizes(2 * GB, 0, 0))], total_kb=32 * GB)

    # 16 processes of 1/64 GB of their own, 1/64 GB of files and 8 GB of shared buffers, once.
    assert float(rows["postgres"]["metric_value"]) == pytest.approx((0.25 + 1 / 64 + 8) * 1024, abs=1)
    assert "memory_percent=25.8" in rows["postgres"]["message"] and "process_count=16" in rows["postgres"]["message"]
    assert rows["postgres"]["status"] == "OK" and list(rows) == ["postgres", "java"]


def test_a_kernel_that_does_not_tell_shared_memory_apart_gives_no_percentage_and_no_grade(tmp_path):
    rows = _memory(tmp_path, [("postgres", {"VmRSS": 8 * GB}) for _ in range(8)], total_kb=32 * GB)

    assert rows["postgres"]["status"] == "LOGGING" and "memory_percent" not in rows["postgres"]["message"]
    assert "counted once a process" in rows["postgres"]["message"]


def test_a_name_that_holds_the_host_s_memory_is_a_warning_unless_it_is_an_engine(tmp_path):
    rows = _memory(tmp_path, [("java app", _sizes(20 * GB, 0, 0)), ("mysqld", _sizes(21 * GB, 0, 0)),
                              ("kthreadd", {})], total_kb=32 * GB)

    assert rows["java app"]["status"] == "WARNING"
    assert rows["mysqld"]["status"] == "LOGGING" and "graded=LOGGING not WARNING" in rows["mysqld"]["message"]
    assert "kthreadd" not in rows


def test_the_scripts_are_read_by_bash_on_linux_with_unix_line_endings():
    assert b"\r\n" not in CPU.read_bytes() + MEMORY.read_bytes()
