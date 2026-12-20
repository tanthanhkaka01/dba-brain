"""A metric graded against what this node measured around it says so in the catalog: its ``grader`` (2.1.0).

The clocks could not be graded where they are read: the window ``metric-batch`` measures around the statement
or the script, and this node's offset from the reference, exist only once the item has answered. Until 2.1.0
the engine therefore graded them itself (``_clock_rows``, ``lib/clock_check.py``) and read an Oracle 8i host's
zone from the store by the code OS_CLOCK - logic a reader of the metric's files could not see (rules R58,
plan 20261211 section 6a row 3). Now the metric names a file that grades on this node and what it is handed
(``node_reads``), every key stated; the engine runs it as a follow-up item and grades nothing.

These hold the declaration (refused when incomplete or unknown), the follow-up run (one more process for a
batch, handed no connection and no secret; a follow-up that cannot be built is its metric's failure, never the
batch's) and the inputs the declaration opens to a SQL metric (``collector_env``, ``store_reads``).
"""

from __future__ import annotations

import json
import warnings

import pytest

from dbabrain.metrics import batch
from dbabrain.metrics.batch import Prepared
from dbabrain.metrics.definitions import (
    DEFAULT_SQL_DIR,
    _parse_collector_env,
    _parse_grader,
    load_metric_definitions,
)
from conftest import shipped_config

GOOD = {"file": "graders/clock.py", "node_reads": ["window", "reference", "display_zone"],
        "reference_timeout_seconds": 2}


def _parsed(raw, collector_type="sql"):
    errors: list[str] = []
    grader = _parse_grader(raw, "M", collector_type, DEFAULT_SQL_DIR, errors)
    return grader, errors


# --------------------------------------------------------------------------- the declaration
def test_a_complete_grader_is_read_with_its_file_resolved():
    grader, errors = _parsed(GOOD)
    assert errors == [] and grader.path.name == "clock.py" and grader.path.is_file()
    assert grader.node_reads == ("window", "reference", "display_zone") and grader.reference_timeout_seconds == 2.0


@pytest.mark.parametrize("change, words", [
    ({"reference_timeout_seconds": None}, "how long a reference server is given"),
    ({"node_reads": ["reference"]}, "reference needs window"),
    ({"node_reads": ["window", "the_moon"]}, "node_reads lists window, reference, display_zone"),
    ({"node_reads": ["window"], "reference_timeout_seconds": 2}, "null when node_reads names no reference"),
    ({"file": "graders/clock.sh"}, "must name a .py file"),
    ({"file": "graders/no_such_grader.py"}, "not found under"),
    ({"surprise": 1}, "unknown key(s) surprise"),
])
def test_an_incomplete_or_unknown_grader_is_refused(change, words):
    _grader, errors = _parsed({**GOOD, **change})
    assert errors and words in errors[0]


def test_every_key_is_stated_none_is_defaulted():
    _grader, errors = _parsed({"file": "graders/clock.py", "node_reads": ["window"]})
    assert errors and "missing reference_timeout_seconds" in errors[0]


def test_a_grader_follows_a_sql_statement_or_a_script_only():
    _grader, errors = _parsed(GOOD, collector_type="store")
    assert errors and "follows a sql, cmd or docker collector" in errors[0]


def test_a_sql_metric_takes_collector_env_and_store_reads_only_for_its_grader():
    errors: list[str] = []
    assert _parse_collector_env({"CLOCK_WARNING_SECONDS": 5}, "M", "sql", errors, graded=True) == {
        "CLOCK_WARNING_SECONDS": "5"}
    assert errors == []
    _parse_collector_env({"CLOCK_WARNING_SECONDS": 5}, "M", "sql", errors)
    assert errors and "or one with a grader" in errors[0]


# --------------------------------------------------------------------------- the shipped catalog
def test_the_clocks_name_their_grader_and_state_its_numbers():
    by_code = {m.metric_code: m for m in load_metric_definitions(shipped_config("metric_definitions.json"))}
    for code in ("INSTANCE_CLOCK", "OS_CLOCK"):
        metric = by_code[code]
        assert metric.grader is not None and metric.grader.file == "graders/clock.py", code
        assert metric.collector_env == {"CLOCK_WARNING_SECONDS": "5", "CLOCK_CRITICAL_SECONDS": "60"}, code
        assert "clock" not in metric.report_policy, f"{code}: report_policy.clock is read by nothing since 2.1.0"


def test_no_metric_states_a_clock_policy_any_more_and_one_left_on_a_node_is_told_to_upgrade(tmp_path):
    document = json.loads(shipped_config("metric_definitions.json").read_text(encoding="utf-8"))
    assert not [m["metric_code"] for m in document["metrics"] if "clock" in (m.get("report_policy") or {})]
    for item in document["metrics"]:
        if item["metric_code"] == "OS_CLOCK":
            item["report_policy"]["clock"] = {"warning_seconds": 5, "critical_seconds": 60,
                                              "reference_timeout_seconds": 2}
    path = tmp_path / "metric_definitions.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        load_metric_definitions(path)
    assert any("OS_CLOCK.report_policy.clock" in str(w.message) and "upgrade-config" in str(w.message)
               for w in caught)


# --------------------------------------------------------------------------- the follow-up run
def test_follow_ups_run_after_the_batch_in_one_more_process_with_no_connection_and_no_secret(monkeypatch):
    calls = []

    def run(target, secrets, items):
        calls.append((target, dict(secrets), [item["id"] for item in items]))
        return [{"id": item["id"], "rows": [{"n": index}]} for index, item in enumerate(items)]

    monkeypatch.setattr(batch, "run", run)
    graded = Prepared(item={"id": "A"}, interpret=lambda a: a, then=lambda answer: {"id": "A:grader", "kind": "local"})
    plain = Prepared(item={"id": "B"}, interpret=lambda a: a)
    answers = batch.run_prepared("TARGET", {"ref": "s3cret"}, [graded, plain])
    assert calls == [("TARGET", {"ref": "s3cret"}, ["A", "B"]), (None, {}, ["A:grader"])]
    assert answers[0][batch.THEN_KEY]["id"] == "A:grader" and batch.THEN_KEY not in answers[1]


def test_a_follow_up_that_cannot_be_built_is_its_metrics_failure_not_the_batchs(monkeypatch):
    monkeypatch.setattr(batch, "run", lambda target, secrets, items: [{"id": item["id"]} for item in items])

    def broken(_answer):
        raise ValueError("no reading")

    answers = batch.run_prepared(None, {}, [Prepared(item={"id": "A"}, interpret=lambda a: a, then=broken),
                                            Prepared(item={"id": "B"}, interpret=lambda a: a)])
    assert "no reading" in answers[0][batch.THEN_KEY]["error"]["message"]
    assert answers[1] == {"id": "B"}


def test_no_follow_up_runs_no_second_process(monkeypatch):
    calls = []
    monkeypatch.setattr(batch, "run", lambda target, secrets, items: calls.append(items) or [{} for _ in items])
    batch.run_prepared(None, {}, [Prepared(item={"id": "A"}, interpret=lambda a: a, then=lambda _a: None)])
    assert len(calls) == 1
