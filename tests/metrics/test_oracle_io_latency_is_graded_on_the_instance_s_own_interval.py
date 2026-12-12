"""Oracle file latency from 10g is graded on the instance's own last interval, not on the average since startup.

`019_oracle_io_latency.sql` divides `v$filestat` counters kept since the instance started: after weeks of
uptime the figure cannot move, so a disk that went slow today stays OK, and reads and writes are mixed
(audits/20261211_audit_metrics_oracle_gap.md, gap 9). From 10g the instance keeps interval figures in
memory - `v$filemetric` (each file, the last 10 minutes) and `v$sysmetric` (the single-block read
latency of the last minute, 11g+) - and they are read in one collection: nothing is compared with an
earlier stored row. WARNING at 20 ms, CRITICAL at 50 ms (Oracle: under 10 ms is satisfactory), and only
when the interval had `min_reads` reads. The since-startup totals stay in the message for the report
pages, which difference stored rows on their own.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from dbabrain.lib.target_profile import TargetProfile, select_variant
from dbabrain.metrics.definitions import load_metric_definitions

ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle" / "019_oracle_io_latency_interval.sql"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _code() -> str:
    lines = [line for line in SQL.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--")]
    return re.sub(r"\s+", " ", " ".join(lines))


def _chosen(major: int) -> str:
    metric = next(m for m in load_metric_definitions(CATALOGUE) if m.metric_code == "PERFORMANCE_IO_LATENCY")
    chosen = select_variant([v for v in metric.variants if v.db_type == "oracle"],
                            TargetProfile(db_type="oracle", major_version=major))
    return chosen.path.name


def test_from_10g_the_interval_file_runs_and_before_it_the_since_startup_one():
    assert _chosen(10) == _chosen(19) == _chosen(23) == "019_oracle_io_latency_interval.sql"
    assert _chosen(9) == "019_oracle_io_latency.sql"
    assert _chosen(8) == "019_oracle_io_latency.sql"  # legacy_8i/, the same name


def test_a_file_is_graded_on_its_interval_read_time_and_only_with_enough_reads():
    code = _code()
    assert "LEFT JOIN v$filemetric fm ON fm.file_id = fs.file# AND fm.group_id = 7" in code
    assert "ROUND(fm.average_read_time * 10, 2) AS interval_read_ms" in code
    assert ("WHEN f.interval_read_ms IS NULL OR NVL(f.interval_reads, 0) < p.min_reads THEN 'OK' "
            "WHEN f.interval_read_ms >= p.critical_read_ms THEN 'CRITICAL' "
            "WHEN f.interval_read_ms >= p.warning_read_ms THEN 'WARNING'") in code


def test_the_single_block_latency_of_the_last_minute_is_its_own_row():
    code = _code()
    assert "metric_name = 'Average Synchronous Single-Block Read Latency' AND group_id = 2" in code
    assert "CAST('single_block_read_latency' AS varchar2(256))" in code


def test_the_since_startup_totals_stay_for_the_report_pages():
    code = _code()
    for key in ("', reads='", "', writes='", "', io_stall_read_ms='", "', io_stall_write_ms='", "', counters_since='"):
        assert key in code, key


def test_it_reads_no_store_and_no_pack_view():
    code = _code().lower()
    for word in ("dba_hist_", "v$active_session_history", "metric_results"):
        assert word not in code


def test_its_numbers_are_stated():
    metric = next(m for m in json.loads(CATALOGUE.read_text(encoding="utf-8"))["metrics"]
                  if m["metric_code"] == "PERFORMANCE_IO_LATENCY")
    variant = next(v for v in metric["variants"] if v.get("name") == "oracle_10g_plus_interval")
    assert variant["sql_settings"] == {"warning_read_ms": 20, "critical_read_ms": 50, "min_reads": 100}
