"""A PostgreSQL login without pg_monitor gets a row saying what it could not read, never 42501.

pg_ls_waldir(), pg_ls_tmpdir() and pg_ls_archive_statusdir() are granted to pg_monitor (or a
superuser). 2.1.0's POSTGRES_WAL_ARCHIVE guarded its call with has_function_privilege and a CASE, and
promised an OK row "archive_backlog=unread" - but PostgreSQL checks EXECUTE on every function of a plan
when the plan starts, a sub-select in a CASE branch that never runs included. ORD 535 FIX-01
(2026-12-14, a login without pg_monitor on 18.6): the statement failed with "permission denied for
function pg_ls_archive_statusdir (42501)" and the archiver row was lost with it; LOG_FILE_SPACE (007)
and STORAGE_TEMP_SPACE (008) had no guard at all. Each call is now made inside query_to_xml, from its
text: a query in a string is planned only when the branch calls it. Read on the 18 lab the same day,
in a rolled-back transaction with a role without pg_monitor: the 2.1.0 files failed 42501, these
answered an OK row each, and a superuser read the same figures as before.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

COLLECTORS = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors" / "postgresql"

GUARDED = {
    "007_postgresql_wal_space.sql": ("pg_ls_waldir", "'pg_wal=unread: the login may not run pg_ls_waldir() (grant pg_monitor)'"),
    "008_postgresql_temp_space.sql": ("pg_ls_tmpdir", "'temp_space=unread: the login may not run pg_ls_tmpdir() (grant pg_monitor), temp_file_limit_mb='"),
    "053_postgresql_wal_archive.sql": ("pg_ls_archive_statusdir", "'archive_backlog=unread: the login may not run pg_ls_archive_statusdir() (grant pg_monitor)'"),
}


def _code(name: str) -> str:
    sql = (COLLECTORS / name).read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", " ".join(line.split("--", 1)[0] for line in sql.splitlines()))


def _outside_strings(code: str) -> str:
    """The statement with every single-quoted literal blanked ('' inside one included)."""
    return re.sub(r"'(?:[^']|'')*'", "''", code)


@pytest.mark.parametrize("name", sorted(GUARDED))
def test_the_privileged_function_is_called_only_from_the_text_of_a_query_to_xml(name):
    function, _ = GUARDED[name]
    code = _code(name)
    assert f"{function}(" in code, "the collector still reads it"
    plain = _outside_strings(code)
    assert f"{function}(" not in plain.replace(f"has_function_privilege('{function}", ""), \
        f"{function}() called outside a string: its plan fails 42501 for a login without pg_monitor"
    assert "query_to_xml(" in plain


@pytest.mark.parametrize("name", sorted(GUARDED))
def test_the_right_is_asked_first_and_a_login_without_it_is_told_to_grant_pg_monitor(name):
    function, unread = GUARDED[name]
    code = _code(name)
    assert re.search(rf"has_function_privilege\('{function}\((oid)?\)', 'EXECUTE'\)", code)
    assert unread in code


def test_an_age_with_no_file_behind_it_is_none_not_zero():
    """GREATEST ignores a NULL, so GREATEST(0, NULL) was 0: "oldest_ready_age_seconds=0" for no
    .ready file at all, and "last_archived_age_seconds=0" for an archiver that never archived (seen
    on the lab while FIX-01 was read)."""
    code = _code("053_postgresql_wal_archive.sql")
    assert "CASE WHEN r.oldest IS NOT NULL THEN GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() - r.oldest)) END" in code
    assert "CASE WHEN last_archived_time IS NOT NULL THEN GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() - last_archived_time))" in code
