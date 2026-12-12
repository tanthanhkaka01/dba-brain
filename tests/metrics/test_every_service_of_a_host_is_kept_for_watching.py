"""Every service of a Windows or Linux host is kept, with the CPU and memory it runs with - for watching.

The operator, 2026-12-10: *get every service of Windows and Linux, with the RAM and CPU it is running
with, as an OS metric - no alert, logging to watch.* OS_SERVICE_STATUS grades only the services named
for a host; this one lists them all and never alerts, so it is LOGGING on every row and on every
failure to collect. On a Dynamics 365 on-premises AOS the ERP runs as Service Fabric children
(AXService.exe at 29 GB under FabricHostSvc's 30 MB), so a Windows service is measured over its whole
process tree, as systemd's cgroup measures a Linux unit.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors" / "os"
WINDOWS = COLLECTORS / "windows" / "019_os_service_inventory.ps1"
LINUX = COLLECTORS / "linux" / "019_os_service_inventory.sh"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
BASH = shutil.which("bash")


def _definition(path: Path = CATALOGUE) -> dict:
    metrics = json.loads(path.read_text(encoding="utf-8"))["metrics"]
    return next(m for m in metrics if m["metric_code"] == "OS_SERVICE_INVENTORY")


def test_the_metric_is_logging_on_every_row_and_on_every_failure():
    metric = _definition()
    assert metric["connection_error_severity"] == "LOGGING"
    assert metric["execution_error_severity"] == "LOGGING"
    assert set(metric["report_policy"]["severity"].values()) == {"LOGGING"}
    assert metric["category"] == "os" and metric["collector_type"] == "cmd"


def test_it_has_a_windows_and_a_linux_variant_whose_files_exist():
    variants = {v["platform"]: v["file"] for v in _definition()["variants"]}
    assert variants == {"windows": "os/windows/019_os_service_inventory.ps1",
                        "linux": "os/linux/019_os_service_inventory.sh"}
    assert WINDOWS.is_file() and LINUX.is_file()


def test_the_examples_ship_the_same_definition_as_the_catalogue():
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()


def test_the_windows_rows_are_logging_only():
    text = WINDOWS.read_text(encoding="utf-8")
    for status in ("'OK'", "'WARN'", "'WARNING'", "'CRITICAL'"):
        assert status not in text
    assert text.count("'LOGGING'") == 2


def test_a_windows_service_is_measured_over_its_process_tree():
    text = WINDOWS.read_text(encoding="utf-8")
    assert "Get-CimInstance Win32_Process" in text
    assert "ParentProcessId" in text
    # A reused parent pid never pulls a stranger in: a child counts only when created after its parent.
    assert "$created[$parent] -gt $proc.CreationDate" in text
    # Another service's process stays that service's.
    assert "$servicePids.ContainsKey($child)" in text
    assert "process_memory_mb=" in text and "largest_child=" in text


def test_the_linux_script_is_read_by_bash_with_unix_line_endings():
    assert b"\r\n" not in LINUX.read_bytes()


_FAKE_SYSTEMCTL = r"""#!/bin/bash
calls="$FAKE_DIR/show_calls"
case "$*" in
  *"--state=running"*) printf 'erp.service loaded active running ERP\nlegacy.service loaded active running Legacy\n' ;;
  *"--state=failed"*) printf 'broken.service loaded failed failed Broken\n' ;;
  *"--all"*) printf 'a.service x\nb.service x\nc.service x\nd.service x\ne.service x\n' ;;
  show*)
    n=$(cat "$calls" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > "$calls"
    printf 'Id=erp.service\nMainPID=0\nMemoryCurrent=104857600\nCPUUsageNSec=%s\nDescription=ERP backend\n\n' $((1000000000 + (n - 1) * 500000000))
    printf 'Id=legacy.service\nMainPID=0\nMemoryCurrent=[not set]\nCPUUsageNSec=[not set]\nDescription=Legacy app\n' ;;
esac
"""

_FAKE_GETCONF = """#!/bin/bash
case "$1" in _NPROCESSORS_ONLN) echo 2 ;; CLK_TCK) echo 100 ;; esac
"""


@pytest.fixture()
def linux_rows(tmp_path):
    if BASH is None:
        pytest.skip("needs bash")
    for name, body in (("systemctl", _FAKE_SYSTEMCTL), ("getconf", _FAKE_GETCONF)):
        fake = tmp_path / name
        fake.write_bytes(body.encode("utf-8"))
        fake.chmod(0o755)
    env = {**os.environ, "FAKE_DIR": tmp_path.as_posix(),
           "PATH": str(tmp_path) + os.pathsep + os.environ.get("PATH", "")}
    done = subprocess.run([BASH, LINUX.as_posix()], capture_output=True, text=True, env=env, timeout=60)
    assert done.returncode == 0, done.stderr
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


def test_each_running_unit_is_a_logging_row_with_its_memory_and_cpu(linux_rows):
    erp = linux_rows["erp.service"]
    assert erp["status"] == "LOGGING" and erp["metric_unit"] == "MB"
    assert erp["metric_value"] == "100.00"
    assert "read_from=unit" in erp["message"] and "description=ERP backend" in erp["message"]
    # Half a CPU-second over about one second, on two CPUs: about 25 %.
    cpu = float(erp["message"].split("cpu_percent=")[1].split(",")[0])
    assert 15.0 < cpu <= 25.0


def test_a_unit_without_accounting_is_read_from_its_main_process_and_says_so(linux_rows):
    legacy = linux_rows["legacy.service"]
    assert legacy["status"] == "LOGGING"
    assert "read_from=main process" in legacy["message"]
    assert "cpu_percent=n/a" in legacy["message"]


def test_the_services_row_counts_the_rest_and_names_the_failed_units(linux_rows):
    summary = linux_rows["services"]
    assert summary["status"] == "LOGGING"
    assert summary["metric_value"] == "2"
    assert summary["message"] == "running=2, not_running=3, total=5, failed=1: broken.service"
    assert set(linux_rows) == {"erp.service", "legacy.service", "services"}
