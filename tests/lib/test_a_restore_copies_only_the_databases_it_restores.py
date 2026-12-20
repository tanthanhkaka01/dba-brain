"""The copy of a SQL Server restore takes the chains of the databases the entry restores, and no other (0.39.0, 1.362).

A server's backup folder - and its copy on the repository - holds every database that server backs
up. A restore entry names the ones it restores; the copy before it took the chain of **every**
database under the folder. Two things followed, both found reading the restore for 1.362:

* the others' chains travelled for nothing - and from an encrypted repository each of their files
  was decrypted on the way, the slow half of a restore;
* a point in time refused the whole copy when a database nobody had asked for had no full before the
  moment, though the one asked for did.

So the entry's statement (``database_mappings``) narrows the chain to those databases. Since 2.2.0 (1.592) the chain
is read by LSN from the backup catalog (``lib.restore.position_chain.choose_sqlserver``), never from the folder's
names, and the databases are the catalog's ``database_name`` - the name the BACKUP carries. A named database the
catalog holds no backup of is said by name. ``restore_all_databases`` narrows nothing: every database is the
restore's, and one with no full by the moment is said and left out, never a refusal of the others.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import restore_script
from dbabrain.common import backup_copy, cli_backup_copy
from dbabrain.lib.restore.landing import Landing

ROOT = "/mnt/nas/SRV"


def _row(database, kind, name, ended, first, last, **more):
    return {"file_name": name, "file_type": kind, "database_name": database, "state": "present", "verdict": "ok",
            "host_path": f"{ROOT}/{database}/{kind}/{name}", "backup_ended_at": ended, "chain_first": str(first),
            "chain_last": str(last), **{key: str(value) for key, value in more.items()}}


#: A folder holding two databases, as the catalog holds it: each backup's LSNs and end.
CATALOG = [
    _row("APP", "FULL", "APP_FULL_20261112_043500Z.bak", "2026-11-12T04:35:50Z", 100, 200, chain_checkpoint=150),
    _row("APP", "LOG", "APP_LOG_20261112_050000Z.trn", "2026-11-12T05:00:05Z", 190, 300),
    _row("APP", "LOG", "APP_LOG_20261112_060000Z.trn", "2026-11-12T06:00:05Z", 300, 400),
    _row("HR", "FULL", "HR_FULL_20261112_053000Z.bak", "2026-11-12T05:30:40Z", 500, 600, chain_checkpoint=550),
    _row("HR", "LOG", "HR_LOG_20261112_060000Z.trn", "2026-11-12T06:00:07Z", 590, 700),
]


def _job(landing):
    return SimpleNamespace(label="R", restore_id="R", db_type="sqlserver", server_id="SRV",
                           source_backup_host_dir=ROOT, landing=landing)


def _chain(databases=(), moment=""):
    landing = (Landing(names=tuple((name, name) for name in databases), all_databases=False) if databases
               else Landing(names=(), all_databases=True))
    catalog = SimpleNamespace(position_rows=lambda server_id, engine: (CATALOG, []))
    chosen = restore_script._position_chain(_job(landing), catalog=catalog, point_in_time=moment,
                                            from_repository=False)
    return set(chosen.include)


# --------------------------------------------------------------------------- #
# The chain
# --------------------------------------------------------------------------- #
def test_a_named_database_brings_its_own_chain_and_no_other():
    assert _chain(["APP"]) == {"APP/FULL/APP_FULL_20261112_043500Z.bak", "APP/LOG/APP_LOG_20261112_050000Z.trn",
                               "APP/LOG/APP_LOG_20261112_060000Z.trn"}
    assert all(path.startswith("HR/") for path in _chain(["HR"]))


def test_with_no_database_named_every_database_travels():
    assert {path.split("/")[0] for path in _chain()} == {"APP", "HR"}


def test_a_database_is_found_whatever_the_case_it_is_named_in():
    assert _chain(["app"]) == _chain(["APP"])


def test_a_point_in_time_is_not_refused_for_a_database_nobody_asked_for():
    """05:10Z is after APP's full and before HR's: HR has no chain at that moment - said, not a refusal."""
    moment = "2026-11-12 05:10:00 +00:00"

    assert _chain(moment=moment) == {"APP/FULL/APP_FULL_20261112_043500Z.bak",
                                     "APP/LOG/APP_LOG_20261112_050000Z.trn", "APP/LOG/APP_LOG_20261112_060000Z.trn"}
    # Named, it is refused saying the moments HR restores to (1.605).
    with pytest.raises(restore_script.CopyNotProvenError, match="HR: 2026-11-12 05:10:00 UTC is outside what the "
                                                                "valid backups restore to - from 2026-11-12 05:30:40"):
        _chain(["HR"], moment=moment)


def test_a_named_database_the_catalog_does_not_hold_is_said_by_name():
    with pytest.raises(restore_script.CopyNotProvenError, match="no backup of SALES at the server"):
        _chain(["APP", "SALES"])


@pytest.mark.parametrize("engine", ["postgresql", "oracle"])
def test_a_whole_instance_backup_has_no_chain_of_one_database(engine):
    with pytest.raises(backup_copy.ChainUnknownError, match="whole instance|read by LSN"):
        backup_copy.chain_include(engine, object(), source_dir="/b", databases=("HR",))


# --------------------------------------------------------------------------- #
# The request
# --------------------------------------------------------------------------- #
def test_prepare_staging_reads_the_names_from_its_chain_object(monkeypatch):
    seen = {}
    monkeypatch.setattr(backup_copy, "chain_include",
                        lambda db_type, source, **kw: seen.update(kw) or ("APP/FULL/a.bak",))

    cli_backup_copy._chain({"chain": {"db_type": "oracle", "databases": [" APP ", "HR"]}}, object(), "/b")

    assert seen["databases"] == ("APP", "HR")


@pytest.mark.parametrize("databases", ["APP,HR", ["APP", ""], [1], {"APP": 1}])
def test_a_mistyped_list_is_refused(databases):
    with pytest.raises(ValueError, match="chain.databases must be a list of database names"):
        cli_backup_copy._chain({"chain": {"db_type": "sqlserver", "databases": databases}}, object(), "/b")


def test_the_request_is_one_the_reference_takes():
    from dbabrain.lib import request_check

    request = {"source": {"host": "h"}, "source_dir": "/b", "plan_only": True,
               "chain": {"db_type": "sqlserver", "point_in_time": "", "databases": ["APP"]}}
    assert request_check.refusal(request_check.check("prepare-staging", request)) == ""


# --------------------------------------------------------------------------- #
# The entry's statement reaches the copy
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("landing, expected", [
    (Landing(names=(("APP", "APP"), ("HR", "HR_COPY")), all_databases=False), {"databases": ["APP", "HR"]}),
    (Landing(names=(), all_databases=True), {}),
    (None, {}),
])
def test_the_copy_is_told_the_databases_the_entry_names(landing, expected):
    """By the name the BACKUP carries - the folder knows nothing of the name it will land under."""
    assert restore_script._chain_databases(SimpleNamespace(landing=landing)) == expected


def test_the_dry_runs_plan_copies_the_same_chain(monkeypatch):
    asked = []

    def run(op, request, **_kw):
        asked.append(request)
        return {"files": [], "include": request.get("include") or []}

    monkeypatch.setattr(restore_script.common_cli, "run", run)
    monkeypatch.setattr(restore_script, "_ssh_login", lambda target, **_k: {"host": "h"})
    job = SimpleNamespace(**vars(_job(Landing(names=(("APP", "APP_COPY"),), all_databases=False))),
                          backup_dir="C:\\SQLBK", restore_from="server", target_backup_dir="/s/R",
                          target_server_id="TGT", copy_selection="chain", copy_recent_hours=24, staging_marker="")

    restore_script.plan_transfer(job, source=SimpleNamespace(container_name="", server_id="SRV"),
                                 target=SimpleNamespace(), catalog=SimpleNamespace(
                                     position_rows=lambda server_id, engine: (CATALOG, [])))

    assert "chain" not in asked[0] and all(path.startswith("APP/") for path in asked[0]["include"])
