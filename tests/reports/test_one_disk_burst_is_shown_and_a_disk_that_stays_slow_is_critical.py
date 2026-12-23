"""One burst does not make a disk CRITICAL; a disk that stays slow does - from the counters to both pages (2.7.0.39).

On 2026-12-22 a server's disk card was CRITICAL for one 15-minute burst, by a rule of the page's own: it averaged the
last hour of ``PERFORMANCE_IO_LATENCY``'s counters over as few as 20 I/Os and held that to 50 ms, beside an interval
metric that had graded the same counters OK. The live 10-second sample did the same on 29 log writes. The operator's
item: *disk latency is CRITICAL only when it lasts - more than one interval - and on enough I/Os to matter; a single
burst is shown, not graded CRITICAL*.

So each case here is a file's counters as the collector stored them, run through the shipped definitions - the
interval metric on the store's own rows, the live sample through its grader - into the store, and read as a person
reads it: the server page and the fleet page. Both directions are held: hiding a disk that stays slow would be worse
than a false red.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest
from conftest import metric_run, shipped_config

from dbabrain.common import metric_batch
from dbabrain.db import DbaBrainStore
from dbabrain.lib.interval_rates import message_fields
from dbabrain.metrics import collector
from dbabrain.metrics.definitions import load_metric_definitions
from dbabrain.metrics.models import MetricResult, MetricTarget
from dbabrain.metrics.storage import MetricStore
from dbabrain.reports import server_report
from dbabrain.reports.inventory_health import build_inventory_health

UTC = dt.timezone.utc
SERVER, IP = "ACME-192-0-2-250", "192.0.2.250"
TARGET = MetricTarget(target_id=f"{SERVER}/sqlserver/PAYDB", server_id=SERVER, ip=IP, db_type="sqlserver", db_name="",
                      credential_name="", platform="windows")
COUNTERS, INTERVAL, SAMPLE = ("PERFORMANCE_IO_LATENCY", "SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL",
                              "PERFORMANCE_IO_LATENCY_INTERVAL")
#: ``metric_code`` of every definition file a node may start from or run.
DEFINITION_FILES = ["dbabrain/metrics/catalogue/metric_definitions.json", "data/metric_definitions.example.json"]
ROOT = Path(__file__).resolve().parents[2]


class Disk:
    """One data file's counters, read every 15 minutes, and what the pages make of them."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp, self.monkeypatch = tmp_path, monkeypatch
        self.now = dt.datetime.now(UTC).replace(microsecond=0)
        self.path = tmp_path / "store.sqlite"
        DbaBrainStore(self.path).initialize()
        self.store = MetricStore(self.path)
        self.definitions = {m.metric_code: m for m in load_metric_definitions(shipped_config("metric_definitions.json"))}
        self.runs, self.reads, self.stall = 0, 1_000_000, 2_000_000
        # The fleet page's overlay lists a server it has a database reading of.
        self._store("BACKUP_AGE", [{"metric_item": "PAYDB", "metric_value": "9", "metric_unit": "hours", "status": "OK",
                                    "message": "Last full/differential backup 9 hours ago"}], self.now)

    def _store(self, code: str, rows: list[dict], moment: dt.datetime) -> None:
        self.runs += 1
        self.store.insert_results(run_id=metric_run(self.store, self.runs), results=[MetricResult(
            target_id=TARGET.target_id, server_id=SERVER, ip=IP, db_type="sqlserver", db_name="PAYDB", metric_code=code,
            metric_item=row["metric_item"], metric_value=row["metric_value"], metric_unit=row["metric_unit"] or "",
            status=row["status"], importance=3, message=row["message"],
            collected_at=moment.strftime("%Y-%m-%dT%H:%M:%SZ")) for row in rows])

    def _engine(self, code: str, moment: dt.datetime, sampled: list[dict] | None = None) -> list[dict]:
        """``code`` as a collect pass at ``moment`` runs it: its store reads handed over, its own file grading."""
        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

        metric = self.definitions[code]
        with self.monkeypatch.context() as patch:
            patch.setattr(collector, "datetime", Clock)
            patch.setattr(collector, "_STORE_READER", [self.store])
            if sampled is None:
                prepared = collector._prepare(metric, TARGET, {})
                rows, _meta = prepared.interpret(metric_batch._local(prepared.item))
            else:
                prepared = collector._graded(metric, TARGET, {"id": code, "kind": "sql"},
                                             lambda answer: (list(answer["rows"]), None))
                answer = {"rows": sampled}
                rows, _meta = prepared.interpret({**answer, "then": metric_batch._local(prepared.then(answer))})
        return rows

    def hour(self, *intervals: tuple[int, float]) -> None:
        """The last reads, 15 minutes apart: each interval is (reads done, ms each)."""
        for step, (reads, ms) in enumerate([(0, 0), *intervals]):
            moment = self.now - dt.timedelta(minutes=15 * (len(intervals) - step), seconds=5)
            self.reads, self.stall = self.reads + reads, self.stall + int(reads * ms)
            self._store(COUNTERS, [{
                "metric_item": "PAYDB / ROWS / D:\\DATA\\PAYDB.mdf", "metric_value": "2.00", "metric_unit": "ms",
                "status": "LOGGING",
                "message": f"database=PAYDB, file_type=ROWS, avg_read_latency_ms=2.00, avg_write_latency_ms=1.00, "
                           f"reads={self.reads}, writes=1000, io_stall_read_ms={self.stall}, io_stall_write_ms=1000, "
                           "counters_since=2026-12-07 06:18:47, sample_enough=YES, file=D:\\DATA\\PAYDB.mdf"}], moment)
            after = moment + dt.timedelta(seconds=2)
            self._store(INTERVAL, self._engine(INTERVAL, after), after)

    def samples(self, *levels: tuple[str, float]) -> list[dict]:
        """The live 10-second samples of one log file, five minutes apart, the newest last."""
        rows: list[dict] = []
        for step, (level, ms) in enumerate(levels):
            moment = self.now - dt.timedelta(minutes=5 * (len(levels) - 1 - step))
            rows = self._engine(SAMPLE, moment, [{
                "metric_item": "PAYDB :: log", "metric_value": f"{ms:.2f}", "metric_unit": "ms", "status": level,
                "message": f"database=PAYDB, file_type=log, read_latency_ms=0.00, write_latency_ms={ms:.2f}, reads=0, "
                           "writes=29, sample_enough=YES, warning_ms=20.00, critical_ms=50.00"}])
            self._store(SAMPLE, rows, moment)
        return rows

    def server_page(self) -> dict:
        out = self.tmp / "pages"
        server_report.build_server_pages(
            sqlite_path=self.path, output_dir=out, stamp="20261222_120000", snapshot_date="2026-12-22", days=1,
            inventory_href="database-inventory.html",
            models=[{"ip": IP, "server_id": SERVER, "role": SERVER, "dbType": "sqlserver", "platform": "SQL Server 2019",
                     "status": "ok"}])
        return json.loads((out / server_report.series_file_name(SERVER)).read_text(encoding="utf-8"))

    def verdicts(self) -> dict[str, str]:
        """The worst of the disk's findings on each page, and its tile."""
        page = self.server_page()
        built = build_inventory_health(sqlite_path=str(self.path), output_dir=self.tmp, days=1)
        overlay = json.loads(Path(built["file"]).read_text(encoding="utf-8"))
        return {"tile": next(area["status"] for area in page["areas"] if area["key"] == "disk_latency"),
                "server page": _worst(page["problems"]), "fleet page": _worst(_groups(overlay))}


def _groups(value: object) -> list[dict]:
    """Every problem group of the overlay's one server."""
    if isinstance(value, dict):
        if isinstance(value.get("metric_problems"), list):
            return value["metric_problems"]
        return [group for part in value.values() for group in _groups(part)]
    return [group for part in value for group in _groups(part)] if isinstance(value, list) else []


def _worst(groups: list[dict]) -> str:
    found = [str(group.get("severity") or group.get("status")) for group in groups or []
             if group.get("code") in (COUNTERS, INTERVAL, SAMPLE)]
    return max(found, key=("OK", "WARNING", "CRITICAL").index, default="OK")


@pytest.fixture
def disk(tmp_path, monkeypatch):
    return Disk(tmp_path, monkeypatch)


def _all(status: str) -> dict[str, str]:
    return dict.fromkeys(("tile", "server page", "fleet page"), status)


def test_one_burst_in_the_hour_is_shown_and_grades_nothing(disk):
    """400 reads at 300 ms in one interval, 2 ms in the others: an hour's average over 50 ms, and it did not last."""
    disk.hour((400, 2), (400, 2), (400, 300), (400, 2))

    assert disk.verdicts() == _all("OK")
    [entry] = [item for item in disk.server_page()["series"] if item["code"] == COUNTERS]
    assert entry["last"] == 76.5, "the hour's figure is on the page"
    assert "shown, not graded" in entry["windowSummary"]


def test_a_burst_that_is_the_newest_interval_waits_for_the_next(disk):
    disk.hour((400, 2), (400, 2), (400, 2), (400, 300))
    assert disk.verdicts() == _all("OK")


def test_a_tiny_file_with_a_few_slow_reads_is_no_finding(disk):
    """30 reads a quarter of an hour, slow every time: too few for anybody to wait for."""
    disk.hour((30, 200), (30, 200), (30, 200), (30, 200))
    assert disk.verdicts() == _all("OK")


def test_a_disk_that_stays_slow_is_critical_on_both_pages(disk):
    disk.hour((400, 2), (400, 2), (400, 120), (400, 130))
    assert disk.verdicts() == _all("CRITICAL")


def test_a_disk_slow_for_two_intervals_past_the_warning_line_only_warns(disk):
    disk.hour((400, 2), (400, 2), (400, 30), (400, 130))
    assert disk.verdicts() == _all("WARNING")


def test_a_collector_that_grades_its_own_counters_is_read_by_the_grade_that_held(disk):
    """Oracle's does. Slow for most of the hour and fast in its last minute is a finding of the hour on both pages;
    one slow minute is not. The fleet page lists it though the newest row is OK."""
    def graded(*levels: str) -> None:
        for step, level in enumerate(levels):
            disk._store(COUNTERS, [{"metric_item": "PAYDB / ROWS / D:\\DATA\\PAYDB.mdf", "metric_value": "60.00",
                                    "metric_unit": "ms", "status": level, "message": "read_latency_ms=60.00"}],
                        disk.now - dt.timedelta(minutes=10 * (len(levels) - 1 - step), seconds=5))

    graded("CRITICAL", "CRITICAL", "CRITICAL", "CRITICAL", "OK")
    assert disk.verdicts()["server page"] == disk.verdicts()["fleet page"] == "CRITICAL"


def test_one_slow_ten_seconds_warns_and_says_it_was_one(disk):
    [row] = disk.samples(*[("OK", 1)] * 4, ("CRITICAL", 448))
    assert row["status"] == "WARNING"
    fields = message_fields(row["message"])
    assert (fields["sample_level"], fields["sustained"]) == ("CRITICAL", "1 of 2")
    assert disk.verdicts() == _all("WARNING")


def test_two_slow_samples_running_are_critical_though_the_first_was_stored_as_a_warning(disk):
    """The row before is read by the level of its own ten seconds, not by the grade that was made of it - or
    nothing could ever become CRITICAL."""
    [row] = disk.samples(*[("OK", 1)] * 4, ("CRITICAL", 210), ("CRITICAL", 448))
    assert row["status"] == "CRITICAL"
    assert disk.verdicts() == _all("CRITICAL")


def test_two_slow_samples_with_a_fast_one_between_did_not_last(disk):
    [row] = disk.samples(("CRITICAL", 210), ("OK", 1), ("CRITICAL", 448))
    assert row["status"] == "WARNING"


def test_the_first_sample_of_a_server_is_a_burst_until_the_second(disk):
    [row] = disk.samples(("CRITICAL", 448))
    assert row["status"] == "WARNING"


@pytest.mark.parametrize("name", DEFINITION_FILES)
def test_every_metric_is_handed_the_reads_its_own_patience_needs(name):
    """A metric told to hold a level for N readings and handed fewer can never be CRITICAL, and says nothing of it."""
    definitions = json.loads((ROOT / name).read_text(encoding="utf-8"))["metrics"]
    asked = {}
    for metric in definitions:
        env, reads = metric.get("collector_env") or {}, (metric.get("store_reads") or {}).get("reads")
        if "SUSTAIN_INTERVALS" in env:      # An interval is two reads.
            asked[metric["metric_code"]] = (reads, env["SUSTAIN_INTERVALS"] + 1)
        if "SUSTAIN_SAMPLES" in env:        # The newest sample is the metric's own.
            asked[metric["metric_code"]] = (reads, env["SUSTAIN_SAMPLES"] - 1)
    assert {INTERVAL, SAMPLE} <= set(asked)
    assert {code: pair for code, pair in asked.items() if pair[0] < pair[1]} == {}


@pytest.mark.parametrize("missing", ["SUSTAIN_SAMPLES", "BURST_AT_MOST"])
def test_a_sample_metric_that_does_not_state_its_patience_is_refused_by_the_fields_name(missing):
    from dbabrain.metrics.collectors.graders import sustained_latency

    env = {"SUSTAIN_SAMPLES": "2", "BURST_AT_MOST": "WARNING"}
    del env[missing]
    with pytest.raises(ValueError, match=missing):
        sustained_latency.grade({"rows": []}, {"state": "none"}, env)
