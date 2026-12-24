"""A collect pass keeps a few `metric-batch` processes for its batches - as many as its node states, and no other way.

Until 2.7.0.34 every batch of a pass was a process of its own: an interpreter, the tool and a driver
started about two hundred thousand times a day on the worker, most of them for one statement. A pass
now opens a few processes, hands them its batches one after another and closes them before it writes
its run row. What the pass itself owes for that is held here:

* how many it keeps, how many batches one serves before it is ended, and how many seconds one is
  waited for when it is asked to leave, are the node's numbers (`collection.batch_workers`,
  `collection.batch_worker_max_batches`, `collection.batch_worker_leave_seconds`), and so is how long the
  process they are kept in goes on from pass to pass (`collection.collect_process_seconds`). **There is no
  default.** A pass with a batch to run and a number missing fails by the field's name before it
  writes anything - it is not run on somebody else's number, and it does not go back to a process a
  batch;
* a pass never runs more batches at once than it keeps processes, so a batch that holds its claim
  always has a process to go to;
* the processes are closed whichever way the pass ends, and before its run row is written;
* a batch that got no answer is said in the words it always was, and only that batch;
* the run message says how many processes the pass started for how many batches - on a node, that
  line is how anyone reads whether keeping them pays.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time

import pytest

from dbabrain.common import scaffold
from dbabrain.lib import errors
from dbabrain.lib.config import DbaBrainConfig
from dbabrain.metrics import batch, collector, definitions
from dbabrain.metrics.collector import collect_metrics
from dbabrain.metrics.definitions import BatchWorkers, load_batch_workers
from dbabrain.metrics.models import MetricDefinition, MetricTarget
from dbabrain.transport import common_cli, standing


def _target(server_id):
    return MetricTarget(target_id=f"{server_id}/sqlserver/db", server_id=server_id, ip="127.0.0.1",
                        db_type="sqlserver", db_name="db", credential_name="test", platform="windows")


def _definition(metric_code="INSTANCE_STATUS"):
    return MetricDefinition(metric_code=metric_code, db_type="sqlserver", category="availability",
                            default_importance=5, active=True, collector_type="sql", default_timeout=5)


def _config(tmp_path):
    return DbaBrainConfig(log_dir=tmp_path / "logs", runtime_dir=tmp_path / "runtime",
                          sqlite_path=tmp_path / "runtime.sqlite")


class _Kept:
    """Stands in for the processes a pass keeps: what it was opened with, and when it was closed."""

    def __init__(self, events: list, report: dict | None = None) -> None:
        self.events = events
        self._report = report or {"command": "metric-batch", "started": 0, "served": 0, "ended": {}, "detail": {}}

    def close(self) -> None:
        self.events.append("closed")

    def report(self) -> dict:
        return self._report


def _wire(monkeypatch, *, servers, collect_one=lambda **_kw: [], max_parallel=16, workers=BatchWorkers(4, 200, 5, 60),
          report=None):
    """A pass over ``servers``, one availability batch each. Returns what happened to its kept processes."""
    events: list = []
    monkeypatch.setattr(collector, "load_metric_definitions", lambda *_, **__: [_definition()])
    monkeypatch.setattr(collector, "load_metric_importance_overrides", lambda *_, **__: [])
    monkeypatch.setattr(collector, "load_metric_targets", lambda **_: [_target(name) for name in servers])
    monkeypatch.setattr(collector.data_sources, "load_secret_text", lambda *_, **__: {})
    monkeypatch.setattr(collector, "load_max_parallel_servers", lambda *_, **__: max_parallel)
    if workers is not None:
        monkeypatch.setattr(collector, "load_batch_workers", lambda: workers)
    monkeypatch.setattr(collector, "_collect_metric_batch",
                        lambda *, target, planned, secrets: [collect_one(target=target, metric=metric)
                                                             for metric, _importance in planned])

    def keep(stated):
        events.append(("kept", stated))
        return _Kept(events, report)

    monkeypatch.setattr(collector.batch, "keep", keep)
    return events


def _catalog(tmp_path, collection):
    path = tmp_path / "metric_definitions.json"
    path.write_text(json.dumps({"collection": collection, "metrics": []}), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- the node's numbers
STATED = {"batch_workers": 4, "batch_worker_max_batches": 150, "batch_worker_leave_seconds": 7,
          "collect_process_seconds": 45}


def _without(*fields):
    return {name: value for name, value in STATED.items() if name not in fields}


def test_the_numbers_are_read_from_the_nodes_catalog(tmp_path):
    path = _catalog(tmp_path, {"max_parallel_servers": 16, **STATED})

    assert load_batch_workers(path) == BatchWorkers(processes=4, max_batches=150, leave_seconds=7, process_seconds=45)


@pytest.mark.parametrize(("collection", "named"), [
    ({"max_parallel_servers": 16},
     "collection.batch_workers or collection.batch_worker_max_batches or collection.batch_worker_leave_seconds "
     "or collection.collect_process_seconds"),
    (_without("batch_workers"), "collection.batch_workers"),
    (_without("batch_worker_max_batches"), "collection.batch_worker_max_batches"),
    (_without("batch_worker_leave_seconds"), "collection.batch_worker_leave_seconds"),
    (_without("collect_process_seconds"), "collection.collect_process_seconds"),
])
def test_a_number_that_is_not_stated_is_named_with_the_step_that_writes_it(tmp_path, collection, named):
    path = _catalog(tmp_path, collection)

    with pytest.raises(errors.NotConfigured) as refused:
        load_batch_workers(path)

    message = str(refused.value)
    assert f"does not state {named}:" in message
    assert "There is no default" in message and '"steps": ["batch-workers"]' in message


def test_a_catalog_with_no_collection_block_states_none_of_them(tmp_path):
    path = tmp_path / "metric_definitions.json"
    path.write_text(json.dumps({"metrics": []}), encoding="utf-8")

    with pytest.raises(errors.NotConfigured, match="batch_workers or collection.batch_worker_max_batches or "
                                                   "collection.batch_worker_leave_seconds"):
        load_batch_workers(path)


@pytest.mark.parametrize("field", definitions.BATCH_WORKER_FIELDS)
@pytest.mark.parametrize("value", [0, -3, True, "4", 2.5])
def test_a_number_that_is_no_count_is_refused_by_its_name(tmp_path, field, value):
    path = _catalog(tmp_path, {**STATED, field: value})

    with pytest.raises(errors.InvalidConfig, match=field):
        load_batch_workers(path)


def test_what_is_shipped_states_every_number(tmp_path):
    """The catalog a new node starts from, the example beside the node's own, and the starter file
    `init` writes: a new install must not meet the refusal on its first pass - and the shipped catalog
    is where `upgrade-config` takes the numbers no node ran on."""
    root = collector.DEFAULT_DEFINITIONS_PATH.parents[1]
    for path in (root / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json",
                 root / "data" / "metric_definitions.example.json"):
        if path.exists():  # the example stays behind in an exported tree's packaging
            assert all(number >= 1 for number in load_batch_workers(path)), path
    starter = _catalog(tmp_path, scaffold.STARTER_METRICS["collection"])
    assert all(number >= 1 for number in load_batch_workers(starter))


def test_no_number_of_the_kept_processes_is_written_into_the_pass(monkeypatch):
    """The reader has no fallback to fall to: a count or a number of seconds beside it in the module
    would be a setting nobody can read in the node's files."""
    for module in (definitions, batch):
        named = [name for name, value in vars(module).items()
                 if "WORKER" in name.upper() and isinstance(value, (int, float)) and not isinstance(value, bool)]
        assert named == [], (module.__name__, named)
    assert set(BatchWorkers._fields) == {"processes", "max_batches", "leave_seconds", "process_seconds"}
    assert not BatchWorkers._field_defaults


# --------------------------------------------------------------------------- the pass and its numbers
def test_a_pass_with_a_batch_to_run_and_no_number_fails_by_the_fields_name_and_writes_nothing(tmp_path, monkeypatch):
    ran: list = []
    touched: list = []
    events = _wire(monkeypatch, servers=["server-a"], collect_one=lambda **kw: ran.append(kw) or [], workers=None)
    path = _catalog(tmp_path, {"max_parallel_servers": 16})
    monkeypatch.setattr(collector, "load_batch_workers", lambda: load_batch_workers(path))
    for write in ("archive_old_results", "start_run", "finish_run", "rebuild_target_health"):
        monkeypatch.setattr(collector.MetricStore, write,
                            lambda self, _write=write, **_kw: touched.append(_write) or 0)

    with pytest.raises(errors.NotConfigured, match="does not state collection.batch_workers"):
        collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    assert touched == [], "no rows moved, no run row: the pass stopped before it wrote anything"
    assert ran == [] and events == [], "and no batch was run any other way"


def test_a_pass_with_nothing_to_run_asks_for_no_number(tmp_path, monkeypatch):
    """Most passes find nothing due. They start no process, so they need no number - a node that has
    not run the upgrade step yet is told at its first batch, not once a second."""
    events = _wire(monkeypatch, servers=[], workers=None)
    monkeypatch.setattr(collector, "load_batch_workers",
                        lambda: pytest.fail("a pass with no batch read the batch workers"))

    summary = collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    assert summary.run_id is None and events == []


def test_a_dry_run_asks_for_no_number_and_keeps_no_process(tmp_path, monkeypatch):
    events = _wire(monkeypatch, servers=["server-a", "server-b"], workers=None)
    monkeypatch.setattr(collector, "load_batch_workers",
                        lambda: pytest.fail("a dry run read the batch workers"))

    collect_metrics(config=_config(tmp_path), dry_run=True, force=True)

    assert events == []


def test_the_pass_opens_its_processes_with_the_nodes_numbers_and_closes_them_before_its_run_row(tmp_path, monkeypatch):
    events = _wire(monkeypatch, servers=["server-a", "server-b"], workers=BatchWorkers(3, 50, 9, 60))
    finish = collector.MetricStore.finish_run

    def finish_run(self, **kwargs):
        events.append("run row")
        return finish(self, **kwargs)

    monkeypatch.setattr(collector.MetricStore, "finish_run", finish_run)

    collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    assert events == [("kept", BatchWorkers(processes=3, max_batches=50, leave_seconds=9, process_seconds=60)), "closed", "run row"]


def test_the_processes_are_closed_when_the_pass_fails(tmp_path, monkeypatch):
    events = _wire(monkeypatch, servers=["server-a"])
    monkeypatch.setattr(collector, "_run_batch_items",
                        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("the store is gone")))

    with pytest.raises(RuntimeError, match="the store is gone"):
        collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    assert events[-1] == "closed"


def test_a_pass_refused_its_processes_ends_its_run_row_as_failed_and_runs_no_batch(tmp_path, monkeypatch):
    """Its run row is open by then. Refused - another owner already keeps this command's processes in
    this process - the pass fails in those words, and the row says ERROR: it is never left running."""
    _wire(monkeypatch, servers=["server-a"])
    asked: list = []
    monkeypatch.setattr(collector, "_run_batch_items", lambda *_a, **_kw: asked.append("a batch"))
    monkeypatch.setattr(collector.batch, "keep",
                        lambda stated: (_ for _ in ()).throw(errors.Refused("metric-batch is already kept")))
    config = _config(tmp_path)

    with pytest.raises(errors.Refused, match="already kept"):
        collect_metrics(config=config, dry_run=False, force=True)

    assert asked == []
    with sqlite3.connect(config.sqlite_path) as store:
        runs = store.execute("SELECT status, message FROM metric_runs").fetchall()
    assert runs == [("ERROR", "Metric collect failed.")]


def test_a_pass_runs_no_more_batches_at_once_than_it_keeps_processes(tmp_path, monkeypatch):
    lock = threading.Lock()
    running = {"now": 0, "most": 0}

    def collect_one(**_kwargs):
        with lock:
            running["now"] += 1
            running["most"] = max(running["most"], running["now"])
        time.sleep(0.05)
        with lock:
            running["now"] -= 1
        return []

    _wire(monkeypatch, servers=[f"server-{n}" for n in range(8)], collect_one=collect_one, max_parallel=16,
          workers=BatchWorkers(2, 200, 5, 60))

    collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    assert running["most"] == 2


def test_fewer_batches_at_once_than_processes_is_the_nodes_other_number(tmp_path, monkeypatch):
    lock = threading.Lock()
    running = {"now": 0, "most": 0}

    def collect_one(**_kwargs):
        with lock:
            running["now"] += 1
            running["most"] = max(running["most"], running["now"])
        time.sleep(0.05)
        with lock:
            running["now"] -= 1
        return []

    _wire(monkeypatch, servers=[f"server-{n}" for n in range(8)], collect_one=collect_one, max_parallel=3,
          workers=BatchWorkers(16, 200, 5, 60))

    collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    assert running["most"] == 3


# --------------------------------------------------------------------------- what the pass says
def test_the_run_message_says_how_many_processes_the_pass_started(tmp_path, monkeypatch):
    _wire(monkeypatch, servers=["server-a"],
          report={"command": "metric-batch", "started": 3, "served": 17, "ended": {}, "detail": {}})

    summary = collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    assert summary.message.splitlines()[-1] == "metric-batch processes: 3 started for 17 batch(es) answered"


def test_a_pass_that_started_no_process_says_nothing_about_them(tmp_path, monkeypatch):
    _wire(monkeypatch, servers=["server-a"])

    summary = collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    assert "metric-batch processes" not in summary.message


def test_a_process_ended_before_the_pass_closed_is_said_with_its_reason():
    """Each is a start the next batch paid again - and the reason is what to act on."""
    line = batch.said({"command": "metric-batch", "started": 5, "served": 40,
                       "ended": {standing.ENDED_DEADLINE: 1, "a thread a request started is still running": 2},
                       "detail": {"a thread a request started is still running": "winrm-192.0.2.7"}})

    assert line == ("metric-batch processes: 5 started for 40 batch(es) answered; ended before the pass closed: "
                    "1 - a request ran past its deadline; "
                    "2 - a thread a request started is still running (winrm-192.0.2.7)")
    assert batch.said({"command": "metric-batch", "started": 0, "served": 0, "ended": {}, "detail": {}}) == ""


# --------------------------------------------------------------------------- one batch
ITEMS = [{"id": "STATUS", "kind": "sql", "sql": "select 1", "timeout_seconds": 5},
         {"id": "SESSIONS", "kind": "sql", "sql": "select 2", "timeout_seconds": 7}]


def test_a_batch_goes_to_a_kept_process_with_the_deadline_it_always_had(monkeypatch):
    seen: dict = {}

    def run(command, request, **kwargs):
        seen.update(command=command, request=request, **kwargs)
        return {"target_id": "", "items": [{"id": item["id"], "kind": "sql", "rows": []} for item in request["items"]]}

    monkeypatch.setattr(batch.standing, "run", run)
    monkeypatch.setattr(batch.common_cli, "run", lambda *_a, **_kw: pytest.fail("a batch started a process of its own"))

    answers = batch.run(None, {}, ITEMS)

    assert [answer["id"] for answer in answers] == ["STATUS", "SESSIONS"]
    assert seen["command"] == "metric-batch" == batch.COMMAND
    assert seen["timeout_seconds"] == batch._batch_timeout(seen["request"]["items"])
    assert seen["timeout_seconds"] > 5 + 7 + batch._BATCH_HEADROOM_SECONDS - 1, (
        "its metrics' own timeouts and the headroom a started process needed: a kept one gets no less")


@pytest.mark.parametrize("failure", [
    "metric-batch ran past its deadline of 132s and was stopped",
    "metric-batch exited 1 without a JSON response: MemoryError",
    "metric-batch could not run: [Errno 12] Cannot allocate memory",
])
def test_a_batch_that_got_no_answer_fails_each_of_its_metrics_in_the_words_it_always_did(monkeypatch, failure):
    def run(command, request, **kwargs):
        raise common_cli.CommonCliError(failure)

    monkeypatch.setattr(batch.standing, "run", run)

    answers = batch.run(None, {}, ITEMS)

    assert [answer["id"] for answer in answers] == ["STATUS", "SESSIONS"]
    assert {answer["error"]["message"] for answer in answers} == {f"metric-batch did not answer: {failure}"}


def test_a_batch_sent_where_no_process_is_kept_is_a_defect_and_not_a_result(monkeypatch):
    """`NothingKept` is not a command's failure: recorded as one, a pass that forgot to open its
    processes would write "did not answer" for every metric of the estate and look like an outage."""
    def run(command, request, **kwargs):
        raise standing.NothingKept("no standing process of metric-batch is kept")

    monkeypatch.setattr(batch.standing, "run", run)

    with pytest.raises(standing.NothingKept):
        batch.run(None, {}, ITEMS)


def test_keeping_states_the_nodes_numbers_and_starts_nothing(monkeypatch):
    stated: dict = {}
    monkeypatch.setattr(batch.standing, "keep",
                        lambda command, **kwargs: stated.update(command=command, **kwargs) or "kept")

    assert batch.keep(BatchWorkers(processes=4, max_batches=150, leave_seconds=7, process_seconds=45)) == "kept"
    assert stated == {"command": "metric-batch", "processes": 4, "max_requests": 150, "leave_seconds": 7}
