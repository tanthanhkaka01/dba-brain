"""Oracle 9i reads its top waits without `wait_class`, which v$system_event gains only in 10g.

PERFORMANCE_WAIT_STATS's "9i_plus" file filtered on `wait_class <> 'Idle'`, so on a 9i target the metric failed with
ORA-00904 every collection (found 2026-12-11 by the interval-metrics work). 9i has its own file that leaves idle waits
out by name, as the 8i file does; 10g and later keep `wait_class`.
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


def _oracle_variants() -> list[dict]:
    metric = next(m for m in json.loads(CATALOGUE.read_text(encoding="utf-8"))["metrics"]
                  if m["metric_code"] == "PERFORMANCE_WAIT_STATS")
    return [v for v in metric["variants"] if v["db_type"] == "oracle"]


def _file_for(major: int) -> str:
    chosen = [v["file"] for v in _oracle_variants()
              if v["min_major_version"] <= major <= v.get("max_major_version", 99)]
    assert len(chosen) == 1, chosen
    return chosen[0]


def test_a_9i_target_runs_a_file_that_never_names_wait_class():
    assert _file_for(9) == "oracle/014_oracle_wait_stats_9i.sql"
    code = _code("014_oracle_wait_stats_9i.sql")
    assert "wait_class" not in code
    assert "time_waited_micro" in code and "SQL*Net%" in code


def test_10g_and_later_keep_the_wait_class_filter():
    for major in (10, 11, 19):
        assert _file_for(major) == "oracle/014_oracle_wait_stats.sql"
    assert "wait_class <> 'Idle'" in _code("014_oracle_wait_stats.sql")


def test_8i_keeps_its_own_file():
    assert _file_for(8) == "oracle/legacy_8i/014_oracle_wait_stats.sql"
