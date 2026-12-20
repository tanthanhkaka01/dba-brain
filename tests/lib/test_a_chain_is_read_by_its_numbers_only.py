"""A backup chain is read by its engine's numbers only - LSN, WAL position, SCN - never by the order its files ended in (2.5.0.1).

The operator, 2026-12-18: *a backup chain is read by LSN only - never fall back to reading by the order or the time
the backups ended in, for Oracle, PostgreSQL and SQL Server; remove the reading by time entirely. dbabrain never
falls back.* Until then one row with no coordinates sent a whole chain back to the catalog's order: a LOG run cut
by a deploy left twelve rows with none on ACME-192-0-2-53, and every base before them was read by order - each
base's reach stopped at the next base, and every night's minutes before the differential were drawn as uncovered.

What ``lib.chain_coordinates.restore_set`` and ``named_parent`` must do now, and what they must never do:

* a chain whose files all carry their numbers is walked by them, across a differential or an incremental, with no
  hole - on SQL Server, on PostgreSQL within one timeline, on Oracle on every redo thread;
* a log with no range is never walked, whatever its time: the chain stops where the numbers stop, ``why`` is
  ``"unplaced"`` and the log is named in ``unplaced``;
* a base with no roll-forward point takes no log at all - ``why`` ``"unplaced"``, the base named;
* a diff that names no base is passed over with its why and named; one whose base is not among the backups that
  carry their checkpoint is passed over, never joined onto the newest before it by time;
* a moment met before the unplaced log is reached, and the log is still named;
* ``readable`` - the test that sent a chain back to the order - is gone, and no chain reader says it reads by order.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path

from dbabrain.lib import chain_coordinates as coords

ROOT = Path(__file__).resolve().parents[2]
C = coords.Coordinates

# SQL Server: a full, its differential (DifferentialBaseLSN = the full's CheckpointLSN), logs from the full's end on.
SQL_FULL = ("FULL", C(first=100, last=200, checkpoint=150))
SQL_DIFF = ("DIFF", C(first=300, last=400, checkpoint=350, diff_base=150))
SQL_L1 = ("L1", C(first=200, last=500), True)
SQL_L2 = ("L2", C(first=500, last=600), True)
SQL_L3 = ("L3", C(first=600, last=700), True)
SQL_BLANK = ("BLANK", C(), True)


def _sqlserver(diffs, logs, *, full=SQL_FULL, through=None):
    return coords.restore_set("sqlserver", full, list(diffs), list(logs), cumulative=True, through=through)


# --------------------------------------------------------------------------- #
# Right: every file carries its numbers
# --------------------------------------------------------------------------- #
def test_sql_server_logs_with_their_lsns_are_walked_across_a_differential_with_no_hole():
    found = _sqlserver([SQL_DIFF], [SQL_L1, SQL_L2, SQL_L3])

    assert found.diffs == ("DIFF",) and found.logs == ("L1", "L2", "L3")
    assert found.why == "" and found.unplaced == () and found.passed == ()


def test_postgresql_wal_is_walked_from_the_incrementals_start_and_stops_at_a_timeline_switch():
    full = ("BASE", C(first=1000, last=1100, checkpoint=1000, timeline=1))
    incr = ("INCR", C(first=1500, last=1600, checkpoint=1500, diff_base=1000, timeline=1))
    wal = [("W1", C(first=900, last=2000, timeline=1), True), ("W2", C(first=2000, last=3000, timeline=1), True),
           ("W3", C(first=3000, last=4000, timeline=2), True)]

    found = coords.restore_set("postgresql", full, [incr], wal, cumulative=False)

    assert found.diffs == ("INCR",) and found.logs == ("W1", "W2")
    assert found.why == "" and found.unplaced == ()


def test_oracle_archivelogs_are_walked_by_sequence_on_every_redo_thread_after_a_level_1():
    """The first log by SCN, each next one by its thread's sequence (2.6.0.4)."""
    level0 = ("L0", C(checkpoint=5000, timeline=1))
    level1 = ("L1", C(checkpoint=7000, diff_base=5000, timeline=1))
    logs = [("T1A", C(first=6900, last=7500, base=1, timeline=1, seq_first=10, seq_last=10), True),
            ("T1B", C(first=7500, last=8000, base=1, timeline=1, seq_first=11, seq_last=11), True),
            ("T2A", C(first=6950, last=7600, base=2, timeline=1, seq_first=4, seq_last=4), True),
            ("T2B", C(first=7600, last=8100, base=2, timeline=1, seq_first=5, seq_last=5), True)]

    found = coords.restore_set("oracle", level0, [level1], logs, cumulative=False)

    assert found.diffs == ("L1",)
    assert sorted(found.logs) == ["T1A", "T1B", "T2A", "T2B"] and found.why == "" and found.unplaced == ()


# --------------------------------------------------------------------------- #
# Wrong: a file with no numbers is never placed by its time
# --------------------------------------------------------------------------- #
def test_a_sql_server_log_with_no_range_after_the_walk_stops_the_chain_and_is_named():
    found = _sqlserver([SQL_DIFF], [SQL_L1, SQL_L2, SQL_BLANK])

    assert found.logs == ("L1", "L2")
    assert found.why == "unplaced" and found.unplaced == ("BLANK",)
    assert found.end == 600, "where the next log had to begin"


def test_a_log_with_no_range_is_never_walked_even_where_its_time_would_fill_a_hole():
    # By the order the files ended in, BLANK sits between L1 and L3 and looks like the missing log: it is not used.
    found = _sqlserver([SQL_DIFF], [SQL_L1, SQL_BLANK, SQL_L3])

    assert found.logs == ("L1",) and "BLANK" not in found.logs
    assert found.why == "unplaced" and found.unplaced == ("BLANK",)
    assert found.end == 500 and found.stopped == "L3"


def test_an_oracle_archivelog_piece_with_no_range_on_one_thread_stops_the_chain_and_is_named():
    level0 = ("L0", C(checkpoint=5000, timeline=1))
    logs = [("T1A", C(first=4900, last=5500, base=1, timeline=1, seq_first=1, seq_last=1), True),
            ("T2A", C(first=4950, last=5600, base=2, timeline=1, seq_first=1, seq_last=1), True),
            ("T2X", C(base=2, timeline=1), True)]

    found = coords.restore_set("oracle", level0, [], logs, cumulative=False)

    assert sorted(found.logs) == ["T1A", "T2A"]
    assert found.why == "unplaced" and found.unplaced == ("T2X",)


def test_a_postgresql_wal_segment_with_no_range_is_never_walked():
    full = ("BASE", C(first=1000, last=1100, checkpoint=1000, timeline=1))
    wal = [("W1", C(first=900, last=2000, timeline=1), True), ("WX", C(timeline=1), True)]

    found = coords.restore_set("postgresql", full, [], wal, cumulative=False)

    assert found.logs == ("W1",) and found.why == "unplaced" and found.unplaced == ("WX",)


def test_a_base_with_no_roll_forward_point_takes_no_log_and_is_named():
    bare_full = ("FULL", C(first=100, checkpoint=150))

    found = _sqlserver([], [SQL_L1, SQL_L2], full=bare_full)

    assert found.logs == () and found.why == "unplaced"
    assert found.unplaced == ("FULL",) and found.stopped == "FULL"


def test_an_oracle_level_0_with_no_checkpoint_takes_no_archivelog():
    found = coords.restore_set("oracle", ("L0", C(timeline=1)), [],
                               [("T1A", C(first=4900, last=5500, base=1, timeline=1, seq_first=1, seq_last=1), True)],
                               cumulative=False)

    assert found.logs == () and found.why == "unplaced" and found.unplaced == ("L0",)


def test_a_diff_that_names_no_base_is_passed_over_with_its_why_and_named():
    bare_diff = ("DIFF", C(first=300, last=400, checkpoint=350))
    logs = [("LA", C(first=150, last=450), True), ("LB", C(first=450, last=600), True)]

    found = _sqlserver([bare_diff], logs)

    assert found.diffs == () and found.unplaced == ("DIFF",)
    assert found.passed == (("DIFF", "it carries no base LSN in the catalog"),)
    assert found.logs == ("LA", "LB"), "the logs roll on from the full, whose numbers are known"


def test_a_diff_whose_base_carries_no_checkpoint_is_never_joined_by_its_time():
    full = ("BASE", C(first=1000, last=1100, checkpoint=1000, timeline=1))
    blind = ("INCR1", C(first=2000, last=2100, diff_base=1000, timeline=1))       # no checkpoint of its own
    child = ("INCR2", C(first=3000, last=3100, checkpoint=3000, diff_base=2000, timeline=1))

    parent, why = coords.named_parent("postgresql", child[1], [full, blind])
    found = coords.restore_set("postgresql", full, [blind, child], [], cumulative=False)

    assert parent is None
    assert why == ("the base it names (WAL position 2000) is none of the backups before it whose WAL position the "
                   "catalog holds - 1 carry none")
    assert found.diffs == ("INCR1",), "INCR2 is never joined onto the newest incremental before it by time"
    assert [item for item, _why in found.passed] == ["INCR2"]


def test_named_parent_finds_the_base_by_its_number_and_says_why_when_it_cannot():
    other_full = ("OTHER", C(first=50, last=90, checkpoint=60))

    assert coords.named_parent("sqlserver", SQL_DIFF[1], [other_full, SQL_FULL]) == ("FULL", "")
    assert coords.named_parent("sqlserver", SQL_DIFF[1], [other_full]) == (
        None, "the base it names (LSN 150) is not in the catalog")
    assert coords.named_parent("oracle", C(checkpoint=7000), [("L0", C(checkpoint=5000))]) == (
        None, "it carries no base SCN in the catalog")


def test_a_moment_met_before_the_unplaced_log_is_reached_and_the_log_is_still_named():
    found = _sqlserver([SQL_DIFF], [SQL_L1, SQL_L2, SQL_BLANK], through=lambda item: item == "L1")

    assert found.reached and found.logs == ("L1",)
    assert found.unplaced == ("BLANK",)


# --------------------------------------------------------------------------- #
# Nothing left that reads by order
# --------------------------------------------------------------------------- #
def test_readable_the_rule_that_sent_a_chain_back_to_the_order_is_gone():
    assert not hasattr(coords, "readable")


#: What says a chain is read by order. Matched in what the code says and does - its comments and the strings it
#: shows - not in a module's docstring, which tells the history (lib.chain_coordinates: *read by the catalog's
#: order, A's and B's days had "no log chain"* - the case that asked for the numbers).
BY_ORDER = re.compile(r"catalog'?s order|\bby order\b|catalog order", re.IGNORECASE)

#: Left out, each for a reason: ``dbabrain/metrics/`` - its "catalog order" is the metric catalogue's batch order and
#: pg_database's row order, nothing of a backup chain.
NOT_A_CHAIN = ("dbabrain/metrics/",)


def _said_in_python(path: Path) -> list[tuple[int, str]]:
    """Each comment and each string literal but the module's docstring, with its line."""
    text = path.read_text(encoding="utf-8")
    module_doc = None
    body = ast.parse(text).body
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
            and isinstance(body[0].value.value, str):
        module_doc = body[0].lineno
    # An f-string's text is its own token since Python 3.12.
    strings = {tokenize.STRING, getattr(tokenize, "FSTRING_MIDDLE", tokenize.STRING)}
    found = []
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT or (token.type in strings and token.start[0] != module_doc):
            found.append((token.start[0], token.string))
    return found


def _said_in_other(path: Path) -> list[tuple[int, str]]:
    return list(enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1))


def test_no_module_says_it_reads_a_chain_by_order():
    bad = []
    for path in sorted((ROOT / "dbabrain").rglob("*")):
        rel = path.relative_to(ROOT).as_posix()
        if not path.is_file() or rel.startswith(NOT_A_CHAIN) or path.suffix not in (".py", ".sh", ".js", ".sql"):
            continue
        said = _said_in_python(path) if path.suffix == ".py" else _said_in_other(path)
        bad += [f"{rel}:{line}: {text.strip()[:120]}" for line, text in said if BY_ORDER.search(text)]
    assert bad == [], "a chain is read by its numbers only (2.5.0.1):\n" + "\n".join(bad)
