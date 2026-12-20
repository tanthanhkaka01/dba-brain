"""The RMAN chain a backup run records, and what asking for it answers, have one form each (2.2, 1.633).

The operator, 2026-12-15: *JSON in, JSON out, declared - with real types*; and 2026-12-16: *one name, one shape*. An
Oracle run keeps the chain its source's RMAN names (1.380) in ``backup_runs.rman_chain_json``: it was ``{"pieces"}``
or ``{"error"}``, each with its own keys. And the step that asked answered ``pieces`` as a COUNT while the row's
``pieces`` is the LIST. The row is now ``output_rman_chain_record`` - ``pieces`` (empty when it failed), ``error``,
``clock_offset_minutes``, ``recorded_at`` - and the step's answer ``output_rman_chain_asked`` with ``piece_count``.
A restore from the repository reads the rows recorded before it as well.
"""

from __future__ import annotations

import json

from dbabrain.backup_restore import workflow
from dbabrain.lib import shared_objects
from dbabrain.lib.restore import oracle_chain
from tests.backup_restore.test_an_oracle_restore_from_the_repository_copies_the_chain_recorded_at_backup import (  # noqa: F401
    _Catalog, _ctx, _item, asked, catalog)


def _problems(object_name: str, record) -> list:
    return shared_objects.check_record(object_name, record, where="test", in_config=False)


def _recorded(catalog, run_id: int) -> dict:  # noqa: F811
    with catalog.connect() as conn:
        row = conn.execute("SELECT rman_chain_json FROM backup_runs WHERE backup_run_id = ?", (run_id,)).fetchone()
    return json.loads(row["rman_chain_json"])


def _run(catalog, hour: int) -> int:  # noqa: F811
    return catalog.record_backup(run={"backup_id": "ORA_DB", "server_id": "ORA-SRC", "engine": "oracle",
                                      "level": "full", "started_at": f"2026-12-16T{hour:02d}:00:00Z",
                                      "ended_at": f"2026-12-16T{hour:02d}:10:00Z", "status": "DONE"}, files=[])


def test_a_chain_recorded_and_one_that_could_not_be_asked_have_one_form(catalog):  # noqa: F811
    kept, failed = _run(catalog, 1), _run(catalog, 2)
    catalog.record_rman_chain(kept, pieces=["l0b", "l0a"], clock_offset_minutes=420)
    catalog.record_rman_chain(failed, error="RMAN-06004: catalog not available")

    assert {key for key in _recorded(catalog, kept)} == {key for key in _recorded(catalog, failed)}
    assert _problems("output_rman_chain_record", _recorded(catalog, kept)) == []
    assert _problems("output_rman_chain_record", _recorded(catalog, failed)) == []
    assert _recorded(catalog, failed)["pieces"] == [] and _recorded(catalog, kept)["error"] is None


def test_a_restore_reads_a_failed_record_as_no_chain_old_or_new():
    old = {"backup_run_id": 1, "level": "full", "ended_at": "x", "rman_chain_json": json.dumps({"error": "boom"})}
    new = {"backup_run_id": 2, "level": "full", "ended_at": "x", "rman_chain_json": json.dumps(
        {"pieces": [], "error": "boom", "clock_offset_minutes": None, "recorded_at": "2026-12-16T01:00:00Z"})}

    runs = oracle_chain.runs_from_rows([old, new], [])

    assert [(run.pieces, run.error) for run in runs] == [(None, "boom"), (None, "boom")]


def test_asking_answers_a_count_under_its_own_name(asked):  # noqa: F811
    answer = workflow._record_rman_chain(_item(), run_id=7, ctx=_ctx(_Catalog([{"host_path": "/srv/b/l0a"}])))

    assert _problems("output_rman_chain_asked", answer) == []
    assert answer["piece_count"] == 2 and "pieces" not in answer


def test_a_count_named_pieces_is_caught():
    said = _problems("output_rman_chain_asked", {"pieces": 2, "clock_offset_minutes": None, "error": None})

    assert sorted((finding["kind"], finding["field"]) for finding in said) == [("missing", "piece_count"),
                                                                              ("unknown", "pieces")]
