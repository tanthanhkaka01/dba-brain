"""One choice gives each database its line - the files in the order they apply, the one that carries the stop, the
file after any one of them - for PostgreSQL, Oracle and SQL Server alike (2.7.0.11).

A point-in-time restore of 2026-12-19: the copy chose each SQL Server
database's chain by LSN from the catalog, and the planner chose it again from the staged headers by time. Eight
databases idle after their differential had no log staged to read the source's clock from; the moment stayed UTC
against headers in +07, the differential fell out, and each opened from its full of five days earlier WITH RECOVERY
while the run said it passed. The operator, 2026-12-20: *do not patch the planner; merge the two functions into one*;
2026-12-21: *the choice of the chain to restore, and the choice of the next file to restore, must be ONE procedure
for PostgreSQL, Oracle and SQL Server*. So ``position_chain.choose`` answers each database's
:class:`~dbabrain.lib.restore.position_chain.Line`, and every planner, the resumed run and step 0 apply it.
"""

from __future__ import annotations

from datetime import datetime

from conftest import sequenced
from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib.restore import position_chain as pc

SEGMENT = 16 << 20


def _row(name: str, file_type: str, run: int, *, started: str = "", ended: str = "", **chain) -> dict:
    row = {**dict.fromkeys(coords.COLUMNS), "file_name": name, "file_type": file_type, "backup_run_id": run, "verdict": "ok",
           "offload_state": "verified", "state": "present", "backup_started_at": started, "backup_ended_at": ended}
    row.update({column: (str(value) if value is not None else None) for column, value in chain.items()})
    return row


def _run(run: int, backup_id: str, started: str, ended: str = "") -> dict:
    return {"backup_run_id": run, "backup_id": backup_id, "started_at": started, "ended_at": ended or started,
            "status": "DONE"}


# --------------------------------------------------------------------------- #
# SQL Server: run 23953's two kinds of database, at its moment
# --------------------------------------------------------------------------- #
#: 2026-12-17 05:01:34 +07:00, the moment run 23953 was asked for, in UTC - as the choice reads every moment.
MOMENT_23953 = datetime(2026, 12, 16, 22, 1, 34)


def _sql(database: str, kind: str, name: str, ended: str, **chain) -> dict:
    folder = {"FULL": "FULL", "DIFF": "DIFF", "LOG": "LOG"}[kind]
    return {**_row(name, kind, 0, ended=ended, **chain), "database_name": database,
            "host_path": f"D:/SQLBK/{database}/{folder}/{name}"}


def _run_23953_catalog() -> list[dict]:
    """Damage: a full on 12/11, a differential on 12/16, and only logs that end AT the differential's last LSN after
    it (it wrote nothing). Hr: the same full and differential, then a log that holds the moment."""
    rows = []
    for database in ("Damage", "Hr"):
        rows += [_sql(database, "FULL", f"{database}_FULL_20261211_180047Z.bak", "2026-12-11T18:26:47Z",
                      chain_first=100, chain_last=300, chain_checkpoint=200),
                 _sql(database, "DIFF", f"{database}_DIFF_20261216_200338Z.bak", "2026-12-16T20:04:28Z",
                      chain_first=400, chain_last=500, chain_checkpoint=400, chain_diff_base=200)]
    rows.append(_sql("Damage", "LOG", "Damage_LOG_20261216_220335Z.trn", "2026-12-16T22:03:53Z",
                     chain_first=450, chain_last=500))
    rows.append(_sql("Hr", "LOG", "Hr_LOG_20261216_220335Z.trn", "2026-12-16T22:03:53Z",
                     chain_first=450, chain_last=600))
    return rows


def _sql_choose(rows: list[dict], **kw) -> pc.Chosen:
    return pc.choose("sqlserver", rows, [], where=pc.SERVER, server_id="ACME-192-0-2-53", root="D:/SQLBK", **kw)


def _kinds(line: pc.Line) -> list[str]:
    return [f"{item.kind} {item.name}" for item in line.files]


def test_run_23953_a_database_idle_after_its_differential_restores_the_full_then_the_differential():
    damage = _sql_choose(_run_23953_catalog(), moment=MOMENT_23953).line_of("damage")

    assert _kinds(damage) == ["FULL Damage_FULL_20261211_180047Z.bak", "DIFF Damage_DIFF_20261216_200338Z.bak"]
    assert damage.stop is False and damage.carrier is None, "no log ends past the moment: no STOPAT"
    assert [item.name for item in damage.still] == ["Damage_LOG_20261216_220335Z.trn"]
    assert damage.moment == "2026-12-16 22:01:34"


def test_run_23953_a_database_with_a_log_past_the_moment_carries_the_stop_on_that_log_only():
    hr = _sql_choose(_run_23953_catalog(), moment=MOMENT_23953).line_of("Hr")

    assert _kinds(hr) == ["FULL Hr_FULL_20261211_180047Z.bak", "DIFF Hr_DIFF_20261216_200338Z.bak",
                          "LOG Hr_LOG_20261216_220335Z.trn"]
    assert hr.stop is True and hr.carrier is hr.files[-1]
    assert (hr.carrier.first, hr.carrier.last, hr.carrier.ended) == (450, 600, "2026-12-16 22:03:53")


def test_the_copy_takes_exactly_the_files_of_the_lines_in_their_order():
    chosen = _sql_choose(_run_23953_catalog(), moment=MOMENT_23953)

    assert list(chosen.paths) == [item.path for line in chosen.lines for item in line.files]
    assert "Damage/LOG/Damage_LOG_20261216_220335Z.trn" not in chosen.paths


def test_to_the_newest_no_line_carries_a_stop():
    chosen = _sql_choose(_run_23953_catalog())

    assert [line.stop for line in chosen.lines] == [False, False]
    assert chosen.line_of("Hr").moment == ""


def test_the_next_file_after_one_of_a_line_is_the_rest_of_that_line():
    hr = _sql_choose(_run_23953_catalog(), moment=MOMENT_23953).line_of("Hr")

    assert [item.name for item in hr.after("Hr_FULL_20261211_180047Z.bak")] == [
        "Hr_DIFF_20261216_200338Z.bak", "Hr_LOG_20261216_220335Z.trn"]
    assert [item.name for item in hr.after("C:\\stage\\HR_DIFF_20261216_200338Z.BAK.age")] == [
        "Hr_LOG_20261216_220335Z.trn"], "any folder, any case, a repository copy's .age: the same file"
    assert hr.after("Hr_LOG_20261216_220335Z.trn") == ()


def test_a_file_the_line_does_not_hold_has_no_next_file():
    hr = _sql_choose(_run_23953_catalog(), moment=MOMENT_23953).line_of("Hr")

    assert hr.after("Hr_FULL_20261201_000000Z.bak") is None


# --------------------------------------------------------------------------- #
# PostgreSQL and Oracle: the same line, the same stop, the same next file
# --------------------------------------------------------------------------- #
def _wal_name(segment: int) -> str:
    return f"{1:08X}{0:08X}{segment:08X}"


def _postgresql_catalog():
    """A full at segment 2, an incremental on it at segment 5, WAL 2..10 copied by four sweeps."""
    def base(folder, kind, run, start, parent, began, ended):
        chain = {"chain_first": start, "chain_last": start + SEGMENT, "chain_checkpoint": start, "chain_timeline": 1,
                 "chain_diff_base": parent}
        return [_row(f"{folder}/{part}", kind, run, started=began, ended=ended, **chain)
                for part in ("base.tar.zst", "backup_manifest")]

    rows = base("20261201T090000Z_FULL", "FULL_BASE", 1, 2 * SEGMENT + 0x28, None, "2026-12-01T09:00:00",
                "2026-12-01T10:00:00") \
        + base("20261201T104500Z_INCR", "INCR_BASE", 2, 5 * SEGMENT + 0x28, 2 * SEGMENT + 0x28,
               "2026-12-01T10:45:00", "2026-12-01T11:00:00")
    for run, segments in {101: (2, 3), 102: (4, 5, 6), 103: (7, 8), 104: (9, 10)}.items():
        rows += [_row(_wal_name(s), "WAL", run, **coords.postgresql_wal(_wal_name(s), SEGMENT)) for s in segments]
    runs = [_run(1, "PG_DB", "2026-12-01T09:00:00", "2026-12-01T10:00:00"),
            _run(2, "PG_DB", "2026-12-01T10:45:00", "2026-12-01T11:00:00"),
            _run(101, "PG_WAL", "2026-12-01T09:30:00"), _run(102, "PG_WAL", "2026-12-01T10:30:00"),
            _run(103, "PG_WAL", "2026-12-01T11:30:00"), _run(104, "PG_WAL", "2026-12-01T12:30:00")]
    return rows, runs


def test_postgresql_the_line_is_the_bases_in_the_order_they_combine_then_the_wal_the_last_segment_carrying_the_stop():
    rows, runs = _postgresql_catalog()
    line = pc.choose("postgresql", rows, runs, moment=datetime(2026, 12, 1, 11, 20)).line_of("")

    assert _kinds(line) == ["FULL_BASE 20261201T090000Z_FULL", "INCR_BASE 20261201T104500Z_INCR"] + [
        f"WAL {_wal_name(s)}" for s in (5, 6, 7, 8, 9)]
    assert line.stop is True and line.carrier.name == _wal_name(9)
    assert [item.name for item in line.after("20261201T104500Z_INCR")] == [_wal_name(s) for s in (5, 6, 7, 8, 9)]


def test_postgresql_to_the_newest_carries_no_stop():
    rows, runs = _postgresql_catalog()
    line = pc.choose("postgresql", rows, runs).line_of("")

    assert line.stop is False and line.files[-1].name == _wal_name(10)


def _oracle_catalog():
    """A level 0 (checkpoint 1000), a level 1 on it (2100), archivelog sets 900..3000 from four runs."""
    rows = [_row("L0_a.bkp", "RMAN_L0", 201, ended="2026-12-01T10:00:00", chain_checkpoint=1000, chain_timeline=1),
            _row("c-201.ctl", "CONTROLFILE", 201),
            _row("L1_a.bkp", "RMAN_L1", 204, ended="2026-12-01T12:00:00", chain_checkpoint=2100,
                 chain_diff_base=1000, chain_timeline=1),
            _row("c-204.ctl", "CONTROLFILE", 204)]
    for run, first, last in ((202, 900, 1500), (203, 1500, 2000), (205, 2000, 2500), (206, 2500, 3000)):
        rows.append(_row(f"arch_{run}.bkp", "ARCHIVELOG", run, chain_first=first, chain_last=last, chain_timeline=1))
    runs = [_run(201, "ORA_DB", "2026-12-01T09:50:00", "2026-12-01T10:00:00"),
            _run(202, "ORA_ARCH", "2026-12-01T10:30:00"), _run(203, "ORA_ARCH", "2026-12-01T11:30:00"),
            _run(204, "ORA_DB", "2026-12-01T11:50:00", "2026-12-01T12:00:00"),
            _run(205, "ORA_ARCH", "2026-12-01T12:30:00"), _run(206, "ORA_ARCH", "2026-12-01T13:30:00")]
    return sequenced(rows), runs


def test_oracle_the_line_is_the_level_0_its_level_1_then_the_archivelogs_the_last_carrying_until_time():
    rows, runs = _oracle_catalog()
    line = pc.choose("oracle", rows, runs, moment=datetime(2026, 12, 1, 12, 10)).line_of("")

    assert _kinds(line) == ["RMAN_L0 L0_a.bkp", "RMAN_L1 L1_a.bkp", "ARCHIVELOG arch_205.bkp",
                            "ARCHIVELOG arch_206.bkp"]
    assert line.stop is True and line.carrier.name == "arch_206.bkp"
    assert [item.name for item in line.beside] == ["c-204.ctl"], "the control file travels beside, applied by none"
    assert [item.name for item in line.after("L1_a.bkp")] == ["arch_205.bkp", "arch_206.bkp"]


def test_every_engine_answers_one_line_per_database_from_the_one_choice():
    pg_rows, pg_runs = _postgresql_catalog()
    ora_rows, ora_runs = _oracle_catalog()

    assert [len(pc.choose("postgresql", pg_rows, pg_runs).lines), len(pc.choose("oracle", ora_rows, ora_runs).lines),
            len(_sql_choose(_run_23953_catalog()).lines)] == [1, 1, 2]
