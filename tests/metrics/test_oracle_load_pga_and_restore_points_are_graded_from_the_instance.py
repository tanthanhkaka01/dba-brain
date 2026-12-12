"""Oracle's load, its PGA and its guaranteed restore points are graded from what the instance keeps itself.

Three gaps of audits/20261211_audit_metrics_oracle_gap.md, each read in one collection from in-memory views
that are not in the Diagnostics Pack:

* **ORACLE_DATABASE_LOAD** (gap 5): Average Active Sessions - DB time over elapsed time, the single best
  measure of how busy the database is - from `v$sysmetric_history`'s 60-second figures, averaged over the
  last 15 minutes, against `cpu_count`: WARNING at 1 x, CRITICAL at 2 x. Not ASH, which is the pack's.
* **ORACLE_PGA_USAGE** (gap 7): from 12c, past `pga_aggregate_limit` Oracle ends the sessions using the most
  (ORA-04036) - WARNING at 80 %, CRITICAL at 90 % of it; a limit of 0 is none. The over-allocation count is
  since startup, so it is reported, never graded.
* **ORACLE_RESTORE_POINTS** (gap 8): a guaranteed restore point never ages out and keeps its flashback logs
  in the recovery area - WARNING from 7 days old.

Inside a PDB an instance-wide figure is not there: one LOGGING row says where it is read.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORACLE = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _code(name: str) -> str:
    lines = [line for line in (ORACLE / name).read_text(encoding="utf-8").splitlines()
             if not line.lstrip().startswith("--")]
    return re.sub(r"\s+", " ", " ".join(lines))


def _variants(code: str) -> dict[str, dict]:
    metric = next(m for m in json.loads(CATALOGUE.read_text(encoding="utf-8"))["metrics"] if m["metric_code"] == code)
    return {v["name"]: v for v in metric["variants"]}


def test_load_is_the_average_of_oracle_s_own_minutes_against_the_cpus():
    code = _code("125_oracle_database_load.sql")
    assert "FROM v$sysmetric_history m" in code and "m.metric_name = 'Average Active Sessions'" in code
    assert "AND m.end_time > SYSDATE - p.window_minutes / 1440" in code
    assert ("WHEN h.aas_avg >= p.critical_cpu_multiple * c.cpus THEN 'CRITICAL' "
            "WHEN h.aas_avg >= p.warning_cpu_multiple * c.cpus THEN 'WARNING'") in code
    assert "'LOGGING', 'not readable in this container" in code
    assert _variants("ORACLE_DATABASE_LOAD")["oracle_10g_plus"]["sql_settings"] == {
        "window_minutes": 15, "warning_cpu_multiple": 1, "critical_cpu_multiple": 2}


def test_pga_is_graded_against_its_limit_from_12c_and_only_reported_before():
    code = _code("127_oracle_pga_usage.sql")
    assert "WHEN NVL(l.limit_bytes, 0) = 0 THEN 'OK'" in code
    assert "WHEN s.allocated * 100 / l.limit_bytes >= p.critical_limit_pct THEN 'CRITICAL'" in code
    assert "CASE WHEN s.over_allocations > 0 THEN 'LOGGING' ELSE 'OK' END" in code
    older = _code("127_oracle_pga_usage_9i.sql")
    assert "pga_aggregate_limit=none before 12c" in older
    assert "'WARNING'" not in older and "'CRITICAL'" not in older
    variants = _variants("ORACLE_PGA_USAGE")
    assert variants["oracle_12c_plus"]["sql_settings"] == {"warning_limit_pct": 80, "critical_limit_pct": 90}
    assert (variants["oracle_9i_to_11g"]["min_major_version"], variants["oracle_9i_to_11g"]["max_major_version"]) == (9, 11)
    assert variants["oracle_8i"]["supported"] is False


def test_a_guaranteed_restore_point_kept_a_week_warns():
    code = _code("128_oracle_restore_points.sql")
    assert "WHERE r.guarantee_flashback_database = 'YES'" in code
    assert ("WHEN SYSDATE - CAST(r.time AS DATE) >= p.guaranteed_warning_days THEN 'WARNING' "
            "ELSE 'LOGGING'") in code
    assert "FROM v$flashback_database_log f CROSS JOIN v$database d WHERE d.flashback_on <> 'NO'" in code
    assert _variants("ORACLE_RESTORE_POINTS")["oracle_11g_plus"]["sql_settings"] == {"guaranteed_warning_days": 7}
