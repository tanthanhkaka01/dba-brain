"""Every instance's clock is judged against one reference time - never against this node's clock.

On 2026-12-03 Hyper-V set the worker 192.0.2.115 back 58 s at 12:00Z, as it does every day: a run
straddling the step wrote a negative duration, the daemon stopped, and nothing in dbabrain noticed the
clock itself. The operator, 2026-12-04 (1.505): *from 2.1 dbabrain checks the server time of every
instance, and there must be one reference time to judge which instances run on the wrong time (in
dbabrain's time zone)* - once an hour, WARNING at 5 s, CRITICAL at 60 s, a different time zone
information only.

The reference is NTP (``config.json`` ``clock.reference``), the node's offset from it measured in the
same breath as the statement: a node 58 s slow must not read every instance as 58 s fast. Since 2.1.0 the
grading is the metric's own file, ``collectors/graders/clock.py``, run on this node with what it measured
(catalog ``grader``, rules R58) - it was ``lib/clock_check.py`` called by the engine.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from dbabrain.common import metric_batch, ntp_client
from dbabrain.lib.config import parse_config
from dbabrain.metrics import collector
from conftest import shipped_config

GRADER = Path(collector.__file__).resolve().parent / "collectors" / "graders" / "clock.py"


def _grader_module():
    spec = importlib.util.spec_from_file_location("clock_grader", GRADER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


clock_check = _grader_module()

POLICY = dict(warning_seconds=5.0, critical_seconds=60.0, display_offset_minutes=420, display_zone="Asia/Ho_Chi_Minh")
SENT, RECEIVED = 1796472000.000, 1796472000.010          # 2026-12-05T12:00:00Z, a 10 ms statement


def _grade(server_epoch, *, reference=None, named=True, zone_minutes=420, zone="SE Asia Standard Time"):
    server = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(server_epoch)) + f".{int(round((server_epoch % 1) * 1e6)):06d}"
    return clock_check.grade(server_utc=server, sent_at=SENT, received_at=RECEIVED, reference=reference,
                             reference_named=named, utc_offset_minutes=zone_minutes, time_zone=zone, **POLICY)


# --------------------------------------------------------------------------- the verdict
def test_a_slow_node_does_not_make_every_instance_fast():
    """The worker at 12:00Z: 58 s behind the reference. An instance whose clock is right reads 58 s
    ahead of the node - and is graded OK, because the node's offset is measured, not assumed."""
    midpoint = (SENT + RECEIVED) / 2
    right_instance = midpoint + 58.0                       # the true time, as an honest server reads it
    rows = _grade(right_instance, reference={"server": "dc1", "offset_seconds": 58.0, "round_trip_seconds": 0.002})
    offset = rows[0]
    assert offset["metric_item"] == "clock_offset" and offset["status"] == "OK"
    assert abs(float(offset["metric_value"])) < 0.01
    assert "This node's own clock is 58.000 s behind the reference." in offset["message"]


@pytest.mark.parametrize("seconds, status", [(0.003, "OK"), (4.9, "OK"), (5.0, "WARNING"), (-12.0, "WARNING"),
                                             (60.0, "CRITICAL"), (-75.0, "CRITICAL")])
def test_an_offset_grades_at_five_and_sixty_seconds_either_way(seconds, status):
    midpoint = (SENT + RECEIVED) / 2
    rows = _grade(midpoint + seconds, reference={"server": "dc1", "offset_seconds": 0.0, "round_trip_seconds": 0.002})
    assert rows[0]["status"] == status and float(rows[0]["metric_value"]) == pytest.approx(seconds, abs=0.002)


def test_the_message_shows_both_times_in_dbabrains_zone_and_says_ahead_or_behind():
    midpoint = (SENT + RECEIVED) / 2
    message = _grade(midpoint + 58.0, reference={"server": "dc1", "offset_seconds": 0.0, "round_trip_seconds": 0.0})[0]["message"]
    assert "reference 2026-12-05 19:00:00 +07:00 (dc1), server 2026-12-05 19:00:58 +07:00" in message
    assert "+58.000 s, 58.000 s ahead of the reference" in message


def test_a_difference_inside_the_readings_uncertainty_is_not_drift():
    midpoint = (SENT + RECEIVED) / 2
    message = _grade(midpoint + 0.004, reference={"server": "dc1", "offset_seconds": 0.0, "round_trip_seconds": 0.004})[0]["message"]
    assert "within the reading's uncertainty" in message


def test_no_reference_configured_is_a_state_and_grades_nothing():
    midpoint = (SENT + RECEIVED) / 2
    row = _grade(midpoint + 90.0, reference=None, named=False)[0]
    assert row["status"] == "LOGGING" and "no clock reference configured (config.json clock.reference)" in row["message"]


def test_a_reference_that_did_not_answer_is_said_and_grades_nothing():
    midpoint = (SENT + RECEIVED) / 2
    row = _grade(midpoint + 90.0, reference={"error": "no reference server answered",
                                             "tried": [{"server": "dc1", "error": "TimeoutError: timed out"}]})[0]
    assert row["status"] == "LOGGING" and "dc1: TimeoutError: timed out" in row["message"]


def test_a_time_that_cannot_be_read_is_no_data():
    rows = clock_check.grade(server_utc="garbage", sent_at=SENT, received_at=RECEIVED, reference=None,
                             reference_named=False, utc_offset_minutes=0, time_zone="", **POLICY)
    assert rows[0]["status"] == "NO_DATA"


def test_another_time_zone_is_information_only():
    midpoint = (SENT + RECEIVED) / 2
    utc = _grade(midpoint, reference=None, named=False, zone_minutes=0, zone="UTC")[1]
    same = _grade(midpoint, reference=None, named=False)[1]
    assert utc["metric_item"] == "time_zone" and utc["status"] == "LOGGING"
    assert "server zone +00:00 (UTC), dbabrain shows +07:00 (Asia/Ho_Chi_Minh) - information only." in utc["message"]
    assert same["status"] == "OK"


# --------------------------------------------------------------------------- NTP
def _reply(request: bytes, *, ahead: float, leap: int = 0, stratum: int = 2) -> bytes:
    now = time.time() + ahead
    stamp = ntp_client._to_ntp(now)
    packet = bytearray(48)
    packet[0] = (leap << 6) | (4 << 3) | 4
    packet[1] = stratum
    packet[24:32] = request[40:48]                          # the origin: the client's transmit time
    packet[32:40] = stamp
    packet[40:48] = stamp
    return bytes(packet)


@pytest.fixture()
def ntp_server():
    """A reference on localhost, 30 s ahead of this machine's clock."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(5)

    def serve():
        try:
            request, peer = sock.recvfrom(512)
            sock.sendto(_reply(request, ahead=30.0), peer)
        except OSError:
            pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    yield f"127.0.0.1:{sock.getsockname()[1]}"
    sock.close()


def test_the_node_reads_its_offset_from_the_first_reference_that_answers(ntp_server):
    closed = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    closed.bind(("127.0.0.1", 0))
    dead = f"127.0.0.1:{closed.getsockname()[1]}"
    closed.close()
    answer = ntp_client.first_answer([dead, ntp_server], timeout=1.0)
    assert answer["server"] == ntp_server and answer["offset_seconds"] == pytest.approx(30.0, abs=0.5)
    assert [one["server"] for one in answer["tried"]] == [dead], "the nearest first, the next when it is silent"


@pytest.mark.parametrize("leap, stratum, words", [(3, 2, "not synchronised"), (0, 0, "kiss of death")])
def test_a_server_that_is_no_reference_is_refused(leap, stratum, words):
    request = bytearray(48)
    with pytest.raises(ValueError, match=words):
        ntp_client.parse_reply(_reply(bytes(request), ahead=0, leap=leap, stratum=stratum), sent=time.time(),
                               received=time.time())


def test_none_named_says_so():
    assert ntp_client.first_answer([]) == {"error": "no reference server named", "tried": []}


# --------------------------------------------------------------------------- metric-batch and the metric
def test_metric_batch_times_the_statement_alone_and_reads_the_reference(monkeypatch):
    order = []
    connection = SimpleNamespace(cursor=lambda: None, close=lambda: order.append("close"))
    monkeypatch.setattr(metric_batch, "_connect", lambda *a, **k: order.append("connect") or connection)

    def execute(cursor, sql, **_k):
        order.append("execute")
        return [{"columns": ["server_utc"], "rows": [["2026-12-05 12:00:00.000000"]], "truncated": False}], 0, None

    monkeypatch.setattr(metric_batch.sql_run, "execute_capture", execute)
    monkeypatch.setattr(ntp_client, "first_answer", lambda servers, timeout: order.append("ntp") or
                        {"server": servers[0], "offset_seconds": 0.5, "round_trip_seconds": 0.01, "tried": []})
    answer = metric_batch._sql({"sql": "SELECT 1", "clock": {"reference": ["dc1", "pool"]}},
                               {"db_type": "sqlserver"}, {})
    assert order == ["connect", "execute", "close", "ntp"], "the login is outside the timed statement"
    clock = answer["clock"]
    assert clock["sent_at"] <= clock["received_at"] and clock["reference"]["server"] == "dc1"
    assert clock["around"] == "statement", "the grader is told how wide the reading is, never left to infer it"
    plain = metric_batch._sql({"sql": "SELECT 1"}, {"db_type": "sqlserver"}, {})
    assert "clock" not in plain, "every other metric's answer is as it was"


def test_the_clock_metric_asks_for_the_configured_reference_and_its_grader_writes_two_rows(monkeypatch):
    """Through the engine: the item asks metric-batch for the configured reference, the grader is a file run
    on this node with the reading handed over (``DBABRAIN_READING``), and its rows are the metric's."""
    from dbabrain.metrics.definitions import load_metric_definitions
    from dbabrain.metrics.models import MetricTarget

    [metric] = [m for m in load_metric_definitions(shipped_config("metric_definitions.json")) if m.metric_code == "INSTANCE_CLOCK"]
    monkeypatch.setattr(collector, "_CLOCK_REFERENCE", [("dc1.example", "pool.example")])
    target = MetricTarget(target_id="H/sqlserver/MSSQL", server_id="H", ip="192.0.2.10", db_type="sqlserver",
                          db_name="", credential_name="")
    prepared = collector._graded(metric, target, {"id": "INSTANCE_CLOCK", "kind": "sql"},
                                 lambda answer: (list(answer["rows"]), None))
    assert prepared.item["clock"] == {"reference": ["dc1.example", "pool.example"], "timeout_seconds": 2.0}
    answer = {"rows": [{"server_utc": "2026-12-05 12:01:10.005000", "utc_offset_minutes": 420,
                        "time_zone": "SE Asia Standard Time"}],
              "clock": {"sent_at": SENT, "received_at": RECEIVED, "around": "statement",
                        "reference": {"server": "dc1.example", "offset_seconds": 0.0, "round_trip_seconds": 0.001}}}
    follow = prepared.then(answer)
    assert follow["kind"] == "local" and Path(follow["path"]) == GRADER
    assert follow["env"]["CLOCK_WARNING_SECONDS"] == "5" and follow["env"]["CLOCK_CRITICAL_SECONDS"] == "60"
    rows, _meta = prepared.interpret({**answer, "then": metric_batch._local(follow)})
    assert [r["metric_item"] for r in rows] == ["clock_offset", "time_zone"]
    assert rows[0]["status"] == "CRITICAL" and rows[0]["metric_value"] == "70.000"


def test_a_clock_that_read_nothing_or_failed_is_not_graded():
    from dbabrain.metrics.definitions import load_metric_definitions
    from dbabrain.metrics.models import MetricTarget

    [metric] = [m for m in load_metric_definitions(shipped_config("metric_definitions.json")) if m.metric_code == "OS_CLOCK"]
    target = MetricTarget(target_id="H/OS", server_id="H", ip="192.0.2.10", db_type="", db_name="",
                          credential_name="")

    def read(answer):
        if answer.get("error"):
            raise RuntimeError(answer["error"]["message"])
        return list(answer["rows"]), None

    prepared = collector._graded(metric, target, {"id": "OS_CLOCK", "kind": "script"}, read)
    assert prepared.then({"rows": []}) is None and prepared.interpret({"rows": []}) == ([], None)
    assert prepared.then({"error": {"message": "WinRM refused"}}) is None
    with pytest.raises(RuntimeError, match="WinRM refused"):
        prepared.interpret({"error": {"message": "WinRM refused"}})


def test_the_grader_reads_its_levels_from_its_environment():
    reading = {"rows": [{"server_utc": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(SENT + 3)) + ".005000",
                         "utc_offset_minutes": 0, "time_zone": "UTC"}],
               "window": {"sent_at": SENT, "received_at": RECEIVED, "around": "statement"},
               "reference": {"servers": ["dc1"], "answer": {"server": "dc1", "offset_seconds": 0.0}},
               "display_zone": "UTC"}
    assert clock_check.evaluate(reading, None, {})[0]["status"] == "OK", "5 s is the file's own fallback"
    assert clock_check.evaluate(reading, None, {"CLOCK_WARNING_SECONDS": "2"})[0]["status"] == "WARNING"


# --------------------------------------------------------------------------- configuration
def _config(tmp_path, clock):
    raw = {"app_name": "dbabrain", "timezone": "UTC", "log_dir": "logs", "runtime_dir": "runtime", **clock}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    return path, raw


def test_the_reference_is_named_in_config_and_there_is_no_default(tmp_path):
    path, raw = _config(tmp_path, {"clock": {"reference": ["dc1.example.local", "pool.ntp.org"]}})
    assert parse_config(raw, base_dir=tmp_path).clock_reference == ("dc1.example.local", "pool.ntp.org")
    path, raw = _config(tmp_path, {})
    assert parse_config(raw, base_dir=tmp_path).clock_reference == ()
    path, raw = _config(tmp_path, {"clock": {"reference": "dc1"}})
    with pytest.raises(ValueError, match="clock.reference must be a list"):
        parse_config(raw, base_dir=tmp_path)


# --------------------------------------------------------------------------- the host's time service
# OS_TIME_SYNC grades the host side of the plan (section 3): a time service that keeps nothing is WARNING
# while the offset is still small - that is how a drift starts.
_OS = Path(metric_batch.__file__).resolve().parents[1] / "metrics" / "collectors" / "os"
BASH = shutil.which("bash")

# Functions, not files on PATH: they win over a chronyc installed here, and `command -v timedatectl`
# is made to fail so the chrony branch is the one read on any machine.
FAKE_CHRONY = """command() { if [ "$1" = "-v" ] && [ "$2" = "timedatectl" ]; then return 1; fi; builtin command "$@"; }
chronyc() { printf 'Reference ID    : 00000000 ()\nStratum         : 0\nLeap status     : %s\n' "$FAKE_LEAP"; }
"""


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("leap, status", [("Normal", "OK"), ("Not synchronised", "WARNING")])
def test_a_chrony_host_that_answers_but_is_not_synchronised_warns(tmp_path, leap, status):
    runnable = tmp_path / "time_sync.sh"
    runnable.write_bytes(FAKE_CHRONY.encode() + (_OS / "linux" / "008_os_time_sync.sh").read_bytes().replace(b"\r\n", b"\n"))
    out = subprocess.run([BASH, str(runnable)], capture_output=True, env={**os.environ, "FAKE_LEAP": leap}, timeout=60)
    [row, _steps] = json.loads(out.stdout.decode("utf-8"))
    assert row["status"] == status and leap in row["message"]


def _steps(lines):
    done = subprocess.run([BASH, (_OS / "linux" / "008_os_time_sync.sh").as_posix()], capture_output=True, env={**os.environ, "TIME_LINES": lines}, timeout=60)
    return json.loads(done.stdout.decode("utf-8"))[1]


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_a_clock_that_is_set_back_once_a_day_is_read_from_the_time_services_log():
    """192.0.2.115: 70 to 77 s back at 12:00Z every day and right again within minutes; a read each hour had met two of the last four."""
    row = _steps("1798545600.1 h chronyd[7]: Backward time jump detected!\n1798545660.2 h chronyd[7]: System clock wrong by 76.906818 seconds\n"
                 "1798545700.3 h chronyd[7]: System clock wrong by -2.5 seconds\n1798545800.4 h chronyd[7]: System clock wrong by 0.000214 seconds")
    assert (row["metric_item"], row["metric_value"], row["status"]) == ("clock_steps", "76.9068", "LOGGING")
    assert "clock_steps=2, jumps=1" in row["message"] and "at=2026-12-29T12:01:00Z" in row["message"]


@pytest.mark.skipif(BASH is None, reason="needs bash")
def test_a_clock_nobody_set_has_no_step():
    assert (_steps("")["metric_value"], _steps("")["status"]) == ("0", "OK")


def test_a_windows_host_on_its_hardware_clock_warns_and_the_hypervisor_source_does_not():
    script = (_OS / "windows" / "008_os_time_sync.ps1").read_text(encoding="utf-8")
    assert "$freeRunning = $source -match 'Local CMOS Clock|Free-running System Clock'" in script
    assert "if ($exit -eq 0 -and $freeRunning) { $status = 'WARNING' }" in script
    assert "VM IC Time Synchronization Provider" not in script.split("$freeRunning =", 1)[1].split("\n", 1)[0]


def test_the_host_and_the_instance_clocks_are_read_every_hour():
    from dbabrain.metrics.definitions import load_metric_definitions

    every = {m.metric_code: m.interval_seconds for m in load_metric_definitions(shipped_config("metric_definitions.json"))}
    assert every["INSTANCE_CLOCK"] == every["OS_TIME_SYNC"] == 3600
