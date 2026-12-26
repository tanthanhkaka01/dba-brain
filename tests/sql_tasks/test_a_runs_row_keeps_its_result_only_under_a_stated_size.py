"""A SQL task run's row says what the run did; it is not where the result is kept, unless the result is small.

Every row a run had fetched went into ``sql_runs.metadata_json``, up to 50,000 of them for a task that writes a file, and
the first hundred of each set into ``result_json`` beside it. Neither had a bound in bytes: a task that returns one row
with a whole export in one cell left 30 MB in each column, and that row was in every backup of the store from then on.
Nothing read it back but a person who went looking.

So the metadata says what ran and how large its result was, ``result_json`` alone holds the result, and only while it is
no larger than the node states (``stored_result.max_bytes`` in ``sql_targets.json``). What is left out is said in the row:
how many bytes and rows, and where the file is. A row that said nothing would read as a run that returned nothing.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from conftest import patch_sql_runner, whole
from tests.db.test_sql_task_claims import inventory_and_credentials, sql_command, sql_target

from dbabrain.db import DbaBrainStore
from dbabrain.lib import errors, sql_task_catalog
from dbabrain.sql_tasks import runner, runner_output

NEEDLE = "a-value-of-the-result"


def _set(rows, columns=("name", "qty"), **over):
    return {"columns": list(columns), "rows": [list(row) for row in rows], "truncated": False, **over}


def _run(tmp_path, monkeypatch, *, answers, max_bytes, output_format="none", output_chat_id="", trigger="scheduled",
         logging=True):
    """One real run on a SQLite store; ``answers`` is what each file returned - a list of result sets, or an exception.
    Answers the row as it was written, its two JSON columns read, and the messages queued."""
    data_dir = tmp_path / "data"
    (data_dir / "sql").mkdir(parents=True)
    names = [f"sql/{number:03d}.sql" for number in range(1, len(answers) + 1)]
    for name in names:
        (data_dir / name).write_text("SELECT 1;", encoding="utf-8")
    left = iter(answers)

    def execute(**_kwargs):
        answer = next(left)
        if isinstance(answer, Exception):
            raise answer
        return {"row_count": sum(len(item["rows"]) for item in answer), "result_sets": answer}

    sent: list[dict] = []
    patch_sql_runner(monkeypatch, "execute_sql", execute)
    patch_sql_runner(monkeypatch, "log_event", lambda *_a, **_k: None)
    patch_sql_runner(monkeypatch, "queue_message", lambda message, **_k: sent.append(message))
    target = sql_target(output_format=output_format)
    if not logging:
        target = dataclasses.replace(target, logging_on_run=runner.NotifyRule())
    inventory, credentials = inventory_and_credentials()
    store = DbaBrainStore(tmp_path / "store.sqlite")
    runner.run_one_sql_task(
        store=store, data_dir=data_dir, telegram_groups={"logging": "chat-1"},
        command=sql_command(script_type="array", script_files=tuple(names)), target=target, inventory=inventory,
        credentials=credentials, secrets={}, logger=None, output_chat_id=output_chat_id, trigger=trigger,
        stored_result_max_bytes=max_bytes)
    with store.connect() as conn:
        (row,) = conn.execute("SELECT status, row_count, result_json, metadata_json FROM sql_runs").fetchall()
    return {"status": row["status"], "row_count": row["row_count"], "result_text": row["result_json"],
            "metadata_text": row["metadata_json"], "result": json.loads(row["result_json"]),
            "metadata": json.loads(row["metadata_json"])}, sent


# --------------------------------------------------------------------------- #
# One place, and only under the number
# --------------------------------------------------------------------------- #
def test_a_small_result_is_kept_once_and_the_metadata_holds_none_of_it(tmp_path, monkeypatch) -> None:
    row, _sent = _run(tmp_path, monkeypatch, answers=[[_set([[NEEDLE, 5]])]], max_bytes=100_000, trigger="forced")

    assert row["result"]["files"][0]["result_sets"][0]["rows"] == [[NEEDLE, 5]]
    assert NEEDLE not in row["metadata_text"], "every row was in both columns"
    (ran,) = row["metadata"]["file_results"]
    assert (ran["file_name"], ran["status"], ran["row_count"]) == ("sql/001.sql", "done", 1)
    assert "result_sets" not in ran
    # What a program reads in the metadata is still there: the SLA counts a forced run by it.
    assert row["metadata"]["trigger"] == "forced"


def test_a_single_huge_cell_is_left_out_and_the_row_says_how_large_it_was(tmp_path, monkeypatch) -> None:
    """The row that grew to 60 MB held one row. A limit on rows never sees it."""
    row, _sent = _run(tmp_path, monkeypatch, answers=[[_set([[NEEDLE + "x" * 500_000]], ("ResultJson",))]],
                      max_bytes=100_000)

    assert row["status"] == "done" and row["row_count"] == 1
    assert NEEDLE not in row["result_text"] and NEEDLE not in row["metadata_text"]
    left_out = row["result"]["left_out"]
    assert left_out["rows"] == 1 and left_out["max_bytes"] == 100_000 and left_out["bytes"] > 500_000
    assert left_out["file"] is None, "this target writes no file, and the row does not name one"
    facts = row["metadata"]["result"]
    assert (facts["left_out"], facts["kept_rows"], facts["kept_bytes"]) == (True, 0, 0)
    assert facts["bytes"] == left_out["bytes"]
    assert len(row["result_text"]) + len(row["metadata_text"]) < 5_000


def test_the_size_is_that_of_the_text_the_row_holds_to_the_byte(tmp_path, monkeypatch) -> None:
    """Measured on another text - escaped, or counted in characters - the number would bound something else. The name
    is not ASCII on purpose: it takes more bytes than characters."""
    answers = [[_set([["Nguy\u1ec5n V\u0103n \u0110\u1ee9c", 5]])]]
    result = {"row_count": 1, "files": [{"result_sets": answers[0]}]}
    exact = runner_output.json_bytes(result)

    kept, facts = runner.result_for_row(result, max_bytes=exact, output_file=None)
    assert facts["kept_bytes"] == exact and "left_out" not in kept
    left, facts = runner.result_for_row(result, max_bytes=exact - 1, output_file=None)
    assert left["left_out"]["bytes"] == exact and facts["left_out"] is True

    row, _sent = _run(tmp_path, monkeypatch, answers=answers, max_bytes=100_000)
    assert row["metadata"]["result"]["kept_bytes"] == len(row["result_text"].encode("utf-8"))


def test_the_first_rows_of_a_long_result_are_kept_and_the_row_says_there_were_more(tmp_path, monkeypatch) -> None:
    rows = [[f"{NEEDLE}-{number}", number] for number in range(250)]
    row, _sent = _run(tmp_path, monkeypatch, answers=[[_set(rows, truncated=True)]], max_bytes=100_000)

    held = row["result"]["files"][0]["result_sets"][0]
    assert len(held["rows"]) == runner.STORED_RESULT_MAX_ROWS and held["rows_omitted"] == 150
    facts = row["metadata"]["result"]
    assert (facts["rows"], facts["kept_rows"], facts["left_out"]) == (250, 100, False)
    assert facts["truncated"] is True, "the server had more rows than the run fetched"
    assert facts["bytes"] > facts["kept_bytes"]


def test_a_result_is_never_larger_in_its_row_than_it_was() -> None:
    """Saying that one tiny row was dropped takes more bytes than the row. Kept trimmed, a result of N bytes would be
    left out for being over N, and its row would say so."""
    result = {"row_count": 101, "files": [{"result_sets": [_set([[1]] * 101, ("n",))]}]}
    whole_bytes = runner_output.json_bytes(result)
    assert runner_output.json_bytes(runner.trim_result_for_store(result)) > whole_bytes

    kept, facts = runner.result_for_row(result, max_bytes=whole_bytes, output_file=None)

    assert facts["left_out"] is False and facts["kept_bytes"] == whole_bytes
    assert len(kept["files"][0]["result_sets"][0]["rows"]) == 101


def test_a_value_no_encoding_takes_is_measured_and_does_not_fail_the_run() -> None:
    """A broken pair in an nvarchar. The SQL has committed by the time its result is measured."""
    result = {"row_count": 1, "files": [{"result_sets": [_set([["\ud800"]], ("n",))]}]}
    _kept, facts = runner.result_for_row(result, max_bytes=100_000, output_file=None)
    assert facts["left_out"] is False


def test_the_row_says_where_it_connected_and_copies_no_record_of_the_configuration(tmp_path, monkeypatch) -> None:
    """The server's whole inventory record went into every run - its metric settings, how its host is reached - and the
    login's record beside it. That was three quarters of what these rows held, read by nothing, and readable by whoever
    may read this table, who is not whoever may read those files."""
    inventory, credentials = inventory_and_credentials()
    record = inventory[0]["databases"][0]
    record.update({"metrics": {"metric_overrides": {"X": {"threshold": 1}}}, "cmd_access": {"username": "host-login"}})
    credentials[0]["credentials"][0].update({"username": "the-login", "password": "the-password", "role": "SYSDBA"})
    monkeypatch.setitem(_run.__globals__, "inventory_and_credentials", lambda: (inventory, credentials))

    row, _sent = _run(tmp_path, monkeypatch, answers=[[]], max_bytes=100_000)

    assert row["status"] == "done"
    assert row["metadata"]["connected_to"] == {"host": "127.0.0.1", "port": 1433}
    assert not {"database", "credential"} & set(row["metadata"])
    for copied in ("metric_overrides", "host-login", "the-login", "the-password", "SYSDBA"):
        assert copied not in row["metadata_text"], copied


def test_a_run_whose_server_is_not_in_the_inventory_says_nothing_of_a_connection(tmp_path, monkeypatch) -> None:
    monkeypatch.setitem(_run.__globals__, "inventory_and_credentials", lambda: ([], []))
    row, _sent = _run(tmp_path, monkeypatch, answers=[[]], max_bytes=100_000)
    assert row["status"] == "error" and "connected_to" not in row["metadata"]


# --------------------------------------------------------------------------- #
# The file
# --------------------------------------------------------------------------- #
def test_the_row_names_the_file_its_size_and_its_rows(tmp_path, monkeypatch) -> None:
    """The path was in the Telegram message's row alone: a run said a file had been asked for, never which."""
    rows = [[f"{NEEDLE}-{number}", number] for number in range(3000)]
    row, sent = _run(tmp_path, monkeypatch, answers=[[_set(rows)]], max_bytes=1_000, output_format="csv")

    named = row["metadata"]["result"]["file"]
    path = Path(named["path"])
    assert path.is_file() and named["bytes"] == path.stat().st_size
    assert (named["rows"], named["format"]) == (3000, "csv")
    assert row["result"]["left_out"]["file"] == named, "either column answers alone"
    assert row["result"]["left_out"]["rows"] == 3000
    (document,) = [item for item in sent if "document_path" in item["metadata"]]
    assert document["metadata"]["document_path"] == named["path"]


def test_a_workbook_is_said_to_hold_the_one_table_it_holds(tmp_path, monkeypatch) -> None:
    answers = [[_set([["a", 1], ["b", 2]]), _set([["c"]], ("other",))]]
    row, _sent = _run(tmp_path, monkeypatch, answers=answers, max_bytes=100_000, output_format="xlsx")

    assert row["metadata"]["result"]["rows"] == 3
    assert row["metadata"]["result"]["file"]["rows"] == 2
    assert "not in the file" in row["metadata"]["output_note"]


def test_a_task_that_returned_nothing_names_no_file(tmp_path, monkeypatch) -> None:
    row, _sent = _run(tmp_path, monkeypatch, answers=[[]], max_bytes=100_000, output_format="csv")

    assert row["metadata"]["result"]["file"] is None and row["metadata"]["result"]["rows"] == 0
    assert "returned no result set" in row["metadata"]["output_note"]


# --------------------------------------------------------------------------- #
# A run that failed, and the chat
# --------------------------------------------------------------------------- #
def test_a_failed_run_keeps_what_the_files_before_it_returned_under_the_same_number(tmp_path, monkeypatch) -> None:
    """It is what somebody reads to decide whether to run the rest. It stood in the metadata alone, with no bound."""
    row, _sent = _run(tmp_path, monkeypatch, answers=[[_set([[NEEDLE, 5]])], RuntimeError("boom")], max_bytes=100_000)

    assert row["status"] == "error"
    assert row["result"]["files"][0]["result_sets"][0]["rows"] == [[NEEDLE, 5]]
    assert NEEDLE not in row["metadata_text"]
    assert [item["file_name"] for item in row["metadata"]["file_results"]] == ["sql/001.sql"]


def test_a_failed_runs_large_result_is_left_out_too(tmp_path, monkeypatch) -> None:
    row, _sent = _run(tmp_path, monkeypatch, answers=[[_set([[NEEDLE * 50_000, 5]])], RuntimeError("boom")],
                      max_bytes=100_000)

    assert row["status"] == "error" and row["result"]["left_out"]["rows"] == 1
    assert NEEDLE not in row["result_text"] and NEEDLE not in row["metadata_text"]


def test_a_run_that_failed_before_any_file_ended_says_nothing_of_a_result(tmp_path, monkeypatch) -> None:
    row, _sent = _run(tmp_path, monkeypatch, answers=[RuntimeError("boom")], max_bytes=100_000)

    assert row["result"] == {} and "result" not in row["metadata"] and row["metadata"]["file_results"] == []


@pytest.mark.parametrize("asked_in", ["", "chat-9"], ids=["the run log", "the chat that asked"])
def test_the_chat_is_shown_the_rows_the_store_did_not_keep(tmp_path, monkeypatch, asked_in) -> None:
    """The store's budget is not the reader's. The message was built from what the row kept, so a result too large for
    the store would have answered whoever ran the task with a table of nothing."""
    row, sent = _run(tmp_path, monkeypatch, answers=[[_set([[NEEDLE, 5]])]], max_bytes=0, output_format="plain",
                     output_chat_id=asked_in)

    assert "left_out" in row["result"]
    (table,) = [item for item in sent if NEEDLE in item["text"]]
    assert table["chat_id"] == (asked_in or "chat-1")


# --------------------------------------------------------------------------- #
# The number is the node's
# --------------------------------------------------------------------------- #
def _node(tmp_path, stated) -> Path:
    data_dir = tmp_path / "data"
    (data_dir / "sql").mkdir(parents=True)
    (data_dir / "sql" / "001.sql").write_text("SELECT 1;", encoding="utf-8")
    command = whole("sql_command", {"sql_id": 9, "sql_code": "SQLSERVER-009", "db_type": "sqlserver",
                                    "script_type": "single", "script_path": "sql/001.sql", "active": True})
    silent = {"enabled": False, "telegram_chat": "logging"}
    target = {"sql_id": 9, "target_no": 1, "server_id": "ACME-192-0-2-10", "db_type": "sqlserver", "service_name": "svc",
              "instance_name": "inst", "credential_name": "cred", "active": True, "output": {"format": "none"},
              "notify": {"logging_on_run": silent, "alert_on_warning": silent, "alert_on_error": silent},
              "time_window": {"repeat_interval": 60}}
    (data_dir / "sql_commands.json").write_text(json.dumps({"sql_commands": [command]}), encoding="utf-8")
    (data_dir / "sql_targets.json").write_text(json.dumps({**stated, "sql_targets": [target]}), encoding="utf-8")
    return data_dir


def _start(how, *, data_dir, store, dry_run=False):
    common = {"store": store, "data_dir": data_dir, "dry_run": dry_run, "telegram_groups": {}, "logger": None}
    if how == "scan":
        return runner.run_scheduler_scan(**common)
    return runner.run_sql_id_tasks(sql_id=9, force=True, **common)


@pytest.mark.parametrize("dry_run", [False, True], ids=["run", "rehearsal"])
@pytest.mark.parametrize("stated", [{}, {"stored_result": {}}], ids=["no block", "a block without the number"])
@pytest.mark.parametrize("how", ["scan", "forced"])
def test_a_node_that_states_no_number_runs_nothing_and_is_told_the_field(tmp_path, monkeypatch, how, stated, dry_run) -> None:
    """No number stands in for it. A rehearsal says the same, or it would pass a run that is then refused."""
    ran = []
    patch_sql_runner(monkeypatch, "run_one_sql_task", lambda **kwargs: ran.append(kwargs) or True)
    store = DbaBrainStore(tmp_path / "store.sqlite")

    with pytest.raises(errors.InvalidConfig, match=r"sql_targets\.json states no stored_result\.max_bytes.*stored-result"):
        _start(how, data_dir=_node(tmp_path, stated), store=store, dry_run=dry_run)

    assert ran == []


@pytest.mark.parametrize("how", ["scan", "forced"])
def test_the_number_the_node_states_is_the_one_the_run_is_given(tmp_path, monkeypatch, how) -> None:
    given = []
    patch_sql_runner(monkeypatch, "run_one_sql_task",
                     lambda **kwargs: given.append(kwargs["stored_result_max_bytes"]) or True)
    for reader in ("load_secret_text", "load_inventory", "load_all_credentials"):
        monkeypatch.setattr(runner.data_sources, reader, lambda _dir: {})

    _start(how, data_dir=_node(tmp_path, {"stored_result": {"max_bytes": 0}}), store=DbaBrainStore(tmp_path / "s.sqlite"))

    assert given == [0], "0 is a number: it keeps no result, and is not read as none stated"


@pytest.mark.parametrize("value", [-1, "64k", None, 1.5, True])
def test_a_number_that_is_none_is_refused_by_the_field(tmp_path, value) -> None:
    data_dir = _node(tmp_path, {"stored_result": {"max_bytes": value}})
    with pytest.raises(errors.InvalidConfig, match="stored_result.*max_bytes"):
        runner.load_stored_result_max_bytes(data_dir / "sql_targets.json")


def test_whoever_only_reads_the_targets_needs_no_number(tmp_path) -> None:
    """The bot's list, the SLA's units and `list-tasks` read this file, and so does a deploy's check of it. A field all
    of them required would stop them on a node whose code came before its configuration."""
    data_dir = _node(tmp_path, {})
    assert [target.sql_id for target in sql_task_catalog.load_sql_targets(data_dir / "sql_targets.json")] == [9]
    assert sql_task_catalog.collect_sql_tasks(data_dir)["target_count"] == 1
