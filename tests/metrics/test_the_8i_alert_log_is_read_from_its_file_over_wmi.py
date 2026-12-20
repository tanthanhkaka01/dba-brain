"""The alert log of an Oracle older than 11g is read from its file, over the WMI access the host already has.

LOG_RECENT_CRITICAL reads the alert log from SQL through ``v$diag_alert_ext``, which exists from 11g. The
production 8i instances (1.235, 1.236) had no variant at all, so an ORA-600, an ORA-1653 or an ORA-257 there
paged nobody (gap 2 of audits/20261211_audit_metrics_oracle_gap.md). Their Windows 2003 hosts answer WMI only,
and the OS metrics already run VBScript there; ORACLE_ALERT_LOG_FILE is one more VBScript that reads the end of
the text alert log - read-only, nothing set up on the host, no state kept between runs - grouped by ORA- code
and graded as 017 grades the 11g+ log.

Where the log is, is configuration with no default (a field, not a hard-coded path): unset is one LOGGING
"not configured" row, never an error. Where cscript exists (Windows) the script runs for real against a log
written here.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dbabrain.metrics.models import MetricTarget
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle" / "legacy_8i" / "123_oracle_alert_log_file.vbs"
CATALOGUES = list(present_copies(ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json",
              ROOT / "data" / "metric_definitions.json", ROOT / "data" / "metric_definitions.example.json"))
CSCRIPT = shutil.which("cscript")


def _definition(path: Path = CATALOGUES[0]) -> dict:
    return next(m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]
                if m["metric_code"] == "ORACLE_ALERT_LOG_FILE")


def _target(method: str, major: int = 8) -> MetricTarget:
    return MetricTarget(
        target_id="ACME-192-0-2-36/oracle/LBR", server_id="ACME-192-0-2-36", ip="192.0.2.36",
        db_type="oracle", db_name="LBR", credential_name="c", platform="windows",
        connection_info={"major_version": major},
        cmd_access={"enabled": True, "method": method, "host": "192.0.2.36",
                    "shell": "cmd" if method == "wmi" else "powershell"},
        cmd_credential={"credential_name": "r", "username": "SERVER-OLD\\administrator", "password_ref": "P"},
    )


def _metric():
    from dbabrain.metrics.definitions import load_metric_definitions

    return next(m for m in load_metric_definitions(CATALOGUES[0]) if m.metric_code == "ORACLE_ALERT_LOG_FILE")


def test_every_copy_of_the_catalogue_states_the_same_cmd_metric_in_the_new_range():
    definition = _definition()
    assert definition["metric_id"] == 231 and definition["collector_type"] == "cmd"
    assert definition["db_type"] == "oracle" and definition["category"] == "errorlog"
    for copy in CATALOGUES[1:]:
        assert _definition(copy) == definition, copy.name


def test_an_8i_host_reached_over_wmi_runs_the_vbscript():
    from dbabrain.metrics.collector import _metric_unsupported_reason, _resolve_metric_file_path

    assert _metric_unsupported_reason(_metric(), _target("wmi")) == ""
    assert _resolve_metric_file_path(_metric(), _target("wmi")) == SCRIPT


def test_a_host_not_reached_over_wmi_or_a_release_from_11g_is_not_applicable_rather_than_failing():
    from dbabrain.metrics.collector import _metric_unsupported_reason

    assert "Read over WMI only" in _metric_unsupported_reason(_metric(), _target("winrm"))
    assert "no supported oracle variant" in _metric_unsupported_reason(_metric(), _target("wmi", major=19))


def test_its_numbers_are_stated_and_where_the_log_is_has_no_default():
    definition = _definition()
    assert definition["collector_env"] == {"ORACLE_ALERT_LOOKBACK_MINUTES": 1440, "ORACLE_ALERT_TAIL_KB": 4096,
                                           "ORACLE_ALERT_MAX_ROWS": 50}
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'Setting("ORACLE_ALERT_LOG", "")' in text


def test_it_is_graded_as_the_11g_log_is():
    text = SCRIPT.read_text(encoding="utf-8")
    sql = (ROOT / "dbabrain" / "metrics" / "collectors" / "oracle" / "017_oracle_alertlog_recent_critical.sql").read_text(
        encoding="utf-8")
    assert 'Const CRITICAL_CODES = "600,7445,1578,1110,4031,257,353,470,471,27102,19809,16014,16038"' in text
    assert "600|7445|1578|1110|4031|257|353|470|471|27102|19809|16014|16038" in sql
    assert 'Const IGNORED_CODES = "1,1403,1422,1476,942,904"' in text


def test_it_only_reads():
    text = SCRIPT.read_text(encoding="utf-8").lower()
    assert "opentextfile(path, 1, false, 0)" in text   # 1 = ForReading, never create
    for writes in ("createtextfile", ".write ", "deletefile", "regwrite", "copyfile", "movefile"):
        assert writes not in text, writes


def _run(tmp_path: Path, log: str, **env) -> dict[str, dict]:
    folder = tmp_path / "bdump"
    folder.mkdir(exist_ok=True)
    (folder / "LBRALRT.LOG").write_text(log, encoding="ascii")
    environment = {"SystemRoot": "C:\\Windows", "PATH": str(Path(CSCRIPT).parent), **env}
    out = subprocess.run([CSCRIPT, "//nologo", "//E:vbscript", str(SCRIPT)], capture_output=True,
                         env=environment, timeout=60, cwd=tmp_path)
    rows = json.loads(out.stdout.decode("ascii"))
    return {row["metric_item"]: row for row in rows}


def _stamp(when: datetime) -> str:
    return when.strftime("%a %b %d %H:%M:%S %Y")


@pytest.mark.skipif(CSCRIPT is None, reason="needs cscript (Windows)")
def test_an_error_in_the_window_is_found_and_one_before_it_is_not(tmp_path):
    now = datetime.now()
    log = "\n".join([
        _stamp(now - timedelta(days=30)), "ORA-00600: internal error code, arguments: [old]",
        _stamp(now - timedelta(minutes=10)), "ORA-1653: unable to extend table A.B by 128 in tablespace T",
        "ORA-1653: unable to extend table A.B by 128 in tablespace T",
        "ORA-00001: unique constraint (A.PK) violated",
        _stamp(now - timedelta(minutes=5)), "ORA-00257: archiver error. Connect internal only, until freed.",
    ]) + "\n"
    rows = _run(tmp_path, log, ORACLE_ALERT_LOG=str(tmp_path / "bdump"))

    assert rows["ORA-257"]["status"] == "CRITICAL"
    assert rows["ORA-1653"]["status"] == "WARNING" and rows["ORA-1653"]["metric_value"] == "2"
    assert "ORA-600" not in rows and "ORA-1" not in rows
    assert rows["alert_log"]["status"] == "OK" and "LBRALRT.LOG" in rows["alert_log"]["message"]


@pytest.mark.skipif(CSCRIPT is None, reason="needs cscript (Windows)")
def test_a_part_read_that_starts_after_the_window_says_so(tmp_path):
    now = datetime.now()
    filler = "Thread 1 advanced to log sequence 42\n" * 200
    log = _stamp(now - timedelta(hours=20)) + "\n" + filler + _stamp(now - timedelta(minutes=1)) + "\nok\n"
    rows = _run(tmp_path, log, ORACLE_ALERT_LOG=str(tmp_path / "bdump" / "LBRALRT.LOG"), ORACLE_ALERT_TAIL_KB="1")

    assert "the part read starts after the window does" in rows["alert_log"]["message"]


@pytest.mark.skipif(CSCRIPT is None, reason="needs cscript (Windows)")
def test_no_configured_path_is_a_state_not_a_failure(tmp_path):
    rows = _run(tmp_path, "")

    assert rows["alert_log"]["status"] == "LOGGING"
    assert "metric_overrides.ORACLE_ALERT_LOG_FILE.collector_env" in rows["alert_log"]["message"]
