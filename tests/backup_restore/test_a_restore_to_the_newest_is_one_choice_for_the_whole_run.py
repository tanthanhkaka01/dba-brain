"""A restore to the newest applies the chain it copied, whatever is backed up while it copies (ORD 531, run 26349).

Restore run 26349 (2026-12-23, the December drill's second round) restored two databases to the newest. The copy chose
the chain at 17:01:57Z and took eight minutes; a log backup was catalogued at 17:06:56Z; the planner asked the one
choice again at 17:09:46Z, was given a chain one log longer, found that log not staged and refused the run - nothing
restored, every time a copy outlasts the source's log interval. The choice was one procedure (2.7.0.11) and not one
answer: it is asked by step 0, by the copy and by the planner, and each read the catalog as it stood then.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import restore_by_id, restore_flow, restore_script
from tests.backup_restore.test_every_restore_has_a_run_row import _script, catalog  # noqa: F401 - the fixture


def _row(name: str, kind: str, first: int, last: int, ended: str, **over) -> dict:
    return {"file_id": last, "backup_run_id": last, "backup_id": "LOG", "file_name": name, "file_type": kind,
            "database_name": "APP", "host_path": f"D:/SQLBK/APP/{kind}/{name}", "verdict": "ok", "state": "present",
            "offload_state": "verified", "backup_ended_at": ended, "chain_first": str(first), "chain_last": str(last),
            "chain_checkpoint": None, "chain_diff_base": None, **over}


FULL = _row("APP_FULL_20261216_180012Z.bak", "FULL", 100, 200, "2026-12-16T18:00:18Z", chain_checkpoint="150")
FIRST = _row("APP_LOG_20261222_165220Z.trn", "LOG", 200, 300, "2026-12-22T16:52:20Z")
#: Backed up while the run was copying.
LATER = _row("APP_LOG_20261222_170656Z.trn", "LOG", 300, 400, "2026-12-22T17:06:56Z")
JOB = SimpleNamespace(db_type="sqlserver", server_id="ACME-192-0-2-197", label="restore_id=DRILL", restore_id="DRILL",
                      restore_from="repository", source_backup_host_dir="D:/SQLBK", restore_all_databases=False,
                      landing=SimpleNamespace(all_databases=False, mappings=()))


class _GrowingCatalog:
    """A catalog a log is written to after its first reading."""

    def __init__(self) -> None:
        self.rows, self.readings = [FULL, FIRST], 0

    def position_rows(self, *, server_id, engine):
        self.readings += 1
        answer = list(self.rows)
        if LATER not in self.rows:
            self.rows.append(LATER)
        return answer, []


def _names(monkeypatch, catalog) -> list[tuple[str, ...]]:
    monkeypatch.setattr(restore_script, "_chain_databases", lambda job: {"databases": ("APP",)})
    copied = restore_script._position_chain(JOB, catalog=catalog, point_in_time="", from_repository=True)
    applied = restore_by_id._chosen(JOB, catalog, "", engine="sqlserver")
    return [tuple(item.name for item in chosen.line_of("APP").files) for chosen in (copied, applied)]


def test_the_catalog_read_twice_gives_the_planner_a_log_the_copy_never_took(monkeypatch):
    """What run 26349 met - the reading below is what the run no longer does."""
    copied, applied = _names(monkeypatch, _GrowingCatalog())

    assert applied == (*copied, LATER["file_name"])


def test_one_run_copies_and_applies_one_chain_whatever_is_backed_up_meanwhile(monkeypatch):
    growing = _GrowingCatalog()
    copied, applied = _names(monkeypatch, restore_flow.OneReading(growing))

    assert copied == applied == (FULL["file_name"], FIRST["file_name"])
    assert growing.readings == 1


@pytest.mark.usefixtures("restore_targets_are_lab")
def test_a_run_hands_every_step_its_one_reading(monkeypatch, catalog):  # noqa: F811
    """The door every restore goes through: what step 0 is planned with is what the planner is given later."""
    given = []
    real = restore_flow.plan
    monkeypatch.setattr(restore_flow, "plan", lambda prep, *, catalog, **kw: (
        given.append((prep.catalog, catalog)), real(prep, catalog=catalog, **kw))[1])

    _script(monkeypatch, catalog, remote=True)

    [(prepared, planned)] = given
    assert isinstance(planned, restore_flow.OneReading) and prepared is planned


def test_the_next_run_reads_the_catalog_again():
    growing = _GrowingCatalog()
    first = restore_flow.OneReading(growing).position_rows(server_id="S", engine="sqlserver")[0]
    second = restore_flow.OneReading(growing).position_rows(server_id="S", engine="sqlserver")[0]

    assert LATER not in first and LATER in second


class _GrowingExports:
    """A catalog of an Oracle instance's exports: a dump is written to it after its first reading."""

    def __init__(self) -> None:
        self.runs = [{"backup_run_id": 1, "ended_at": "2026-12-22T15:00:00Z"}]
        self.files = [{"backup_run_id": 1, "file_name": "ORCL_1.dmp", "file_type": "EXP_DUMP"}]

    def oracle_chain_rows(self, *, server_id):
        answer = list(self.runs), list(self.files)
        self.runs.append({"backup_run_id": 2, "ended_at": "2026-12-22T17:00:00Z"})
        self.files.append({"backup_run_id": 2, "file_name": "ORCL_2.dmp", "file_type": "EXP_DUMP"})
        return answer


def test_an_import_takes_the_dump_the_copy_took_whatever_is_exported_meanwhile():
    """An export's dump is chosen by its run, not by a position: a read of its own, asked again by every step."""
    job = SimpleNamespace(db_type="oracle", server_id="S", label="restore_id=IMP", oracle_restore_method="imp")
    reading = restore_flow.OneReading(_GrowingExports())
    copied, applied = (restore_script._oracle_recorded_pieces(job, catalog=reading, point_in_time="")[0]
                       for _step in ("the copy", "the planner"))

    assert copied == applied == ["ORCL_1.dmp"]


def test_everything_else_is_the_catalog_itself():
    store = SimpleNamespace(position_rows=None, run_files=lambda run_id: [run_id])

    assert restore_flow.OneReading(store).run_files(7) == [7]
