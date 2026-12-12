"""A Data Guard lag figure computed from redo received long ago is a warning, whatever it says.

`v$dataguard_stats` gives apply and transport lag; `011_oracle_dataguard_health.sql` graded the value and
never read DATUM_TIME. Oracle's reference: a DATUM_TIME that stops moving means the standby receives
nothing, and the lag figure is then stale - it can read 0 while the standby falls hours behind
(audits/20261211_audit_metrics_oracle_gap.md, section 4). Since 2.1.0 a lag row whose datum is
`datum_stale_warning_seconds` (900, MAA's 15 minutes) old is WARNING; a large lag stays CRITICAL first. A
DATUM_TIME in another shape is left unparsed, never an error.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle" / "011_oracle_dataguard_health.sql"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _code() -> str:
    lines = [line for line in SQL.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--")]
    return re.sub(r"\s+", " ", " ".join(lines))


def test_the_datum_age_is_read_only_from_the_shape_oracle_writes():
    assert ("WHEN REGEXP_LIKE(ds.datum_time, '^[0-9]{2}/[0-9]{2}/[0-9]{4} [0-9]{2}:[0-9]{2}:[0-9]{2}$') "
            "THEN ROUND((SYSDATE - TO_DATE(ds.datum_time, 'MM/DD/YYYY HH24:MI:SS')) * 86400) "
            "END AS datum_age_seconds") in _code()


def test_a_critical_lag_stays_critical_and_a_stale_one_warns_before_the_lag_warnings():
    code = _code()
    critical = code.index("s.lag_seconds >= p.transport_lag_critical_seconds THEN 'CRITICAL'")
    stale = code.index("WHEN s.datum_age_seconds >= p.datum_stale_warning_seconds THEN 'WARNING'")
    warning = code.index("s.lag_seconds >= p.apply_lag_warning_seconds THEN 'WARNING'")
    assert critical < stale < warning
    assert "datum_age_seconds=" in code and "stale: no redo received for" in code


def test_every_number_is_stated_in_the_definition():
    metric = next(m for m in json.loads(CATALOGUE.read_text(encoding="utf-8"))["metrics"]
                  if m["metric_code"] == "AVAILABILITY_DATABASE_HEALTH")
    oracle = next(v for v in metric["variants"] if v.get("name") == "oracle_11g_plus")
    assert oracle["sql_settings"] == {"apply_lag_critical_seconds": 3600, "apply_lag_warning_seconds": 900,
                                      "transport_lag_critical_seconds": 1800, "transport_lag_warning_seconds": 300,
                                      "datum_stale_warning_seconds": 900}
