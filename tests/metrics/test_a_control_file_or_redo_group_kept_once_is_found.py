"""An Oracle control file or online redo group kept once, or all in one place, is found.

The operator, 2026-12-10: compare dbabrain with the well-known DB metrics and SRE practice and build
what is missing. Oracle's Administrator's Guide and MAA have said it since Oracle 7: multiplex the
control file and every online redo group on separate disks. Lose the only control file and the
instance stops; lose the only member of the current redo group and its transactions are gone. Nothing
dbabrain read counted the copies.

CONTROL_REDO_MULTIPLEXING counts them, by location: a file's directory, an ASM name's disk group -
and a single member on ASM is left alone, as the disk group mirrors it. Its first runs (2026-12-11):
both production 8i databases keep three control files in one directory and every redo group once.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "dbabrain" / "metrics" / "collectors" / "oracle" / "118_oracle_control_redo_multiplexing.sql"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _definition(path: Path = CATALOGUE) -> dict:
    return next(m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]
                if m["metric_code"] == "CONTROL_REDO_MULTIPLEXING")


def _sql() -> str:
    statement = "\n".join(line for line in SQL.read_text(encoding="utf-8").splitlines()
                          if not line.lstrip().startswith("--"))
    return re.sub(r"\s+", " ", statement)


def test_it_reads_every_oracle_from_8i_in_one_file():
    assert _definition()["variants"] == [
        {"db_type": "oracle", "min_major_version": 0, "name": "oracle_all",
         "file": "oracle/118_oracle_control_redo_multiplexing.sql"}]
    assert SQL.is_file()
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definition(copy) == _definition()
    upper = _sql().upper()
    assert " CASE " not in upper and not upper.lstrip().startswith("WITH"), "8i: DECODE, no CASE or WITH"


def test_one_control_file_or_all_of_them_in_one_place_is_a_warning():
    sql = _sql()
    assert ("DECODE(SIGN(c.files - 2), -1, 'WARNING', DECODE(SIGN(c.locations - 2), -1, 'WARNING', 'OK'))"
            in sql)
    assert "COUNT(DISTINCT loc) AS locations" in sql and "FROM v$controlfile" in sql


def test_a_location_is_a_directory_on_either_separator_and_an_asm_disk_group():
    sql = _sql()
    assert "GREATEST(INSTR(name, '/', -1), INSTR(name, '\\', -1))" in sql, "a Windows path has \\"
    assert "DECODE(SUBSTR(name, 1, 1), '+', SUBSTR(name, 1, INSTR(name || '/', '/') - 1)" in sql, "+DATA"


def test_a_redo_group_kept_once_off_asm_or_twice_in_one_directory_is_a_warning():
    sql = _sql()
    assert "DECODE(members, 1, DECODE(on_asm, 1, 0, 1), 0)" in sql, "a single member on ASM is mirrored there"
    assert "DECODE(members, 1, 0, DECODE(locations, 1, DECODE(on_asm, 1, 0, 1), 0))" in sql
    assert "DECODE(r.single_unmirrored + r.one_location, 0, 'OK', 'WARNING')" in sql


def test_standby_redo_logs_are_not_counted_as_online_groups():
    assert "WHERE f.group# IN (SELECT l.group# FROM v$log l)" in _sql()
