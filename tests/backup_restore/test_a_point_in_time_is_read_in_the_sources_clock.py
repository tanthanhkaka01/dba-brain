"""An Oracle restore's ``UNTIL TIME`` is written in the source database's own clock (0.40.0, 1.385).

Oracle reads it against the times the source's archived logs carry. Every lab and drill ran on UTC, and the restore
took the database's clock to be UTC: from a source on +07 it would have stopped seven hours off and said it was done -
the database opens, and the missing afternoon is found by someone looking for a row. So the source database is asked
its offset, or the one its backup recorded is read; with neither the restore is refused, never assumed UTC.

The moment itself always states its offset and is carried in UTC
(``test_a_moment_without_its_offset_is_refused_on_every_engine``).
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from conftest import restore_target

from dbabrain.backup_restore import restore_by_id as R
from dbabrain.backup_restore import source_clock


@pytest.mark.parametrize("text, minutes", [
    ("+07:00", 420), ("+07", 420), ("-03:30", -210), ("+0530", 330), ("+00:00", 0), (" -05 ", -300),
    ("UTC", None), ("+25:00", None), ("", None), (None, None),
])
def test_an_offset_is_read_as_the_database_says_it(text, minutes):
    assert source_clock.parse_offset(text) == minutes


# --------------------------------------------------------------------------- #
# Asking the source, and what a backup recorded
# --------------------------------------------------------------------------- #
@pytest.fixture
def database(monkeypatch):
    asked = []
    answer = {"rows": [["+07:00"]]}

    def run(command, request, **_k):
        asked.append((command, request))
        if isinstance(answer, Exception):
            raise answer
        return answer

    from dbabrain.lib.data_sources import request_fill
    from dbabrain.transport import common_cli

    monkeypatch.setattr(request_fill, "sql_connection", lambda target, **_k: {"db_type": "oracle", "host": target})
    monkeypatch.setattr(common_cli, "run", run)
    return SimpleNamespace(asked=asked, set=lambda value: answer.clear() or answer.update(value))


@pytest.mark.real_source_clock
def test_the_source_is_asked_read_only_by_its_own_login(database):
    assert source_clock.ask("ORA-SRC", db_type="oracle") == (420, "")
    command, request = database.asked[0]
    assert command == "run-sql" and request["connection"] == {"db_type": "oracle", "host": "ORA-SRC"}
    assert "SYSTIMESTAMP" in request["sql_text"] and request["max_rows"] == 1
    source_clock.ask("PG-SRC", db_type="postgres")
    assert "now()" in database.asked[1][1]["sql_text"]


@pytest.mark.real_source_clock
def test_a_source_that_does_not_answer_says_why(monkeypatch):
    from dbabrain.lib.data_sources import request_fill

    def gone(target, **_k):
        raise request_fill.RequestFillError("no credential")

    monkeypatch.setattr(request_fill, "sql_connection", gone)
    clock, why = source_clock.ask("ORA-SRC", db_type="oracle")
    assert clock is None and "ORA-SRC's clock not read" in why and "no credential" in why
    assert source_clock.ask("SQL-1", db_type="sqlserver")[0] is None


@pytest.mark.real_source_clock
def test_an_answer_that_is_not_an_offset_is_said(database):
    database.set({"rows": [["DBTIMEZONE"]]})
    clock, why = source_clock.ask("ORA-SRC", db_type="oracle")
    assert clock is None and "'DBTIMEZONE'" in why


def test_the_newest_recorded_clock_stands_in(monkeypatch):
    rows = [{"rman_chain_json": json.dumps({"pieces": ["a"], "clock_offset_minutes": 0})},
            {"rman_chain_json": json.dumps({"pieces": ["b"], "clock_offset_minutes": 420})},
            {"rman_chain_json": json.dumps({"error": "ssh timed out"})}]
    catalog = SimpleNamespace(oracle_chain_rows=lambda server_id: (rows, []))
    assert source_clock.recorded(catalog, "ORA-SRC") == 420
    assert source_clock.recorded(None, "ORA-SRC") is None


# --------------------------------------------------------------------------- #
# The restore reads the moment once, before a file is copied
# --------------------------------------------------------------------------- #
def _job():
    return SimpleNamespace(restore_timeout_seconds=7200, listing_timeout_seconds=300, recovery_timeout_seconds=1800, verify_timeout_seconds=300, checkdb_timeout_seconds=3600, checkdb_jobs=1, restore_id="ORA_TO_LAB", server_id="ORA-SRC")


@pytest.fixture
def clock(monkeypatch):
    state = {"asked": (None, "ORA-SRC's clock not read - TimeoutError"), "recorded": None}
    monkeypatch.setattr(source_clock, "ask", lambda server_id, **_k: state["asked"])
    monkeypatch.setattr(source_clock, "recorded", lambda catalog, server_id: state["recorded"])
    from dbabrain.backup_restore import backup

    monkeypatch.setattr(backup, "_load_secrets", lambda **_k: {})
    return state


def _clock():
    return R._oracle_clock(_job(), catalog=None, data_dir=None, key=None, key_base64=None)


def test_a_source_that_answers_gives_the_clock(clock):
    clock["asked"] = (420, "")
    assert _clock() == 420


def test_an_oracle_source_gone_is_read_by_the_clock_its_backup_recorded(clock):
    clock["recorded"] = 420
    assert _clock() == 420


def test_an_oracle_restore_with_no_clock_at_all_is_refused_with_why(clock):
    with pytest.raises(R.RestoreByIdError, match="UNTIL TIME is read in the source's clock.*TimeoutError"):
        _clock()


# --------------------------------------------------------------------------- #
# Oracle's UNTIL TIME, back in the source's clock
# --------------------------------------------------------------------------- #
def _oracle_job():
    return SimpleNamespace(restore_timeout_seconds=7200, listing_timeout_seconds=300, recovery_timeout_seconds=1800, verify_timeout_seconds=300, checkdb_timeout_seconds=3600, checkdb_jobs=1, restore_id="ORA_TO_LAB", target_visible_dir="/stage", env={}, db_type="oracle", target_server_id="TGT",
                           env_secrets={}, overwrite_existing=True, checkdb=True)


@pytest.mark.parametrize("offset, stopat", [(420, "2026-11-16 15:00:00"), (0, "2026-11-16 08:00:00"),
                                            (-300, "2026-11-16 03:00:00")])
def test_until_time_is_the_moment_in_the_sources_clock(monkeypatch, tmp_path, offset, stopat):
    monkeypatch.setattr(R, "_locked", lambda: False)
    restore_target(tmp_path)  # the SID and home are the target instance's (1.604)
    steps = R._plan_oracle(_oracle_job(), {}, point_in_time="2026-11-16 08:00:00 +00:00", host={"host": "t"},
                           data_dir=tmp_path, clock_offset_minutes=offset)
    assert steps[0]["request"]["stopat"] == stopat


def test_the_restore_hands_the_clock_to_oracles_plan_only(monkeypatch):
    seen = {}

    def planner(job, secrets, **kwargs):
        seen.update(kwargs)
        return []

    prep = SimpleNamespace(engine="oracle", planner=planner, job=None, secrets={}, point_in_time="p", host={},
                           data_dir=None, source_clock_offset_minutes=420, catalog=None)
    R.plan_chain(prep)
    assert seen["clock_offset_minutes"] == 420
    seen.clear()
    R.plan_chain(SimpleNamespace(**{**vars(prep), "engine": "postgresql"}))
    assert "clock_offset_minutes" not in seen
