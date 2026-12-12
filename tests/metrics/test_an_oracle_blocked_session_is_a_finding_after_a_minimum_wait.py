"""An Oracle session blocked for a second is not a finding; one blocked for a minute is, and it is told once.

`v$session.blocking_session` is filled for every wait that has a holder - a row lock, but also 'log file
switch' or 'buffer busy waits' (Tanel Poder, session wait chains) - and LOCK_BLOCKING_SESSIONS was WARNING
on any of them at once, while INSTANCE_CONNECTIONS raised WARNING for the same episode a second time
(audits/20261211_audit_metrics_oracle_gap.md, section 4). Since 2.1.0:

* a blocked session is WARNING once it has waited `min_wait_seconds` (60), CRITICAL at
  `critical_wait_seconds` (300); a shorter wait is LOGGING - seen, paging nobody;
* 12c and later read `wait_time_micro` of a session in state WAITING (`seconds_in_wait` is deprecated from
  11g, 19c Reference) and name `final_blocking_session`, the head of the chain;
* INSTANCE_CONNECTIONS counts the blocked sessions in its message and grades none.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ORACLE = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _code(name: str) -> str:
    lines = [line for line in (ORACLE / name).read_text(encoding="utf-8").splitlines()
             if not line.lstrip().startswith("--")]
    return re.sub(r"\s+", " ", " ".join(lines))


def _oracle_variants() -> dict[str, dict]:
    metric = next(m for m in json.loads(CATALOGUE.read_text(encoding="utf-8"))["metrics"]
                  if m["metric_code"] == "LOCK_BLOCKING_SESSIONS")
    return {v["name"]: v for v in metric["variants"] if v["db_type"] == "oracle"}


@pytest.mark.parametrize("name, wait", [("009_oracle_blocking_sessions.sql", "s.seconds_in_wait"),
                                        ("009_oracle_blocking_sessions_12c.sql", "w.wait_seconds")])
def test_a_short_wait_is_logged_a_minute_warns_five_minutes_page(name, wait):
    code = _code(name)
    assert (f"WHEN {wait} >= p.critical_wait_seconds THEN 'CRITICAL' "
            f"WHEN {wait} >= p.min_wait_seconds THEN 'WARNING' ELSE 'LOGGING'") in code
    assert "max_wait_seconds=" in code  # the name the inventory page reads for every engine


def test_from_12c_the_wait_is_the_current_one_and_the_head_of_the_chain_is_named():
    code = _code("009_oracle_blocking_sessions_12c.sql")
    assert "ROUND(s.wait_time_micro / 1000000) AS wait_seconds" in code
    assert "AND s.state = 'WAITING'" in code
    assert "final_blocking_session=" in code
    assert "seconds_in_wait" not in code


def test_each_oracle_release_runs_one_file_with_the_numbers_stated():
    variants = _oracle_variants()
    assert variants["oracle_12c_plus"]["file"] == "oracle/009_oracle_blocking_sessions_12c.sql"
    assert variants["oracle_12c_plus"]["min_major_version"] == 12
    assert variants["oracle_9i_to_11g"]["max_major_version"] == 11
    for name in ("oracle_12c_plus", "oracle_9i_to_11g"):
        assert variants[name]["sql_settings"] == {"min_wait_seconds": 60, "critical_wait_seconds": 300}


def test_the_session_count_no_longer_grades_the_same_blocking_episode():
    code = _code("003_oracle_sessions.sql")
    assert "CAST('OK' AS varchar2(16)) AS status" in code
    assert "'WARNING'" not in code
    assert "blocked_sessions=" in code
