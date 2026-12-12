"""When more alert-log errors arrive than the cap, the newest are kept, and space errors are read at any level.

`017_oracle_alertlog_recent_critical.sql` capped its rows with `AND ROWNUM <= max_rows ORDER BY ... DESC`
in one query block. Oracle assigns ROWNUM before ORDER BY (SQL Language Reference, ROWNUM), so it kept
the first 50 lines in scan order - the oldest of the day - and dropped the newest exactly in a storm of
errors, which is when they matter (audits/20261211_audit_metrics_oracle_gap.md, section 4). The ordered
lines are now an inline view and the cap is taken outside it.

ADR also writes many ORA- lines at an informational level, and `message_level <= 2` alone would miss
"unable to extend" and "recovery area full": those codes are named and read at any level.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle" / "017_oracle_alertlog_recent_critical.sql"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _code() -> str:
    lines = [line for line in SQL.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--")]
    return re.sub(r"\s+", " ", " ".join(lines))


def test_the_cap_is_taken_after_the_newest_first_sort():
    code = _code()
    assert re.search(r"ORDER BY a\.originating_timestamp DESC \) WHERE ROWNUM <= \(SELECT max_rows FROM params\)", code)
    assert "AND ROWNUM" not in code


def test_space_and_archiver_errors_are_read_whatever_their_level():
    code = _code()
    assert ("(a.message_level <= 2 OR REGEXP_LIKE(a.message_text, "
            "'ORA-0*(257|1652|1653|1654|1688|1691|19809|16014|16038|4031)([^0-9]|$)'))") in code


def test_a_full_recovery_area_or_a_log_that_cannot_be_archived_is_critical():
    assert "ORA-0*(600|7445|1578|1110|4031|257|353|470|471|27102|19809|16014|16038)([^0-9]|$)') THEN 'CRITICAL'" in _code()


def test_the_window_and_the_cap_are_stated_in_the_definition():
    metric = next(m for m in json.loads(CATALOGUE.read_text(encoding="utf-8"))["metrics"]
                  if m["metric_code"] == "LOG_RECENT_CRITICAL")
    oracle = next(v for v in metric["variants"] if v.get("name") == "oracle_11g_plus")
    assert oracle["sql_settings"] == {"lookback_days": 1, "max_rows": 50}
