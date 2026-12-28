"""PostgreSQL's collectors name who holds and who waits, and for how long, as the server has it (2.10.0.17, .20, .24).

Each was tried on PostgreSQL 13, 16 and 18 with the state made on purpose, the old file beside the new one:

* a session that had worked for 12 seconds and then waited 4 read as *waiting 16 seconds* - a statement of ten minutes that
  waits for one second was CRITICAL. The wait's own start is pg_locks.waitstart, from 14 on;
* a VACUUM by hand was named as what holds the vacuum horizon, which it does not, and an autovacuum worker in ANALYZE, which
  does, was left out. A lost slot was named the oldest holder, while VACUUM removed the rows it was said to hold;
* a server that ended every session and recovered, one of its processes killed, had not restarted by its start time;
* a sequence at 97.79 % of its column's range was passed over in silence by a login that may not read it.

What only a server can answer is held here by the words of the file; the walk to the head of the queue is run, on made-up
pairs, for it is the file's own logic.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

PG = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors" / "postgresql"
HORIZON = "084_postgresql_vacuum_horizon.sql"
BLOCKING = "009_postgresql_blocking_sessions.sql"
RESTART = "082_postgresql_instance_restart.sql"


def _code(name: str) -> str:
    text = (PG / name).read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", " ".join(line.split("--", 1)[0] for line in text.splitlines()))


# ------------------------------------------------------------------------------------- the vacuum horizon

def test_the_workers_of_a_parallel_vacuum_are_left_out_with_their_leader():
    assert "v.pid::text = to_jsonb(a) ->> 'leader_pid'" in _code(HORIZON), "leader_pid is a column from 13 on"


def test_a_slot_vacuum_passes_over_is_no_holder():
    code = _code(HORIZON)
    slots = code[code.index("SELECT 'slot'"):code.index("SELECT 'prepared'")]
    assert "COALESCE(r.j ->> 'wal_status', '') <> 'lost'" in slots
    assert "COALESCE(r.j ->> 'conflicting', 'false') <> 'true'" in slots
    assert "r.j ->> 'invalidation_reason' IS NULL" in slots


def test_each_holder_says_whose_dead_rows_it_keeps():
    code = _code(HORIZON)
    assert "CASE WHEN s.xmin IS NULL THEN 'the system catalogs alone' ELSE 'every table' END" in code
    assert "WHEN a.backend_type = 'walsender' OR a.datname IS NULL THEN 'every table'" in code
    assert code.count("and the shared catalogs'") == 2, "a session's and a prepared transaction's: their own database"


# ------------------------------------------------------------------------------------- who waits, and how long

def test_a_wait_is_timed_from_its_own_start_and_before_14_says_what_was_timed():
    code = _code(BLOCKING)
    assert "min((to_jsonb(l) ->> 'waitstart')::timestamptz) AS wait_start" in code
    # NULL for a moment after the wait begins: 0 seconds, never the age of the query.
    assert ("CASE WHEN current_setting('server_version_num')::int >= 140000 THEN COALESCE(w.wait_start, clock_timestamp()) "
            "ELSE a.query_start END") in code
    assert "'the wait itself' ELSE 'the age of the query (before 14)'" in code
    assert "CASE WHEN t.wait_seconds >= params.critical_seconds THEN 'CRITICAL' ELSE 'WARNING' END" in code


@pytest.mark.parametrize("name", [BLOCKING, "025_postgresql_transaction_lock_holders.sql"])
def test_only_a_session_that_waits_for_a_lock_is_asked_who_blocks_it(name):
    code = _code(name)
    assert code.count("pg_blocking_pids(") == 1
    assert "WHERE NOT l.granted" in code


def _heads(*pairs: tuple[int, int]) -> dict[int, str]:
    """The file's own walk over ``(blocked, blocking)`` pairs, run in SQLite."""
    code = _code(BLOCKING)
    walk = code[code.index("chain AS ("):code.index("timed AS (")].strip().rstrip(",")
    walk = re.sub(r"string_agg\((.*?), ' ' ORDER BY c\.blocking_pid\)", r"group_concat(\1, ' ')", walk).replace("::text", "")
    server = sqlite3.connect(":memory:")
    server.execute("CREATE TABLE pairs (blocked_pid, blocking_pid)")
    server.executemany("INSERT INTO pairs VALUES (?, ?)", pairs)
    return dict(server.execute(f"WITH RECURSIVE {walk} SELECT blocked_pid, head_of_queue FROM heads"))


def test_the_head_of_the_queue_is_who_waits_for_nobody():
    assert _heads((3, 2), (2, 1)) == {2: "1", 3: "1"}


def test_a_waiter_behind_two_queues_has_both_heads():
    assert set(_heads((3, 1), (3, 2))[3].split()) == {"1", "2"}


def test_a_prepared_transaction_is_named_for_it_has_no_session_to_end():
    assert _heads((4, 0)) == {4: "prepared transaction"}
    assert "(a prepared transaction)" in _code(BLOCKING)


def test_sessions_that_wait_for_each_other_have_no_head_and_the_walk_ends():
    assert _heads((1, 2), (2, 1)) == {}
    assert "'none (they wait for each other)'" in _code(BLOCKING)


# ------------------------------------------------------------------------------------- a reset, a sequence, a program

def test_a_server_that_recovered_after_one_process_died_is_an_event_of_its_own():
    code = _code(RESTART)
    assert ("WHEN current_setting('server_version_num')::int >= 150000 AND c.checkpointer_started > "
            "pg_postmaster_start_time() + make_interval(secs => p.reset_margin_seconds) THEN c.checkpointer_started END AS reset_at") in code
    assert "('restart:' || to_char(s.reset_at AT TIME ZONE 'UTC'" in code
    assert "shutdown=unexpected (a server process ended abnormally" in code


def test_a_reset_that_was_not_looked_for_is_said_and_never_told_as_none():
    code = _code(RESTART)
    assert "WHEN NOT s.reset_is_read THEN 'not read before 15'" in code
    assert "WHEN s.checkpointer_started IS NULL THEN 'not visible to this login (pg_read_all_stats)'" in code


def test_a_value_of_the_restart_event_holds_no_semicolon():
    """``; `` is what separates the pairs of an event (lib.restart_events)."""
    said = re.search(r"shutdown=unexpected \(.*?\)'", _code(RESTART)).group(0)
    assert ";" not in said


def test_the_sequences_a_login_may_not_read_are_counted():
    code = _code("078_postgresql_key_exhaustion.sql")
    assert "' not_readable=' || count(*)::text" in code
    # Asked of a table the function is an error, and AND promises no order: only CASE does.
    assert "CASE WHEN c.relkind = 'S' THEN NOT has_sequence_privilege(c.oid, 'SELECT, USAGE') ELSE false END" in code


def test_a_long_query_names_the_program_and_its_name_breaks_no_pair():
    code = _code("004_postgresql_long_running_queries.sql")
    assert "', application=' || coalesce(replace(replace(application_name, ',', ' '), ';', ' '), '')" in code
