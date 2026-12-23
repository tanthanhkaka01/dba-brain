"""The SLA page still answers by database engine, inside a page read by system.

The operator, 2026-10-02: the page was "extremely ugly, and above all not split by instance at
all". Its per-question headings listed SLI codes and nothing else - "AVAILABILITY_SUCCESS_RATIO:
STALE" sixteen times, with no way to tell which sixteen instances - and there was no answer to "is
PostgreSQL fine while SQL Server is not". On 2026-12-21 (ORD 552) the page was regrouped by system
(``test_the_sla_page_reads_by_system.py``); the engine question keeps its answer in the *By engine*
table, every instance names its engine, and what did not pass names both its instance and its engine.
"""

from __future__ import annotations

import re

from dbabrain.sla.models import SlaPolicyResult, SlaValidationSummary
from dbabrain.sla.publish import render_html


def _result(target_id, status="PASSED", *, policy_id="AVAIL", domain="availability",
            current_status="OK", actual=100.0) -> SlaPolicyResult:
    return SlaPolicyResult(
        policy_id=policy_id, name=policy_id, target_id=target_id, scope="instance",
        category=domain, domain=domain, status=status, objective_percent=99.0, actual_percent=actual,
        error_budget_percent=1.0, budget_consumed_percent=0.0, budget_remaining_percent=100.0,
        total_count=10, good_count=10, bad_count=0, no_data=False,
        window_hours=168, window_start="2026-09-25T00:00:00Z", window_end="2026-10-02T00:00:00Z",
        current_status=current_status,
    )


def _summary(results) -> SlaValidationSummary:
    return SlaValidationSummary(
        status="FAILED" if any(r.status == "FAILED" for r in results) else "PASSED",
        policy_count=2, result_count=len(results),
        passed_count=sum(1 for r in results if r.status == "PASSED"),
        at_risk_count=sum(1 for r in results if r.status == "AT_RISK"),
        failed_count=sum(1 for r in results if r.status == "FAILED"),
        no_data_count=sum(1 for r in results if r.status == "NO_DATA"),
        window_end="2026-10-02T00:00:00Z", results=tuple(results),
    )


ESTATE = [
    _result("ORA-1/oracle/SALES"),
    _result("MS-1/sqlserver/ERP"),
    _result("MS-1/sqlserver/ERP", "FAILED", policy_id="RECOVERABILITY", domain="recoverability",
            current_status="BAD", actual=72.1),
    _result("MS-2/sqlserver/HR"),
    _result("PG-1/postgresql/store"),
    _result("PG-1/postgresql/store", "NO_DATA", policy_id="RECOVERABILITY", domain="recoverability",
            current_status="", actual=0.0),
]


def _page(results=ESTATE) -> str:
    return render_html(_summary(results), recent_runs=[])


def _engine_table(page: str) -> str:
    return page[page.index("<h2>By engine"):page.index('<section class="sys"')]


def _row(table: str, label: str) -> str:
    start = table.index(f"<b>{label}</b>")
    return table[start:table.index("</tr>", start)]


def test_the_engine_table_lists_the_engines_in_the_engine_order():
    table = _engine_table(_page())
    assert table.index("SQL Server") < table.index("Oracle") < table.index("PostgreSQL")


def test_an_engine_row_counts_its_failures_and_what_is_bad_right_now():
    sql_row = _row(_engine_table(_page()), "SQL Server")
    assert "FAILED" in sql_row
    assert '<span class="crit-text">1</span>' in sql_row, "one failed check, one bad right now"
    assert '<td class="num-cell">2</td>' in sql_row, "two SQL Server instances"


def test_an_engine_where_everything_passes_reads_passed():
    oracle_row = _row(_engine_table(_page()), "Oracle")
    assert "PASSED" in oracle_row and "FAILED" not in oracle_row


def test_every_matrix_row_names_its_engine():
    page = _page()
    matrix = page[page.index('<table class="matrix">'):]
    for server, engine in (("MS-1", "SQL Server"), ("ORA-1", "Oracle"), ("PG-1", "PostgreSQL")):
        row = matrix[matrix.index(f">{server}</a>"):]
        assert row[:row.index("</tr>")].count(engine) == 1


def test_the_matrix_has_a_column_only_for_the_areas_that_have_checks():
    matrix = _page()
    assert "Availability" in matrix and "Backup &amp; recovery" in matrix
    assert "Capacity" not in matrix, "a column of dashes says nothing"


def test_a_matrix_cell_reads_the_measurement_not_the_float():
    page = _page()
    assert ">72.1%<" in page
    assert "72.10000" not in page


def test_what_did_not_pass_names_the_instance_and_the_engine_of_every_check():
    page = _page()
    attention = page[page.index('<details class="fold attn">'):]
    attention = attention[:attention.index("</details>")]
    assert "MS-1" in attention and "PG-1" in attention
    assert "SQL Server" in attention and "PostgreSQL" in attention
    assert "ORA-1" not in attention and "MS-2" not in attention
    assert attention.index("MS-1") < attention.index("PG-1"), "a failure sorts above a gap in data"


def test_with_nothing_failing_the_not_passing_table_says_so():
    page = _page([_result("MS-2/sqlserver/HR")])
    assert "Nothing - every check passed." in page


def test_every_instance_block_is_closed_until_it_is_asked_for():
    """"Open when anything did not pass" opened all 54 blocks of an estate where each had one
    finding (2026-12-21): a rule that opens everything hides nothing."""
    page = _page()
    assert 'id="inst-ms-1"' in page and 'id="inst-pg-1"' in page
    assert re.search(r'<details class="inst"[^>]*\sopen', page) is None


def test_every_instance_link_points_at_its_detail_block():
    page = _page()
    assert 'href="#inst-ms-1"' in page and 'id="inst-ms-1"' in page


def test_the_headline_states_how_many_instances_on_how_many_engines():
    assert "4 instances on 3 engines" in _page()
