"""What Oracle flagged itself, and accounts still on the password Oracle shipped, are read.

Two gaps of audits/20261211_audit_metrics_oracle_gap.md:

* **ORACLE_SERVER_ALERTS** (gap 6): from 10g the database runs its own threshold engine, and what is still
  open is `dba_outstanding_alerts`, with Oracle's suggested action. Each open alert is WARNING - dbabrain's
  own metrics page on the same conditions, so this brings what they do not read without paging twice. After
  an upgrade Oracle leaves its tablespace thresholds NULL (off): that is said, at LOGGING.
* **SECURITY_ORACLE_ACCOUNT_POLICY** (gap 10): an OPEN account in `dba_users_with_defpwd` (11g+) is WARNING
  (CIS Oracle benchmark 4.1); on every release the profiles open accounts use are listed, LOGGING when
  there is no lock-out or no verify function - reported for the operator to decide. A limit of DEFAULT is
  read from the DEFAULT profile.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from dbabrain.lib.target_profile import TargetProfile, select_variant
from dbabrain.metrics.definitions import load_metric_definitions

ROOT = Path(__file__).resolve().parents[2]
ORACLE = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _code(path: Path) -> str:
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--")]
    return re.sub(r"\s+", " ", " ".join(lines))


def test_each_open_server_alert_is_a_warning_with_oracle_s_suggested_action():
    code = _code(ORACLE / "126_oracle_server_alerts.sql")
    assert "FROM dba_outstanding_alerts a" in code and "'WARNING' AS status" in code
    assert "', suggested_action=' ||" in code
    assert "'CRITICAL'" not in code


def test_tablespace_alerts_switched_off_by_an_upgrade_are_said():
    code = _code(ORACLE / "126_oracle_server_alerts.sql")
    assert ("WHERE t.metrics_name = 'Tablespace Space Usage' AND t.object_name IS NULL "
            "AND (t.warning_value IS NOT NULL OR t.critical_value IS NOT NULL)") in code
    assert "CAST('OFF' AS varchar2(64)), CAST('state' AS varchar2(32)), 'LOGGING'" in code


def test_an_open_account_on_a_default_password_is_a_warning():
    code = _code(ORACLE / "129_oracle_account_policy.sql")
    assert "FROM dba_users_with_defpwd w, dba_users u WHERE u.username = w.username AND u.account_status = 'OPEN'" in code
    assert "'account_status' AS metric_unit, 'WARNING' AS status" in code


@pytest.mark.parametrize("path", [ORACLE / "129_oracle_account_policy.sql",
                                  ORACLE / "legacy_8i" / "129_oracle_account_policy.sql"], ids=["11g", "8i"])
def test_a_profile_with_no_lock_out_or_no_verify_function_is_reported_not_graded(path):
    code = _code(path)
    assert ("DECODE(x.failed_login_attempts, 'UNLIMITED', 'LOGGING', "
            "DECODE(NVL(x.verify_function, 'NULL'), 'NULL', 'LOGGING', 'UNLIMITED', 'LOGGING', 'OK')) AS status") in code
    assert "DECODE(p.limit, 'DEFAULT', d.limit, p.limit)" in code
    if "legacy_8i" in str(path):
        # 8i refused the correlated count inside the GROUP BY (ORA-00979, 2026-12-11): a grouped view joins it.
        assert "GROUP BY profile) u WHERE u.profile = x.profile" in code
        assert "(SELECT COUNT(*) FROM dba_users u WHERE u.profile = p.profile" not in code
    else:
        assert "WHERE x.open_accounts > 0" in code


@pytest.mark.parametrize("major, name", [(8, "legacy_8i"), (10, "legacy_8i"), (11, "oracle"), (19, "oracle")])
def test_default_passwords_are_read_where_the_view_exists(major, name):
    metric = next(m for m in load_metric_definitions(CATALOGUE) if m.metric_code == "SECURITY_ORACLE_ACCOUNT_POLICY")
    chosen = select_variant(metric.variants, TargetProfile(db_type="oracle", major_version=major))
    assert chosen.path.parent.name == name
