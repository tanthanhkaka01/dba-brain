"""A program that goes on with a stored result is told when the row does not hold it.

One reader of ``sql_runs.result_json`` is not a person: a bot command with a ``result_file`` runs a task, takes one cell of
the newest run's stored result and sends it as a file. Since a row keeps a result only under the node's
``stored_result.max_bytes``, the row it reads may hold the size of a result instead of the result. Handed on as it is, that
row says *Result column not found* - which sends a reader to the SQL, where nothing is wrong. So the store's own read refuses
it, with what the row says: how large it was, the number it was over, and the file.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.db import DbaBrainStore, backend
from dbabrain.lib import errors
from dbabrain.sql_tasks import runner
from dbabrain.telegram import command_cli
from dbabrain.telegram.command_cli import create_sql_run_result_file, safe_error_summary

CELL = json.dumps({"tickets": ["x" * 2_000]})
RESULT = {"row_count": 1, "files": [{"file_name": "sql/014.sql",
                                     "result_sets": [{"columns": ["ResultJson"], "rows": [[CELL]], "truncated": False}]}]}
FILE = {"path": "/app/tools/dbabrain/runtime/output/sql_tasks/sql_014_export_20260101T000000Z.json", "format": "json",
        "bytes": 2_100, "rows": 1}


def _store(tmp_path, *, max_bytes, output_file=None):
    store = DbaBrainStore(tmp_path / "store.sqlite")
    run_id = store.insert_sql_run(
        run_key="14|1", sql_id=14, sql_code="SQLSERVER-014", target_no=1, server_id="ACME-192-0-2-10", db_type="sqlserver",
        service_name="svc", instance_name="inst", database_name="APPDB", credential_name="cred", status="running",
        level="logging", message="started", started_at="2026-01-01T00:00:00Z")
    kept, facts = runner.result_for_row(RESULT, max_bytes=max_bytes, output_file=output_file)
    store.update_sql_run(sql_run_id=run_id, status="done", level="logging", message="finished",
                         finished_at="2026-01-01T00:00:05Z", row_count=1, result=kept, metadata={"result": facts})
    return store


def test_a_result_under_the_number_reaches_the_program_whole(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(command_cli, "TOOL_ROOT", tmp_path)
    answer = create_sql_run_result_file(store=_store(tmp_path, max_bytes=100_000), config={"sql_id": 14}, values={})

    with open(answer["file_path"], encoding="utf-8") as written:
        assert written.read() == CELL


@pytest.mark.parametrize("output_file, said", [(FILE, FILE["path"]), (None, "It wrote no file")], ids=["a file", "none"])
def test_a_result_left_out_is_refused_with_its_size_the_number_and_the_file(tmp_path, output_file, said) -> None:
    store = _store(tmp_path, max_bytes=1_000, output_file=output_file)

    with pytest.raises(errors.OperationFailed) as caught:
        store.fetch_latest_sql_run_for_sql_id(sql_id=14)

    text = str(caught.value)
    assert "1 row(s)" in text and "stored_result.max_bytes (1000)" in text and said in text


def test_the_chat_hears_that_reason_and_not_that_a_column_is_missing(tmp_path, monkeypatch) -> None:
    """An error reaches a chat cut at 300 characters: the size, the number and the file must stand before that."""
    monkeypatch.setattr(command_cli, "TOOL_ROOT", tmp_path)
    store = _store(tmp_path, max_bytes=1_000, output_file=FILE)

    with pytest.raises(errors.OperationFailed) as caught:
        create_sql_run_result_file(store=store, config={"sql_id": 14}, values={})

    shown = safe_error_summary(caught.value)
    assert "column" not in shown and "stored_result.max_bytes (1000)" in shown and FILE["path"] in shown


def test_a_task_with_no_run_is_still_no_run(tmp_path) -> None:
    assert _store(tmp_path, max_bytes=1_000).fetch_latest_sql_run_for_sql_id(sql_id=15) is None


def test_the_column_is_text_on_postgresql_as_on_sqlite() -> None:
    """The read parses the column's text. PostgreSQL's ``json`` would come back parsed already without the store's own
    mapping, and a dict's text is not JSON: every read of it would fail there and pass here."""
    assert backend._POSTGRES_READS[114]('{"left_out": {}}') == '{"left_out": {}}'
