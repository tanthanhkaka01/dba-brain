"""A backup file's chain coordinates are its engine's own numbers, read exactly (2.1.0, 1.570).

The restore page decides whether a log belongs to a full by comparing them, so a coordinate read wrong is a day
coloured wrong. SQL Server's LSN is ``numeric(25,0)``: through a float its last digits round away, and two logs
read as one. A PostgreSQL ``X/Y`` LSN and a WAL segment's name must come out as the same 64-bit positions, or a
base backup is never matched with the WAL that holds its start. An Oracle archivelog set of two redo threads has
no single range, and is given none rather than a wrong one.
"""

from __future__ import annotations

from decimal import Decimal

from conftest import receipt_file

from dbabrain.common.backupfiles.sqlserver import lsn
from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib import integrity


def test_an_lsn_is_read_to_its_last_digit_whatever_it_comes_as():
    big = 41000000012345600001
    assert coords.as_int(Decimal("41000000012345600001")) == big
    assert coords.as_int("41000000012345600001") == big
    assert coords.as_int("41000000012345600001.0") == big
    assert coords.as_int(float(big)) is None, "a float this wide has already lost its digits"
    assert coords.as_int(0) is None and coords.as_int("") is None and coords.as_int(None) is None
    assert lsn(Decimal("41000000012345600001")) == big, "the restore's header check reads it exactly too"


def test_a_postgresql_lsn_and_a_segment_name_are_the_same_positions():
    assert coords.pg_lsn("0/5000028") == 0x5000028
    assert coords.pg_lsn("1A/0") == 0x1A << 32
    seg = coords.postgresql_wal("000000010000001A00000005", 16 * 1024 * 1024)
    assert int(seg["chain_first"]) == (0x1A << 32) + 5 * 16 * 1024 * 1024
    assert int(seg["chain_last"]) - int(seg["chain_first"]) == 16 * 1024 * 1024 and seg["chain_timeline"] == "1"
    big = coords.postgresql_wal("000000020000000000000003", 1 << 30)
    assert int(big["chain_first"]) == 3 << 30 and big["chain_timeline"] == "2"
    for name, size in (("000000010000000000000005.00000028.backup", 16 << 20), ("00000002.history", 40),
                       ("000000010000000000000005", 12345), ("000000010000000000000100", 16 << 20)):
        assert coords.postgresql_wal(name, size) == {}, name


def test_a_base_backups_coordinates_are_its_manifests_wal_ranges():
    ranges = ('"WAL-Ranges":[{"Timeline":2,"Start-LSN":"0/9000000","End-LSN":"0/9000100"},'
              '{"Timeline":1,"Start-LSN":"0/8FFFF00","End-LSN":"0/9000000"}]')
    found = coords.postgresql_base(ranges, parent='[{"Timeline":1,"Start-LSN":"0/3000028","End-LSN":"0/3000100"}]')
    assert found == {"chain_first": str(0x8FFFF00), "chain_last": str(0x9000100), "chain_checkpoint": str(0x8FFFF00),
                     "chain_timeline": "2", "chain_diff_base": str(0x3000028)}
    assert coords.postgresql_base("not json") == {}


def test_a_backup_scripts_receipt_carries_its_coordinates_into_the_catalogs_words():
    out = "\n".join([
        receipt_file("APP", "LOG", "/b/APP/LOG/x.trn", size=9, chain={
            "chain_first": "4100000001", "chain_last": "4100000099", "chain_checkpoint": None,
            "chain_base": "4100000000", "chain_diff_base": None, "chain_timeline": None}),
        receipt_file("cluster", "FULL_BASE", "/b/x/base.tar.zst", sha="b" * 64, size=9,
                     wal_ranges='[{"Timeline":1,"Start-LSN":"0/5000028","End-LSN":"0/5000100"}]', parent_wal_ranges=""),
        receipt_file("cluster", "WAL", "/w/000000010000000000000005", sha="c" * 64, size=16777216, verify="not_run"),
        receipt_file("APP", "FULL", "/b/APP/FULL/old.bak", sha="d" * 64, size=9),
    ])
    log, base, wal, old = integrity.parse_file_lines(out)
    assert (log["chain_first"], log["chain_last"], log["chain_base"]) == ("4100000001", "4100000099", "4100000000")
    assert "chain_checkpoint" not in log, "a null slot is unknown"
    assert base["chain_first"] == str(0x5000028) and "chain_diff_base" not in base
    assert wal["chain_first"] == str(5 * 16 * 1024 * 1024)
    assert not any(key.startswith("chain_") for key in old), "a line with no chain has none"


def test_the_source_is_asked_by_path_and_answers_in_text_never_through_a_float():
    sql = coords.source_sql("sqlserver", ["D:\\b\\it's.bak"])
    assert "msdb.dbo.backupset" in sql and "CONVERT(varchar(40), bs.first_lsn)" in sql and "N'D:\\b\\it''s.bak'" in sql
    assert "v$backup_redolog" in coords.source_sql("oracle", ["/u01/p1"])
    found = coords.source_rows("sqlserver", [["D:\\b\\x.bak", "41000000012345600001", "41000000012345600099",
                                              "41000000012345600050", "0", None]])
    assert found == {"D:\\b\\x.bak": {"chain_first": "41000000012345600001", "chain_last": "41000000012345600099",
                                      "chain_checkpoint": "41000000012345600050"}}


def test_an_oracle_piece_is_given_its_sets_scns_and_a_two_thread_set_none():
    rows = [["/u01/l0", "1000", None, "1", None, None, 0, None],
            ["/u01/l1", "5000", "1000", "1", None, None, 0, None],
            ["/u01/arch", None, None, None, "900", "4000", 1, "1"],
            ["/u01/rac", None, None, None, "900", "4000", 2, "1"],
            ["/u01/ctl", None, None, None, None, None, 0, None]]
    found = coords.source_rows("oracle", rows)
    assert found["/u01/l0"] == {"chain_checkpoint": "1000", "chain_timeline": "1"}
    assert found["/u01/l1"]["chain_diff_base"] == "1000"
    assert found["/u01/arch"] == {"chain_first": "900", "chain_last": "4000", "chain_timeline": "1"}
    assert "/u01/rac" not in found and "/u01/ctl" not in found


def test_a_walk_begins_on_its_own_timeline_or_on_a_log_that_names_none():
    base = coords.Coordinates(first=10, timeline=1)

    def walked(timeline):
        return coords.walk_one("postgresql", 10, base, [("log", coords.Coordinates(first=5, last=20, timeline=timeline), True)])

    assert walked(2) == ([], None, "none")
    assert walked(1) == walked(None) == (["log"], None, "")


def test_every_engine_but_oracle_has_one_stream_of_logs_and_it_is_thread_1():
    logs = [("a", coords.Coordinates(first=1, last=2, base=7), True), ("b", coords.Coordinates(), True)]
    assert coords.threads("sqlserver", logs) == {1: logs} and coords.threads("postgresql", []) == {1: []}
    assert set(coords.threads("oracle", logs)) == {7, 1}
