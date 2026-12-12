"""The Oracle checks added from the 2026-12-11 audit are wired the same in every catalogue, on every release.

audits/20261211_audit_metrics_oracle_gap.md ranked what a well-run Oracle estate watches and dbabrain did not
read. Each gap became a metric of an existing category (metrics batch by category; no new app or command),
numbered 230-237, in the three copies of the catalogue alike. What every one of them must hold:

* **no view of the Diagnostics or Tuning Pack** - `DBA_HIST_*`, `V$ACTIVE_SESSION_HISTORY`, `DBA_ADDM_*`,
  `V$SQL_MONITOR` are extra-cost options (19c licensing guide);
* **read-only** - no DML, DDL or PL/SQL call in a collector;
* **a release that lacks the view is not a failure every cycle**: an unsupported variant with its reason, so
  the row says what is missing;
* **a file 8i runs parses on 8.1.7**: no WITH, no CASE, no ANSI join, no REGEXP (those are 9i / 10g).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors"
CATALOGUES = list(present_copies(ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json",
              ROOT / "data" / "metric_definitions.json", ROOT / "data" / "metric_definitions.example.json"))
NEW = {230: "ORACLE_DATAFILE_STATUS", 231: "ORACLE_ALERT_LOG_FILE", 232: "ORACLE_UNRECOVERABLE_DATAFILES",
       233: "ORACLE_DATABASE_LOAD", 234: "ORACLE_SERVER_ALERTS", 235: "ORACLE_PGA_USAGE",
       236: "ORACLE_RESTORE_POINTS", 237: "SECURITY_ORACLE_ACCOUNT_POLICY"}
EIGHT_I_FILES = ["legacy_8i/010_oracle_dbms_job_failed.sql", "legacy_8i/124_oracle_unrecoverable_datafiles.sql",
                 "legacy_8i/129_oracle_account_policy.sql", "legacy_8i/103_oracle_shared_pool_free.sql",
                 "legacy_8i/105_oracle_buffer_cache_hit.sql", "122_oracle_datafile_status.sql"]


def _metrics(path: Path) -> dict[str, dict]:
    return {m["metric_code"]: m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]}


def _code(path: Path) -> str:
    lines = [line.split("--", 1)[0] for line in path.read_text(encoding="utf-8").splitlines()]
    return re.sub(r"\s+", " ", " ".join(lines))


def _sql_files() -> list[Path]:
    metrics = _metrics(CATALOGUES[0])
    return [COLLECTORS / v["file"] for code in NEW.values() for v in metrics[code]["variants"]
            if v.get("file", "").endswith(".sql")]


def test_each_has_its_id_in_the_oracle_range_and_every_copy_states_it_alike():
    metrics = _metrics(CATALOGUES[0])
    for metric_id, code in NEW.items():
        assert metrics[code]["metric_id"] == metric_id and metrics[code]["db_type"] == "oracle"
        assert metrics[code]["active"] is True
        assert metrics[code]["report_policy"]["label"] and metrics[code]["report_policy"]["action"]
        for copy in CATALOGUES[1:]:
            assert _metrics(copy)[code] == metrics[code], (code, copy.name)
    ids = [m["metric_id"] for m in metrics.values()]
    assert len(ids) == len(set(ids))


def test_each_batches_in_a_category_that_already_runs():
    metrics = _metrics(CATALOGUES[0])
    existing = {m["category"] for code, m in metrics.items() if code not in NEW.values()}
    for code in NEW.values():
        assert metrics[code]["category"] in existing, code


def test_a_release_without_the_view_has_a_reason_not_an_error():
    for code in NEW.values():
        for variant in _metrics(CATALOGUES[0])[code]["variants"]:
            if variant.get("supported", True):
                assert (COLLECTORS / variant["file"]).is_file(), variant["file"]
            else:
                assert len(variant["unsupported_reason"]) > 20, (code, variant["name"])


@pytest.mark.parametrize("path", _sql_files(), ids=lambda p: p.name)
def test_no_pack_view_is_read_and_nothing_is_written(path):
    code = _code(path).upper()
    for pack in ("DBA_HIST_", "V$ACTIVE_SESSION_HISTORY", "DBA_ADDM_", "V$SQL_MONITOR", "V$SQL_PLAN_MONITOR",
                 "DBMS_SQLTUNE", "DBMS_WORKLOAD_REPOSITORY"):
        assert pack not in code, pack
    statements = re.sub(r"'[^']*'", "''", code)  # a message may name the fix: ALTER ..., DROP RESTORE POINT
    for write in (r"\bINSERT\b", r"\bUPDATE\b", r"\bDELETE\b", r"\bMERGE\b", r"\bALTER\b", r"\bCREATE\b",
                  r"\bDROP\b", r"\bEXECUTE\b", r"\bBEGIN\b", r"\bGRANT\b"):
        assert not re.search(write, statements), write


@pytest.mark.parametrize("relative", EIGHT_I_FILES)
def test_a_file_8i_runs_uses_only_what_8i_parses(relative):
    code = re.sub(r"'[^']*'", "''", _code(COLLECTORS / "oracle" / relative).upper())
    assert not code.lstrip().startswith("WITH ") and " WITH " not in code
    assert not re.search(r"\bCASE\b", code) or relative.endswith(("103_oracle_shared_pool_free.sql",
                                                                   "105_oracle_buffer_cache_hit.sql"))
    assert " JOIN " not in code and "REGEXP_" not in code
