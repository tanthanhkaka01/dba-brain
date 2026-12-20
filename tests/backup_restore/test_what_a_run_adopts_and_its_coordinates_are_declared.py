"""What a backup run adopts of its entry's dead runs, and where each file sits in its log sequence, are declared
(2.2, 1.629).

The operator, 2026-12-15: *JSON in, JSON out, declared in the shared config - every function, every step*. Both
answers go on the backup run's row, and neither was declared. Each also had a second shape for a failure - a
lone ``{"error": ...}`` - so a reader of the row found ``dead`` or ``written`` on one run and nothing on the next.
A failure now answers the same object, empty, with its ``error``: ``output_backup_adopt`` (each run adopted an
``output_backup_adopted_run``) and ``output_chain_coordinates_fill``.
"""

from __future__ import annotations

from dbabrain.backup_restore import backup as B
from dbabrain.backup_restore import chain_coordinates as reader
from dbabrain.db.store import DbaBrainStore
from dbabrain.lib import shared_objects
from tests.backup_restore.test_a_run_that_died_has_what_it_wrote_catalogued_by_the_next_run import (  # noqa: F401
    LOG, _adopt, _log_scene, _msdb, world)


def _problems(object_name: str, record: dict) -> list:
    return shared_objects.check_record(object_name, record, where="test", in_config=False)


def test_an_adoption_and_the_coordinates_it_asked_hold_their_declarations(world):  # noqa: F811
    _log_scene(world)

    answer = _adopt(world, LOG, entry_jobs=[LOG], run_sql=_msdb)

    assert _problems("output_backup_adopt", answer) == []
    adopted = answer["adopted"][0]
    assert adopted["chain_coordinates"]["written"] == 2
    assert _problems("output_chain_coordinates_fill", adopted["chain_coordinates"]) == []


def test_an_adoption_that_fails_answers_the_same_object_empty_and_why(monkeypatch, tmp_path):
    monkeypatch.setattr(B, "load_backup_jobs", lambda _p: (_ for _ in ()).throw(OSError("config unreadable")))

    answer = B._adopt_dead_runs(LOG, config_path=tmp_path / "x.json", store=DbaBrainStore(tmp_path / "s.sqlite"),
                                catalog=object(), started_at="2026-12-15T00:52:55Z", data_dir=None, key=None,
                                key_base64=None)

    assert _problems("output_backup_adopt", answer) == []
    assert (answer["dead"], answer["adopted"], answer["error"]) == (0, [], "OSError: config unreadable")


def test_a_coordinates_read_that_fails_answers_its_counts_at_zero_and_why():
    class Broken:
        def files_without_coordinates(self, **_kw):
            raise RuntimeError("store down")

    answer = reader.after_run(Broken(), backup_run_id=1, engine="sqlserver", server_id="SRC")

    assert _problems("output_chain_coordinates_fill", answer) == []
    assert answer["asked"] == answer["written"] == 0 and "store down" in answer["error"]


def test_a_count_said_as_text_is_caught():
    adopted = {"job_run_id": 7, "job": "log", "backup_run_id": 3, "files": "2", "names": []}

    assert [finding["field"] for finding in _problems("output_backup_adopted_run", adopted)] == ["files"]
