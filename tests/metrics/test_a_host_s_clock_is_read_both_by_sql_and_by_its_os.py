"""A host's clock is read both ways - through the database and by its own operating system (1.505).

INSTANCE_CLOCK read every instance's time through SQL, and OS_TIME_SYNC said only whether the host's time
service was synchronised - never how far the OS clock was off - while the two Oracle 8i hosts had no clock
reading at all (SYSDATE carries no zone, and the bridge logs in and runs in one call). The operator,
2026-12-09: *the time should be read by SQL and by the OS*. So OS_CLOCK reads the host's clock with its own
tools (PowerShell, `date -u`, WMI under cscript on a host with no PowerShell) against the same reference NTP
servers, and an 8i SYSDATE is read in the zone that OS reading reported.

Both of those readings are timed around a whole remote call - a WinRM session and an upload, or the bridge's
login - so they are seconds wide, and the host read its clock somewhere inside. They are graded on what is
left beyond that window: a host called 5 s off is 5 s off even at the window's far edge. ``metric-batch``
says which a reading is (``around``: ``statement`` or ``call``), and since 2.1.0 the grading is the metrics'
own file, ``collectors/graders/clock.py``, which reads the 8i zone from the store reads it is handed - not
the engine reading OS_CLOCK by name (rules R58).
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from dbabrain.common import metric_batch, ntp_client
from dbabrain.metrics import collector
from dbabrain.metrics.definitions import load_metric_definitions
from dbabrain.metrics.models import MetricTarget
from conftest import shipped_config

COLLECTORS = Path(collector.__file__).resolve().parent / "collectors"


def _grader_module():
    spec = importlib.util.spec_from_file_location("clock_grader", COLLECTORS / "graders" / "clock.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


clock_check = _grader_module()
POLICY = dict(warning_seconds=5.0, critical_seconds=60.0, display_offset_minutes=420, display_zone="Asia/Ho_Chi_Minh")
SENT, RECEIVED = 1796472000.0, 1796472004.0              # a 4 s remote call: +/- 2 s
MIDPOINT = (SENT + RECEIVED) / 2
REFERENCE = {"server": "dc1", "offset_seconds": 0.0, "round_trip_seconds": 0.0}


def _utc(epoch):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")


def _metric(code):
    return next(m for m in load_metric_definitions(shipped_config("metric_definitions.json")) if m.metric_code == code)


# --------------------------------------------------------------------------- the verdict
@pytest.mark.parametrize("seconds, status", [(6.0, "OK"), (-6.9, "OK"), (7.5, "WARNING"), (63.0, "CRITICAL")])
def test_a_wide_reading_is_graded_on_what_is_beyond_its_window(seconds, status):
    rows = clock_check.grade(server_utc=_utc(MIDPOINT + seconds), sent_at=SENT, received_at=RECEIVED,
                             reference=REFERENCE, reference_named=True, utc_offset_minutes=420, time_zone="x",
                             beyond_uncertainty=True, **POLICY)
    assert rows[0]["status"] == status
    assert "beyond that" in rows[0]["message"]


def test_a_sql_reading_is_still_graded_on_the_whole_difference():
    rows = clock_check.grade(server_utc=_utc(MIDPOINT + 6.0), sent_at=SENT, received_at=RECEIVED,
                             reference=REFERENCE, reference_named=True, utc_offset_minutes=420, time_zone="x", **POLICY)
    assert rows[0]["status"] == "WARNING"


def test_a_local_time_is_read_in_the_zone_given():
    assert clock_check.local_to_utc("2026-12-09 12:00:00", 420) == "2026-12-09 05:00:00.000000"
    assert clock_check.local_to_utc("2026-12-09 12:00:00", None) is None


# --------------------------------------------------------------------------- metric-batch times both calls
def test_an_os_script_is_timed_around_its_whole_run(monkeypatch):
    monkeypatch.setattr(metric_batch.remote_exec, "run_script", lambda *a, **k: SimpleNamespace(
        exit_code=0, stdout='[{"server_utc": "x"}]', stderr="", duration_seconds=1.0))
    monkeypatch.setattr(ntp_client, "first_answer", lambda servers, timeout: {"server": servers[0], "offset_seconds": 0.1})
    answer = metric_batch._script({"script": "x", "clock": {"reference": ["dc1"]}}, {})
    assert answer["clock"]["sent_at"] <= answer["clock"]["received_at"]
    assert answer["clock"]["reference"]["server"] == "dc1" and answer["clock"]["around"] == "call"
    assert "clock" not in metric_batch._script({"script": "x"}, {})


def test_the_8i_bridge_call_is_timed_login_and_all(monkeypatch):
    monkeypatch.setattr(metric_batch.sql_access_rules, "is_legacy", lambda access: True)
    monkeypatch.setattr(metric_batch.oracle_bridge, "run_bridge_query",
                        lambda **k: [{"SERVER_LOCAL": "2026-12-09 12:00:00"}])
    monkeypatch.setattr(ntp_client, "first_answer", lambda servers, timeout: {"server": "dc1", "offset_seconds": 0.0})
    answer = metric_batch._sql({"sql": "SELECT 1", "clock": {"reference": ["dc1"]}},
                               {"sql_access": {"mode": "legacy"}}, {})
    assert answer["rows"] and answer["clock"]["sent_at"] <= answer["clock"]["received_at"]
    assert answer["clock"]["around"] == "call", "login and all"


# --------------------------------------------------------------------------- the grader grades them
def _host():
    return MetricTarget(target_id="H/OS", server_id="H", ip="192.0.2.10", db_type="", db_name="", credential_name="",
                        platform="windows")


def test_os_clock_grades_the_script_s_row_beyond_the_session_window(monkeypatch):
    monkeypatch.setattr(collector, "_CLOCK_REFERENCE", [("dc1",)])
    metric = _metric("OS_CLOCK")
    prepared = collector._graded(metric, _host(), {"id": "OS_CLOCK", "kind": "script"},
                                 lambda answer: (collector._command_execution(answer).rows,
                                                 collector._command_execution(answer)))
    assert prepared.item["clock"]["reference"] == ["dc1"]
    stdout = json.dumps([{"server_utc": _utc(MIDPOINT + 6.5), "utc_offset_minutes": 420, "time_zone": "SE Asia"}])
    answer = {"exit_code": 0, "stdout": stdout, "stderr": "", "duration_seconds": 4.0,
              "clock": {"sent_at": SENT, "received_at": RECEIVED, "around": "call", "reference": REFERENCE}}
    rows, meta = prepared.interpret({**answer, "then": metric_batch._local(prepared.then(answer))})
    assert [r["metric_item"] for r in rows] == ["clock_offset", "time_zone"] and meta.rows == rows
    assert rows[0]["status"] == "OK" and rows[0]["metric_value"] == "6.500"
    assert meta.raw_stdout == stdout, "the script's own output is what the row records"


def _zone_reads(zone, *, state="ok"):
    reads = [] if zone is None else [{"collected_at": "2026-12-09T04:00:00Z", "items": {
        "time_zone": {"result_id": 4711, "metric_code": "OS_CLOCK", "target_id": "H/OS", "metric_value": zone}}}]
    return {"state": state if reads or state != "ok" else "none", "metric_code": "OS_CLOCK", "target": "same_server",
            "reads": reads, **({"error": "OperationalError: gone"} if state == "store_error" else {})}


def _eight_i(zone, *, state="ok"):
    local = _utc(MIDPOINT + 420 * 60 + 70)[:19]           # the host's local time, 70 s fast
    reading = {"rows": [{"server_local": local}],
               "window": {"sent_at": SENT, "received_at": RECEIVED, "around": "call"},
               "reference": {"servers": ["dc1"], "answer": REFERENCE}, "display_zone": "Asia/Ho_Chi_Minh"}
    return clock_check.evaluate(reading, _zone_reads(zone, state=state), {})


def test_an_8i_sysdate_is_read_in_the_zone_its_host_s_os_reported():
    rows = _eight_i("420")
    assert rows[0]["status"] == "CRITICAL" and float(rows[0]["metric_value"]) == pytest.approx(70.0, abs=0.01)
    assert "OS_CLOCK" in rows[1]["message"]
    for row in rows:
        assert "source_metric=OS_CLOCK, source_ids=4711, source_at=2026-12-09T04:00:00Z" in row["message"], \
            "a row made with a stored read names it"


def test_an_8i_sysdate_with_no_os_zone_yet_is_said_not_guessed():
    rows = _eight_i(None)
    assert rows[0]["status"] == "NO_DATA" and "zone is not known yet" in rows[0]["message"]
    assert "no OS_CLOCK time_zone on this server yet" in rows[0]["message"]


def test_an_8i_sysdate_whose_store_did_not_answer_says_so():
    rows = _eight_i(None, state="store_error")
    assert rows[0]["status"] == "NO_DATA" and "the store could not answer (OperationalError: gone)" in rows[0]["message"]


def test_instance_clock_is_handed_the_servers_newest_os_zone_through_store_reads():
    reads = _metric("INSTANCE_CLOCK").store_reads
    assert reads is not None and (reads["metric_code"], reads["target"], reads["items"]) == (
        "OS_CLOCK", "same_server", ["time_zone"])
    assert reads["reads"] == 1 and set(reads["statuses"]) == {"OK", "LOGGING"}


def test_a_graded_metric_hands_its_store_reads_to_the_grader_not_to_the_host(monkeypatch):
    monkeypatch.setattr(collector, "_STORE_READER", [None])
    metric = _metric("INSTANCE_CLOCK")
    target = MetricTarget(target_id="H/oracle/LBR", server_id="H", ip="192.0.2.10", db_type="oracle", db_name="",
                          credential_name="")
    prepared = collector._graded(metric, target, {"id": "INSTANCE_CLOCK", "kind": "sql"},
                                 lambda answer: (list(answer["rows"]), None))
    follow = prepared.then({"rows": [{"server_local": "2026-12-09 12:00:00"}], "clock": {}})
    handed = json.loads(follow["env"][collector.STORE_READS_ENV])
    assert handed["metric_code"] == "OS_CLOCK" and handed["state"] == "store_error"
    assert collector.STORE_READS_ENV not in prepared.item.get("env", {})


# --------------------------------------------------------------------------- the definitions and the scripts
def test_os_clock_runs_hourly_on_every_os_and_8i_has_its_sql_reading():
    os_clock = _metric("OS_CLOCK")
    assert os_clock.collector_type == "cmd" and os_clock.interval_seconds == 3600
    files = {v.name: v.file for v in os_clock.variants}
    assert set(files) == {"windows_powershell", "windows_wmi_vbscript", "linux_bash"}
    assert all((COLLECTORS / f).is_file() for f in files.values())
    eight_i = next(v for v in _metric("INSTANCE_CLOCK").variants if v.max_major_version == 8)
    assert eight_i.supported and (COLLECTORS / eight_i.file).is_file()


def _contract(stdout):
    [row] = json.loads(stdout)
    assert clock_check.parse_utc(row["server_utc"]) is not None
    assert isinstance(row["utc_offset_minutes"], int) and row["time_zone"]


POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")


@pytest.mark.skipif(not POWERSHELL, reason="no PowerShell here")
def test_the_powershell_script_prints_one_row_in_the_clock_contract():
    out = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-File",
                          str(COLLECTORS / "os/windows/018_os_clock.ps1")], capture_output=True, text=True, timeout=60)
    _contract(out.stdout)


@pytest.mark.skipif(not shutil.which("cscript"), reason="no cscript here")
def test_the_wmi_vbscript_prints_the_same_row():
    out = subprocess.run(["cscript", "//nologo", str(COLLECTORS / "os/windows_wmi/018_os_clock.vbs")],
                         capture_output=True, text=True, timeout=60)
    _contract(out.stdout)


@pytest.mark.skipif(not shutil.which("bash"), reason="no bash here")
def test_the_bash_script_prints_the_same_row(tmp_path):
    runnable = tmp_path / "clock.sh"
    runnable.write_bytes((COLLECTORS / "os/linux/018_os_clock.sh").read_bytes().replace(b"\r\n", b"\n"))
    out = subprocess.run([shutil.which("bash"), str(runnable)], capture_output=True, text=True, timeout=60)
    _contract(out.stdout)


def test_the_powershell_script_is_written_for_powershell_3():
    code = (COLLECTORS / "os/windows/018_os_clock.ps1").read_text(encoding="utf-8")
    assert "New-TemporaryFile" not in code and "::new(" not in code and "??" not in code
