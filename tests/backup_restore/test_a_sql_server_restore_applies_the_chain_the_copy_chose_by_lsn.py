"""A SQL Server restore applies the line the one choice read by LSN from the catalog - never chosen again from what is
staged, by a file's time or by anything else (2.90.09; 2.7.0.11).

Drill ORD 531, run 23953 (2026-12-19): ACME-192-0-2-53, a SQL Server on +07, restored at 2026-12-17 05:01:34
+07:00. The copy chose, by LSN from the catalog, each database's full, its diff and the logs up to the moment - for
eight databases idle after their differential, the full and the diff alone. The planner then chose again from the
staging by the headers' times against the moment: with no log to read the source's clock from, the moment kept its
offset, no diff was found "before" it, each was restored from its FULL of five days earlier WITH RECOVERY and the
END message said "restored to the end of its chain".

The operator, 2026-12-20: *do not patch the planner; merge the two functions into one*; 2026-12-21: *one procedure
chooses the chain and the next file, for every engine*. The planner applies each database's line: its files in order,
the STOPAT on the last only when the line says it carries the stop, the source's clock read off the line's own last
file (its header's end against the catalog's end of the same backup), a staged header that does not confirm the
catalog's LSNs refused, the next file of a resumed run the line's own.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import landing_of, listing_of
from dbabrain.backup_restore import restore_by_id, restore_messages, restore_script
from dbabrain.lib.restore import position_chain as pc
from dbabrain.lib.restore.moment import parse_moment

ASKED = "2026-12-17 05:01:34 +07:00"


def _files(db: str, *, logs: bool) -> list[dict]:
    """What is staged of ``db``: each header's end in the source's clock (+07), as RESTORE HEADERONLY reads it."""
    full = {"path": f"/b/{db}/FULL/{db}_FULL_20261211_180047Z.bak", "finished_at": "2026-12-12 01:26:47",
            "first_lsn": "100", "last_lsn": "300", "checkpoint_lsn": "200"}
    diff = {"path": f"/b/{db}/DIFF/{db}_DIFF_20261216_200338Z.bak", "finished_at": "2026-12-17 03:04:28",
            "first_lsn": "400", "last_lsn": "500", "checkpoint_lsn": "400", "differential_base_lsn": "200"}
    found = [full, diff]
    if logs:
        found.append({"path": f"/b/{db}/LOG/{db}_LOG_20261216_220335Z.trn", "finished_at": "2026-12-17 05:03:53",
                      "first_lsn": "450", "last_lsn": "600"})
    return found


def _catalog(staged: dict[str, list[dict]], *, still: tuple[str, ...] | None = None) -> list[dict]:
    """The catalog rows of the same backups: their ends in UTC (the header's minus 7 hours), their LSNs - and for each
    database in ``still`` (by default each with no log staged, as run 23953's eight) a log taken after its diff that
    ends AT the diff's last LSN, which no copy stages."""
    if still is None:
        still = tuple(db for db, files in staged.items() if not any("/LOG/" in f["path"] for f in files))
    rows = []
    kinds = {"FULL": "FULL", "DIFF": "DIFF", "LOG": "LOG"}
    for db, files in staged.items():
        for f in files:
            if f.get("catalogued") is False:
                continue
            day, clock = f["finished_at"].split(" ")
            hours = int(clock[:2]) - 7
            utc = (f"{day}T{hours:02d}{clock[2:]}Z" if hours >= 0 else
                   f"{day[:8]}{int(day[8:]) - 1:02d}T{hours + 24:02d}{clock[2:]}Z")
            rows.append({"file_name": f["path"].rsplit("/", 1)[1], "file_type": kinds[f["path"].split("/")[3]],
                         "database_name": db, "host_path": "D:/SQLBK/" + f["path"].split("/b/", 1)[1],
                         "verdict": "ok", "state": "present", "backup_ended_at": utc,
                         **{column: f.get(field) for column, field in (
                             ("chain_first", "first_lsn"), ("chain_last", "last_lsn"),
                             ("chain_checkpoint", "checkpoint_lsn"), ("chain_diff_base", "differential_base_lsn"))}})
    for db in still:
        rows.append({"file_name": f"{db}_LOG_20261216_220335Z.trn", "file_type": "LOG", "database_name": db,
                     "host_path": f"D:/SQLBK/{db}/LOG/{db}_LOG_20261216_220335Z.trn", "verdict": "ok",
                     "state": "present", "backup_ended_at": "2026-12-16T22:03:53Z", "chain_first": "450",
                     "chain_last": "500"})
    return rows


def _plan(monkeypatch, staged: dict[str, list[dict]], *, asked: str = ASKED, still: tuple[str, ...] | None = None,
          resume: dict | None = None, catalog: list[dict] | None = None, asks: list | None = None) -> list[dict]:
    kinds = {"FULL": "full", "DIFF": "diff", "LOG": "log"}
    asks = [] if asks is None else asks
    by_kind = {kind: [{"database_name": db, **f} for db, files in staged.items() for f in files
                      if kinds[f["path"].split("/")[3]] == kind and f.get("staged", True)] for kind in kinds.values()}
    monkeypatch.setattr(restore_by_id, "_list_backup_files", listing_of(by_kind, database="", asked=asks))
    rows = catalog if catalog is not None else _catalog(staged, still=still)
    # The one choice, on the catalog's rows - the copy's own call (``restore_script._position_chain``).
    monkeypatch.setattr(restore_script, "_position_chain", lambda job, **_k: pc.choose(
        "sqlserver", rows, [], moment=parse_moment(asked) if asked else None, where=pc.SERVER,
        server_id="ACME-192-0-2-53", root="D:/SQLBK", databases=tuple(staged)))
    monkeypatch.setattr(restore_by_id, "_visible_dir", lambda job: "/b")
    monkeypatch.setattr(restore_by_id, "_sqlserver_port", lambda job, data_dir=None: 1433)
    job = SimpleNamespace(restore_id="DRILL", env={"MSSQL_USER": "dba"}, landing=landing_of(*staged),
                          env_secrets={}, overwrite_existing=False, checkdb_timeout_seconds=600, checkdb_jobs=1)
    steps = restore_by_id._plan_sqlserver(job, {}, point_in_time=asked, host={"host": "192.0.2.40"}, data_dir=None,
                                          catalog=object(), **({"resume": resume} if resume else {}))
    # Once for the whole plan, whatever it holds: a listing opens every staged file (ORD 531, run 26491). And the
    # staged headers only confirm the line: no listing is bounded by the moment's time.
    assert [(ask["kinds"], ask.get("database_name")) for ask in asks] == [(["full", "diff", "log"], None)]
    assert not asks[0].get("before") and not asks[0].get("after"), asks
    return steps


def _restores(steps: list[dict], db: str) -> list[tuple[str, bool]]:
    return [(step["request"]["backup_path"].rsplit("/", 1)[-1], step["request"]["with_recovery"]) for step in steps
            if step["op"] in ("restore-full", "restore-diff", "restore-log") and step["source_database"] == db]


def _expect(steps: list[dict], db: str) -> dict:
    return next(s["expect"] for s in steps if s["op"] == "expect" and s["expect"]["source_database"] == db)


def test_run_23953_a_database_with_no_log_restores_the_full_then_the_diff_with_no_stopat(monkeypatch):
    steps = _plan(monkeypatch, {"Damage": _files("Damage", logs=False), "Hr": _files("Hr", logs=True)})

    assert _restores(steps, "Damage") == [("Damage_FULL_20261211_180047Z.bak", False),
                                          ("Damage_DIFF_20261216_200338Z.bak", True)]
    assert not any("stopat" in s["request"] for s in steps if s.get("source_database") == "Damage"
                   and s["op"].startswith("restore-"))
    expect = _expect(steps, "Damage")
    assert expect["last_kind"] == "diff" and expect["stopat"] is False
    assert expect["still_until"] == "2026-12-17 05:03:53" and expect["still_logs"] == 1


def test_run_23953_the_stopat_rides_on_the_last_log_in_the_sources_clock(monkeypatch):
    steps = _plan(monkeypatch, {"Damage": _files("Damage", logs=False), "Hr": _files("Hr", logs=True)})

    assert _restores(steps, "Hr")[-1] == ("Hr_LOG_20261216_220335Z.trn", True)
    hr_log = next(s for s in steps if s["op"] == "restore-log" and s["source_database"] == "Hr")
    assert hr_log["request"]["stopat"] == "2026-12-17 05:01:34", "the moment in +07, read off the log's own header"
    assert _expect(steps, "Hr")["moment"] == "2026-12-17 05:01:34" and _expect(steps, "Hr")["stopat"] is True


def test_a_staged_backup_the_choice_did_not_take_is_not_applied(monkeypatch):
    files = _files("Damage", logs=False)
    files.append({**files[1], "path": "/b/Damage/DIFF/Damage_DIFF_20261218_200338Z.bak", "catalogued": False,
                  "finished_at": "2026-12-19 03:04:28", "first_lsn": "700", "last_lsn": "800",
                  "checkpoint_lsn": "700"})
    steps = _plan(monkeypatch, {"Damage": files})

    assert _restores(steps, "Damage")[-1] == ("Damage_DIFF_20261216_200338Z.bak", True)


def test_the_staging_is_read_once_however_many_databases_the_plan_holds(monkeypatch):
    """Run 26491: 12 databases, 1,104 files. The planner listed the folder per kind and per database, and a listing
    opens every file of the folder whatever it is asked for - 36 passes, 80 seconds each, before the first RESTORE."""
    names = [f"Db{n:02d}" for n in range(12)]
    asks: list[dict] = []
    steps = _plan(monkeypatch, {name: _files(name, logs=True) for name in names}, asks=asks)

    assert len(asks) == 1
    assert [_restores(steps, name)[-1][0] for name in names] == [f"{name}_LOG_20261216_220335Z.trn" for name in names]


def test_a_staged_file_whose_header_names_another_database_is_not_this_ones(monkeypatch):
    files = _files("Damage", logs=False)
    files[0] = {**files[0], "database_name": "Hr"}
    with pytest.raises(restore_by_id.RestoreByIdError, match="Damage_FULL_20261211_180047Z.bak, .* is not staged"):
        _plan(monkeypatch, {"Damage": files, "Hr": _files("Hr", logs=True)})


def test_a_chosen_full_not_staged_refuses_the_restore(monkeypatch):
    files = _files("Damage", logs=False)
    files[0] = {**files[0], "staged": False}
    with pytest.raises(restore_by_id.RestoreByIdError,
                       match="Damage_FULL_20261211_180047Z.bak, the FULL of the chain chosen by LSN from the catalog, "
                             "is not staged"):
        _plan(monkeypatch, {"Damage": files})


def test_a_staged_header_that_does_not_confirm_the_catalogs_lsns_refuses_the_restore(monkeypatch):
    files = _files("Damage", logs=False)
    catalog = _catalog({"Damage": files})
    files[1] = {**files[1], "last_lsn": "499"}
    with pytest.raises(restore_by_id.RestoreByIdError,
                       match=r"the staged Damage_DIFF_20261216_200338Z.bak is not the backup the catalog placed - its "
                             r"header says last LSN 499 \(the catalog: 500\)"):
        _plan(monkeypatch, {"Damage": files}, catalog=catalog)


def test_a_moment_whose_source_clock_cannot_be_read_off_the_last_file_refuses_the_restore(monkeypatch):
    files = _files("Hr", logs=True)
    files[2] = {**files[2], "finished_at": ""}
    with pytest.raises(restore_by_id.RestoreByIdError, match="the source's clock is not read off "
                                                              "Hr_LOG_20261216_220335Z.trn"):
        _plan(monkeypatch, {"Hr": files}, catalog=_catalog({"Hr": _files("Hr", logs=True)}))


def test_a_resumed_run_goes_on_from_the_lines_own_next_file(monkeypatch):
    resume = {"hr": {"restore_run_id": 23953, "file_name": "Hr_DIFF_20261216_200338Z.bak", "complete": False,
                     "after": "2026-12-17 03:04:28"}}
    steps = _plan(monkeypatch, {"Hr": _files("Hr", logs=True)}, resume=resume)

    assert _restores(steps, "Hr") == [("Hr_LOG_20261216_220335Z.trn", True)]
    continued = next(s["continued"] for s in steps if s["op"] == "continued")
    assert (continued["skipped"], continued["left"]) == (2, 1)


def test_a_resumed_run_whose_file_the_line_does_not_hold_cannot_be_continued(monkeypatch):
    resume = {"hr": {"restore_run_id": 23900, "file_name": "Hr_DIFF_20261210_200338Z.bak", "complete": False,
                     "after": "2026-12-11 03:04:28"}}
    with pytest.raises(restore_by_id.RestoreByIdError, match="that file is not in the chain to restore now"):
        _plan(monkeypatch, {"Hr": _files("Hr", logs=True)}, resume=resume)


@pytest.mark.real_line
def test_with_no_catalog_the_planner_refuses_rather_than_choose_from_the_staging():
    job = SimpleNamespace(restore_id="DRILL", db_type="sqlserver")
    with pytest.raises(restore_by_id.RestoreByIdError, match="DRILL: a restore applies the chain the backup "
                                                              "catalog's positions name, and no catalog is open"):
        restore_by_id._chosen(job, None, ASKED, engine="sqlserver")


def test_step_0_names_the_copys_files_in_the_order_the_line_applies_them(monkeypatch):
    """Step 0 of a restore onto another machine says each apply step's files before anything is staged: in the line's
    order, not the order the copy happens to list them - the same chain the planner applies after the copy (2.7.0.11).
    A file the line does not place keeps the copy's order, after the line's."""
    staged = {"SALES": _files("SALES", logs=True)}
    rows = _catalog(staged)
    monkeypatch.setattr(restore_script, "_position_chain", lambda job, **_k: pc.choose(
        "sqlserver", rows, [], moment=parse_moment(ASKED), where=pc.SERVER, server_id="ACME-192-0-2-53",
        root="D:/SQLBK", databases=("SALES",)))
    listed = ["SALES/LOG/SALES_LOG_20261216_220335Z.trn", "SALES/OTHER/stray.bak",
              "SALES/DIFF/SALES_DIFF_20261216_200338Z.bak", "SALES/FULL/SALES_FULL_20261211_180047Z.bak"]

    ordered = restore_by_id.in_line_order(SimpleNamespace(restore_id="DRILL"), object(), ASKED, listed)

    assert ordered == ["SALES/FULL/SALES_FULL_20261211_180047Z.bak", "SALES/DIFF/SALES_DIFF_20261216_200338Z.bak",
                       "SALES/LOG/SALES_LOG_20261216_220335Z.trn", "SALES/OTHER/stray.bak"]


def test_the_base_that_opens_the_database_says_why_no_log_follows(monkeypatch):
    steps = _plan(monkeypatch, {"Damage": _files("Damage", logs=False)})
    diff = next(s for s in steps if s["op"] == "restore-diff")

    # Run 23953's case: the logs after the diff end AT its last LSN - the database wrote nothing; said in full.
    why = ("no log applied: the 1 log backup(s) after Damage_DIFF_20261216_200338Z.bak end at its LSN 500 - nothing "
           "was written after it until 2026-12-17 05:03:53")
    assert diff["no_log"] == why
    assert why in restore_by_id.step_said(diff)
    assert why in restore_messages._chain_said(restore_by_id.step_facts(diff))


# --------------------------------------------------------------------------- #
# The END message: where each database landed, grouped by how
# --------------------------------------------------------------------------- #
def _landed(name, **over):
    item = {"database_name": name, "source_database": name, "state": "ONLINE", "asked": "the newest backup",
            "by_stopat": False, "chain_ends": "", "stop_at": None, "last_backup_finished": None,
            "last_backup_type": None, "verdict": "restored to the end of its chain"}
    item.update(over)
    return item


def test_to_the_newest_each_database_says_its_last_backup_and_how_long_it_stood_unchanged():
    said = restore_by_id.landed_said([
        _landed("DtradeProduction", last_backup_type="log", last_backup_finished="2026-12-19 20:54:00"),
        _landed("TMS", last_backup_type="log", last_backup_finished="2026-12-19 20:54:10"),
        _landed("Damage", last_backup_type="log", last_backup_finished="2026-12-19 01:11:00",
                still_until="2026-12-19 22:00:00", still_logs=83)])

    assert said.splitlines() == [
        "3 databases:",
        "• to its newest backup (2): DtradeProduction: LOG 2026-12-19 20:54:00; TMS: LOG 2026-12-19 20:54:10",
        "• to the newest: last backup with changes applied, the empty log(s) after it show nothing changed (1): "
        "Damage: LOG 2026-12-19 01:11:00, unchanged to 2026-12-19 22:00:00 (83 empty log(s))"]


def test_at_a_moment_the_stopat_ones_and_the_ones_needing_no_log_are_said_apart():
    said = restore_by_id.landed_said([
        _landed("Hr", asked="2026-12-17 05:01:34", by_stopat=True, stop_at="2026-12-17 05:01:34",
                last_backup_type="log", verdict="stopped at the moment asked"),
        _landed("Damage", asked="2026-12-17 05:01:34", last_backup_type="diff",
                last_backup_finished="2026-12-17 03:04:28")])

    assert said.splitlines() == [
        "2 databases:",
        "• at the moment asked, 2026-12-17 05:01:34, by STOPAT on a log (1): Hr",
        "• as at the moment asked: no log needed after the last backup applied (1): Damage: DIFF 2026-12-17 03:04:28"]


def test_a_cluster_with_no_record_says_what_was_planned():
    landed, off = restore_by_id.where_it_stopped(
        [{"database_name": "cluster 5432", "source_database": "cluster 5432", "planned": True, "engine": "postgresql",
          "moment": "", "stopat": False, "chain_ends": "2026-12-19 13:00:00 +00:00", "files": 2}], [])

    assert off == [] and landed[0]["verdict"] == "as planned"
    assert restore_by_id.landed_said(landed) == ("cluster 5432: newest WAL 2026-12-19 13:00:00 - to the end of the "
                                                 "archived WAL (as planned)")
