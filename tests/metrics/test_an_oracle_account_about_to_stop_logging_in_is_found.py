"""An Oracle account about to stop logging in - or stopped already - is found before the application is.

The operator, 2026-12-10: compare dbabrain with the well-known DB metrics and SRE practice and build
what is missing. Since 11g the DEFAULT profile expires a password after 180 days: an application
account created with it fails one morning with ORA-28001, after grace days whose ORA-28002 warning no
application reads. SECURITY_LOGIN_HEALTH had no Oracle variant at all ("not authored yet").

The Oracle variant reads dba_users from 8i to 26ai. Checked on 2026-12-11 against the 23ai lab and an
8i database with the real view replaced by made-up rows: expiring in 5 days, in grace, expired,
locked by failed logins named; expiring in 60 days, never expiring, and locked on purpose left out.
The first draft named every account with no expiry date at all: DECODE(SIGN(NULL), 1, ...) falls to
its default.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle" / "119_oracle_login_health.sql"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _definition(path: Path = CATALOGUE) -> dict:
    return next(m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]
                if m["metric_code"] == "SECURITY_LOGIN_HEALTH")


def _sql() -> str:
    statement = "\n".join(line for line in SQL.read_text(encoding="utf-8").splitlines()
                          if not line.lstrip().startswith("--"))
    return re.sub(r"\s+", " ", statement)


def test_oracle_has_a_login_health_variant_for_every_version():
    oracle = [v for v in _definition()["variants"] if v["db_type"] == "oracle"]
    assert oracle == [{"db_type": "oracle", "min_major_version": 0, "name": "oracle_all",
                       "file": "oracle/119_oracle_login_health.sql", "sql_settings": {"expiring_days": 14}}]
    assert SQL.is_file()
    assert "oracle" in _definition()["report_policy"]["action_by_db_type"]
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definition(copy) == _definition()
    upper = _sql().upper()
    assert " CASE " not in upper and not upper.lstrip().startswith("WITH"), "8i: DECODE, no CASE or WITH"


def test_each_kind_of_failing_account_is_named_and_a_locked_one_on_purpose_is_not():
    sql = _sql()
    # Classified once since 1.552: the summary and the account rows are two groupings of one view.
    assert sql.count("DECODE(INSTR(u.account_status, 'LOCKED(TIMED)'), 0,") == 1, "one classification"
    assert "GROUP BY k.r, DECODE(k.r, 0, NULL, a.username)" in sql
    for kind in ("'EXPIRED(GRACE)', 'password_grace'", "'EXPIRED', 'password_expired'", "'locked_by_failed_logins'"):
        assert sql.count(kind) >= 1, kind
    assert "'LOCKED'" not in sql and "EXPIRED & LOCKED" not in sql, "closed accounts fall out, by no name list"
    assert "WHERE k.r = 0 OR a.kind IS NOT NULL" in sql


def test_a_password_with_no_expiry_date_never_reads_as_expiring():
    sql = _sql()
    assert sql.count("DECODE(SIGN(NVL(u.expiry_date, SYSDATE + 36500) - (SYSDATE + p.expiring_days)), 1, NULL, "
                     "'password_expiring')") == 1
    assert "DECODE(SIGN(u.expiry_date" not in sql, "SIGN(NULL) falls to DECODE's default"


def test_the_window_is_14_days_and_the_summary_row_is_always_there():
    sql = _sql()
    assert sql.count("SELECT 14 AS expiring_days FROM dual ) p") == 1, "stated once: sql_settings expiring_days"
    assert "DECODE(k.r, 0, 'login_health :: summary'," in sql
    assert "WHERE k.r = 0 OR a.kind IS NOT NULL" in sql, "group 0 reads every account, so it is always there"
    assert "'WARNING'" in sql and "'CRITICAL'" not in sql, "review signals, WARNING-only as on SQL Server"
