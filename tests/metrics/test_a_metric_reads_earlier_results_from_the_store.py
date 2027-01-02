"""A metric that needs an earlier result reads it from dbabrain's store - declared, handed over, cited (2.1.0).

Some questions are about two reads, not one: how busy a CPU was over the interval between two counter
reads, what changed in an inventory since the last read. Until 2.1.0 the engine answered each such question
in code of its own, metric by metric. Since then a metric declares what it reads (``store_reads``), the
engine fetches exactly that (``MetricStore.fetch_reads``) and hands it to the collector file in
``DBABRAIN_STORE_READS``, and the file compares and grades - and names the stored rows its row was made
from, which the engine checks against what it handed over (plan audits/20261211_plan_metrics_read_from_the_store.md).

These tests hold each part: a declaration that leaves anything unsaid is refused; the store gives the
newest good reads and never a failed one; only the declared fields travel, and a store that cannot answer
says so; a row citing an id it was not handed loses its citation; a store metric runs in the pass its
source ran and only where its source runs; ``gates_the_batch`` orders a batch; and the first store metric,
OS CPU busy over the interval, gives a row for every outcome of plan section 4.
"""
from __future__ import annotations

import copy
import dataclasses
import importlib.util
import json
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import metric_run

from dbabrain.metrics import collector
from dbabrain.metrics.definitions import load_metric_definitions
from dbabrain.metrics.models import MetricResult, MetricTarget
from dbabrain.metrics.storage import MetricStore

REPO = Path(__file__).resolve().parents[2]
SHIPPED = REPO / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
CPU_FILE = REPO / "dbabrain" / "metrics" / "collectors" / "store" / "os_cpu_busy_interval.py"
TARGET = MetricTarget(target_id="ACME-192-0-2-10/host", server_id="ACME-192-0-2-10", ip="192.0.2.10",
                      db_type="host", db_name="", credential_name="", platform="linux",
                      cmd_access={"enabled": True, "method": "ssh"})


def _load_file(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cpu = _load_file(CPU_FILE)


def cpu_fields(message):
    from dbabrain.lib.interval_rates import message_fields
    return message_fields(message)


def _shipped() -> dict:
    return json.loads(SHIPPED.read_text(encoding="utf-8"))


def _catalog(tmp_path, change=None) -> Path:
    """The shipped catalog cut to the CPU pair, changed by ``change(document, busy_entry)``."""
    document = _shipped()
    keep = {"OS_CPU_COUNTERS", "OS_CPU_BUSY_INTERVAL"}
    document["metrics"] = [item for item in document["metrics"] if item["metric_code"] in keep]
    if change:
        change(document, next(item for item in document["metrics"] if item["metric_code"] == "OS_CPU_BUSY_INTERVAL"))
    path = tmp_path / "metric_definitions.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _refused(tmp_path, change) -> str:
    with pytest.raises(Exception) as caught:
        load_metric_definitions(_catalog(tmp_path, change))
    return str(caught.value)


#: One "now" for the module: a test that stored a read at _now(10) and then asked for _now(10) failed when the
#: clock crossed a second between the two calls (the gate of 2026-12-11).
_BASE = datetime.now(timezone.utc).replace(microsecond=0)


def _now(minutes_ago: float = 0) -> str:
    return (_BASE - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(item, value, *, at, code="OS_CPU_COUNTERS", status="OK", unit="ms", message=None, target=TARGET):
    return MetricResult(target_id=target.target_id, server_id=target.server_id, ip=target.ip, db_type=target.db_type,
                        db_name="", metric_code=code, metric_item=item, metric_value=value, metric_unit=unit,
                        status=status, importance=1, message=message, collected_at=at)


def _counters(store, reads, *, since="2026-12-01T00:00:00Z", cpus=2):
    """``reads``: ``[(minutes_ago, busy_ms, idle_ms)]``, stored as OS_CPU_COUNTERS reads."""
    rows = []
    for minutes, busy, idle in reads:
        message = f"value=x, counters_since={since}, logical_cpus={cpus}, source=/proc/stat"
        rows += [_row("host_busy_ms", str(busy), at=_now(minutes), message=message),
                 _row("host_idle_ms", str(idle), at=_now(minutes), message=message)]
    store.insert_results(run_id=metric_run(store, 1), results=rows)


@pytest.fixture
def definitions():
    return {metric.metric_code: metric for metric in load_metric_definitions(SHIPPED)}


@pytest.fixture
def reader(tmp_path):
    store = MetricStore(tmp_path / "store.sqlite")
    collector._STORE_READER[0] = store
    yield store
    collector._STORE_READER[0] = None


# --------------------------------------------------------------------------- the declaration
def test_the_shipped_catalog_declares_its_store_reads_and_their_cap(definitions):
    busy = definitions["OS_CPU_BUSY_INTERVAL"]
    assert busy.collector_type == "store"
    assert next(item["metric_id"] for item in _shipped()["metrics"] if item["metric_code"] == "OS_CPU_BUSY_INTERVAL") == 330
    assert busy.store_reads == {"source": "metric_results", "metric_code": "OS_CPU_COUNTERS", "target": "same",
                                "items": ["host_busy_ms", "host_idle_ms"],
                                "fields": ["metric_value", "counters_since", "logical_cpus", "boot_id"], "reads": 3,
                                "max_age_seconds": 5400, "statuses": ["OK", "LOGGING"]}
    assert _shipped()["collection"]["store_reads_max_reads"] == 12


# Since P4 a declaration its model (metric_store_reads) refuses never reaches the loader's own checks: the metric
# that states it is left out of the catalog and said on stderr, in the model's words.
@pytest.mark.parametrize("change, said", [
    (lambda doc, busy: busy["store_reads"].pop("statuses"), "statuses: Field required"),
    (lambda doc, busy: busy["store_reads"].update(read=2), "read: Extra inputs are not permitted"),
    (lambda doc, busy: busy["store_reads"].update(target="elsewhere"),
     "target: Input should be 'same' or 'same_server'; got 'elsewhere'"),
    (lambda doc, busy: busy["store_reads"].update(reads=0), "reads: Input should be greater than or equal to 1; got 0"),
])
def test_a_declaration_its_model_refuses_leaves_the_metric_out(tmp_path, capsys, change, said):
    codes = [item.metric_code for item in load_metric_definitions(_catalog(tmp_path, change))]

    assert codes == ["OS_CPU_COUNTERS"]
    assert f"is left out - it breaks metric_store_reads: {said}" in capsys.readouterr().err


@pytest.mark.parametrize("change, said", [
    (lambda doc, busy: busy["store_reads"].update(fields=[]), "fields must not be empty"),
    (lambda doc, busy: busy["store_reads"].update(items=[]), "items must be null (every item) or a list"),
    (lambda doc, busy: busy["store_reads"].update(statuses=["FINE"]), "statuses must list stored statuses"),
    (lambda doc, busy: busy["store_reads"].update(reads=13), "is above collection.store_reads_max_reads (12)"),
    (lambda doc, busy: doc["collection"].pop("store_reads_max_reads"), "store_reads_max_reads is not stated"),
    (lambda doc, busy: busy["store_reads"].update(metric_code="NO_SUCH"), "'NO_SUCH' is not a metric of this catalog"),
    (lambda doc, busy: busy.pop("store_reads"), "store"),
    (lambda doc, busy: doc["metrics"].reverse(), "comes after its source OS_CPU_COUNTERS in the same category"),
])
def test_a_declaration_that_leaves_anything_unsaid_is_refused_at_load(tmp_path, change, said):
    assert said in _refused(tmp_path, change)


def test_a_sql_metric_cannot_declare_store_reads_because_a_statement_has_no_environment(tmp_path):
    def change(doc, busy):
        source = next(item for item in doc["metrics"] if item["metric_code"] == "OS_CPU_COUNTERS")
        sql = copy.deepcopy(source)
        sql.update(metric_code="SQL_READER", metric_id=349, collector_type="sql", file="sqlserver/x.sql",
                   store_reads=copy.deepcopy(busy["store_reads"]))
        doc["metrics"].append(sql)
    assert "SQL_READER" in _refused(tmp_path, change)


# --------------------------------------------------------------------------- the store's one read
def test_the_store_gives_the_newest_reads_newest_first_and_only_the_items_asked(tmp_path):
    store = MetricStore(tmp_path / "store.sqlite")
    _counters(store, [(40, 1, 1), (25, 2, 2), (10, 3, 3)])
    rows = store.fetch_reads(metric_code="OS_CPU_COUNTERS", target_id=TARGET.target_id, items=["host_busy_ms"],
                             statuses=["OK"], reads=2, newer_than=_now(60))
    assert [(row["metric_item"], row["metric_value"]) for row in rows] == [("host_busy_ms", "3"), ("host_busy_ms", "2")]
    assert store.fetch_reads(metric_code="OS_CPU_COUNTERS", server_id=TARGET.server_id, items=None, statuses=["OK"],
                             reads=1, newer_than=_now(60))[0]["collected_at"] == _now(10)


def test_a_failed_read_is_never_a_read_and_an_old_one_is_not_handed(tmp_path):
    store = MetricStore(tmp_path / "store.sqlite")
    _counters(store, [(90, 1, 1), (20, 2, 2)])
    store.insert_results(run_id=metric_run(store, 1), results=[
        _row(None, None, at=_now(5), status="WARNING", message="ssh: connect timed out")])
    rows = store.fetch_reads(metric_code="OS_CPU_COUNTERS", target_id=TARGET.target_id, items=None,
                             statuses=["OK", "WARNING"], reads=3, newer_than=_now(60))
    assert {row["collected_at"] for row in rows} == {_now(20)}


def test_a_failed_read_graded_logging_is_no_read_and_an_empty_good_one_is(tmp_path):
    """A failure was told by its grade: 21 metrics grade theirs LOGGING, and one refused connect was handed on as a read of nothing."""
    store = MetricStore(tmp_path / "store.sqlite")
    _counters(store, [(50, 1, 1)])
    failed = collector._metric_result(types.SimpleNamespace(metric_code="OS_CPU_COUNTERS", collector_type="cmd", category="os"), TARGET, 1,
                                      _now(30), status="LOGGING", message="ssh: connect timed out", collector_failed=True)
    assert (failed.status, failed.error_type) == ("LOGGING", "CONNECT_FAILED"), "the grade is the metric's, the kind is the failure's"
    store.insert_results(run_id=metric_run(store, 1), results=[
        failed,
        _row(None, None, at=_now(20), status="LOGGING", message="stored before 2.11: a failure that names no kind"),
        _row(None, None, at=_now(10), status="OK", message="SQL returned no rows.")])
    rows = store.fetch_reads(metric_code="OS_CPU_COUNTERS", target_id=TARGET.target_id, items=None,
                             statuses=["OK", "LOGGING"], reads=5, newer_than=_now(60))
    assert sorted({row["collected_at"] for row in rows}) == [_now(50), _now(10)]


def test_one_of_target_or_server_is_named_never_both(tmp_path):
    store = MetricStore(tmp_path / "store.sqlite")
    with pytest.raises(ValueError):
        store.fetch_reads(metric_code="X", target_id="a", server_id="b", items=None, statuses=["OK"], reads=1,
                          newer_than=_now(1))


# --------------------------------------------------------------------------- the hand-over
def test_only_the_declared_fields_travel_each_with_its_result_id(reader, definitions):
    _counters(reader, [(20, 100, 900), (5, 200, 1800)])
    text, handed = collector._store_handover(definitions["OS_CPU_BUSY_INTERVAL"], TARGET)
    body = json.loads(text)
    assert body["state"] == "ok" and body["metric_code"] == "OS_CPU_COUNTERS" and len(body["reads"]) == 2
    busy = body["reads"][0]["items"]["host_busy_ms"]
    assert set(busy) == {"result_id", "metric_code", "metric_value", "counters_since", "logical_cpus", "boot_id"}
    assert busy["metric_value"] == "200" and busy["logical_cpus"] == "2"
    assert busy["counters_since"] == "2026-12-01T00:00:00Z"
    assert handed == {str(item["result_id"]) for read in body["reads"] for item in read["items"].values()}


def test_no_read_yet_and_a_store_that_cannot_answer_are_said_not_left_empty(reader, definitions, monkeypatch):
    metric = definitions["OS_CPU_BUSY_INTERVAL"]
    assert json.loads(collector._store_handover(metric, TARGET)[0])["state"] == "none"

    def broken(**_):
        raise OSError("store is down")
    monkeypatch.setattr(reader, "fetch_reads", broken)
    body = json.loads(collector._store_handover(metric, TARGET)[0])
    assert body["state"] == "store_error" and "store is down" in body["error"]
    collector._STORE_READER[0] = None
    assert json.loads(collector._store_handover(metric, TARGET)[0])["state"] == "store_error"


def test_a_row_citing_an_id_it_was_not_handed_loses_its_citation_and_the_run_says_so(definitions, capsys):
    rows = [{"metric_item": "host", "message": "busy 50%, source_metric=OS_CPU_COUNTERS, source_ids=1|99, source_at=a|b"},
            {"metric_item": "kept", "message": "busy 10%, source_metric=OS_CPU_COUNTERS, source_ids=1|2, source_at=a|b"}]
    checked = collector._checked_sources(rows, handed={"1", "2"}, metric=definitions["OS_CPU_BUSY_INTERVAL"],
                                         target=TARGET)
    assert checked[0]["message"] == "busy 50%"
    assert "source_ids=1|2" in checked[1]["message"]
    assert "named result id(s) 99" in capsys.readouterr().out


# --------------------------------------------------------------------------- when a store metric runs
def test_a_store_metric_runs_in_the_pass_its_source_ran_and_only_then(tmp_path, definitions):
    store = MetricStore(tmp_path / "store.sqlite")
    counters, busy = definitions["OS_CPU_COUNTERS"], definitions["OS_CPU_BUSY_INTERVAL"]
    items = [(TARGET, counters, 4), (TARGET, busy, 4)]
    tally = collector._Tally()
    assert [m.metric_code for _t, m, _i in collector._still_due(items, store=store, now=datetime.now(timezone.utc),
                                                                tally=tally, quiet=True)] == [
        "OS_CPU_COUNTERS", "OS_CPU_BUSY_INTERVAL"]
    _counters(store, [(1, 1, 1)])
    tally = collector._Tally()
    assert collector._still_due(items, store=store, now=datetime.now(timezone.utc), tally=tally, quiet=True) == []
    assert f"SKIP source OS_CPU_BUSY_INTERVAL target={TARGET.target_id}" in tally.messages


def test_a_store_metric_does_not_apply_where_its_source_does_not_run(definitions):
    busy = definitions["OS_CPU_BUSY_INTERVAL"]
    assert collector._source_reason(busy, TARGET, definitions) == ""
    switched_off = dataclasses.replace(TARGET, metrics_config={"metric_overrides": {
        "OS_CPU_COUNTERS": {"enabled": False}}})
    assert collector._source_reason(busy, switched_off, definitions) == (
        "its source OS_CPU_COUNTERS does not run on this target")
    assert collector._source_reason(busy, TARGET, {}) == "its source OS_CPU_COUNTERS is not an active metric"


def test_the_catalog_says_which_metric_gates_its_batch_not_the_engine(definitions):
    gates = sorted(code for code, metric in definitions.items() if metric.gates_the_batch)
    assert gates == ["INSTANCE_STATUS"]


# --------------------------------------------------------------------------- OS CPU busy over the interval
def _reads(*entries, since="2026-12-01T00:00:00Z", cpus="2"):
    """``entries``: ``(minutes_ago, busy_ms, idle_ms)``, newest first, as the hand-over carries them."""
    reads, ids = [], iter(range(1, 100))
    for minutes, busy, idle in entries:
        reads.append({"collected_at": _now(minutes), "items": {
            "host_busy_ms": {"result_id": next(ids), "metric_value": str(busy), "counters_since": since,
                             "logical_cpus": cpus},
            "host_idle_ms": {"result_id": next(ids), "metric_value": str(idle), "counters_since": since,
                             "logical_cpus": cpus}}})
    return {"state": "ok", "metric_code": "OS_CPU_COUNTERS", "as_of": _now(), "reads": reads}


ENV = {"CPU_BUSY_WARN_PCT": "85", "CPU_BUSY_CRIT_PCT": "95", "SUSTAIN_INTERVALS": "2", "MAX_PAIR_SECONDS": "2700"}
# Two logical CPUs over 900 s: 1 800 000 ms of CPU time between two reads.
SPAN = 1_800_000


def _one(rows):
    assert len(rows) == 1 and rows[0]["metric_item"] == "host"
    return rows[0]


def test_a_first_read_has_nothing_to_pair_and_says_so():
    row = _one(cpu.evaluate(_reads((1, 10, 90)), ENV))
    assert row["status"] == "OK" and row["metric_value"] is None and "first read" in row["message"]


def test_a_store_that_could_not_answer_is_unknown_not_ok():
    row = _one(cpu.evaluate({"state": "store_error", "error": "down", "reads": []}, ENV))
    assert row["status"] == "UNKNOWN" and "down" in row["message"]


def test_busy_sustained_over_two_intervals_is_graded_and_names_every_stored_row_it_used():
    handover = _reads((1, 2 * SPAN * 0.97 + 0, 2 * SPAN * 0.03 + 0), (16, SPAN * 0.97, SPAN * 0.03), (31, 0, 0))
    row = _one(cpu.evaluate(handover, ENV))
    assert row["status"] == "CRITICAL" and float(row["metric_value"]) == pytest.approx(97.0, abs=0.1)
    assert "sustained 2 of 2" in row["message"]
    cited = cpu_fields(row["message"])
    assert cited["source_metric"] == "OS_CPU_COUNTERS" and sorted(cited["source_ids"].split("|")) == sorted("123456")


def test_one_busy_interval_alone_is_not_sustained_and_stays_ok():
    handover = _reads((1, SPAN * 0.97 + SPAN * 0.10, SPAN * 0.03 + SPAN * 0.90), (16, SPAN * 0.10, SPAN * 0.90), (31, 0, 0))
    row = _one(cpu.evaluate(handover, ENV))
    assert row["status"] == "OK" and "sustained 1 of 2" in row["message"]
    assert float(row["metric_value"]) == pytest.approx(97.0, abs=0.1)


def test_counters_that_restarted_are_a_reset_not_a_figure():
    handover = _reads((1, 10, 90), since="2026-12-11T00:00:00Z")
    handover["reads"] += _reads((16, SPAN, SPAN))["reads"]
    row = _one(cpu.evaluate(handover, ENV))
    assert row["metric_value"] is None and "counters reset" in row["message"]


def test_a_previous_read_too_long_ago_is_not_graded():
    row = _one(cpu.evaluate(_reads((1, SPAN * 4, SPAN * 4), (61, 0, 0)), ENV))
    assert row["status"] == "OK" and "not graded" in row["message"]


def test_the_store_metric_runs_end_to_end_through_metric_batch(reader, definitions):
    _counters(reader, [(31, 1_000_000, 9_000_000), (16, 2_600_000, 9_200_000), (1, 4_300_000, 9_300_000)])
    rows = collector._collect_metric_batch(target=TARGET, planned=[(definitions["OS_CPU_BUSY_INTERVAL"], 4)],
                                           secrets={})[0]
    assert [(row.metric_item, row.status) for row in rows] == [("host", "WARNING")]
    assert "source_ids=" in rows[0].message and "source_metric=OS_CPU_COUNTERS" in rows[0].message


# --------------------------------------------------------------------------- what moved out of the engine
def test_a_memory_share_above_100_is_graded_invalid_by_the_sql_file_not_the_engine():
    # Plan 20261211 6a row 4: the engine re-graded SYSTEM_CPU_MEMORY's memory rows above 100 %; the files do now.
    for path in (REPO / "dbabrain" / "metrics" / "collectors" / "sqlserver" / "012_sqlserver_cpu_memory.sql",
                 REPO / "dbabrain" / "metrics" / "collectors" / "sqlserver" / "legacy_2008r2" / "012_sqlserver_cpu_memory.sql"):
        text = path.read_text(encoding="utf-8")
        assert "WHEN mem.sql_memory_pct > 100 THEN 'WARNING'" in text, path
        assert "WHEN mem.system_memory_used_pct > 100 THEN 'WARNING'" in text, path
        assert text.count("data_invalid=METRIC_DATA_INVALID") == 2, path
    assert not hasattr(collector, "_apply_data_validity_policy")


def test_the_gating_metric_runs_first_in_its_batch_because_the_catalog_says_so(definitions, monkeypatch):
    order = []
    monkeypatch.setattr(collector, "_flush", lambda pending, **_: order.extend(m.metric_code for m, _i in pending))
    late = definitions["DATABASE_STATUS"] if "DATABASE_STATUS" in definitions else definitions["OS_CPU_COUNTERS"]
    collector._run_target_items(target=TARGET, items=[(late, 3), (definitions["INSTANCE_STATUS"], 5)], secrets={},
                                store=None, run_id=None, tally=collector._Tally())
    assert order[0] == "INSTANCE_STATUS"
