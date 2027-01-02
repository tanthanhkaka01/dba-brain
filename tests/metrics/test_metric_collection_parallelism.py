"""How a collect pass is ordered: parallel across batches of one server and one category, serial inside one.

A pass used to walk every target in a single queue, so its cadence was the sum of all of them
and one unresponsive host set the pace for the estate. That is not a tidiness problem: a WinRM
call to an ERP application server was measured holding a pass for 490 of its 598 seconds, and
during that window the ERP *database* went unsampled — a lock chain grew from 21s to 570s and no
CRITICAL was ever raised, because the metric that would have raised it never got to run.

Grouping by server_id fixed that between servers and kept it inside one: on 2026-10-16 the nightly
index-fragmentation scan ran 1009 s on the largest instance, and the pass - and with it
INSTANCE_STATUS of every server - waited for it. Since 0.30.0 the unit is ``(server_id, category)``
(the operator's choice of the existing `category` field): a server's metrics of one category still
run one at a time, so one kind of work never stacks sessions on a machine, while different
categories and different servers run at once and never wait for each other.
"""

import threading
import time

import pytest

from dbabrain.lib.config import DbaBrainConfig
from dbabrain.metrics.collector import collect_metrics
from dbabrain.metrics.definitions import load_max_parallel_servers
from dbabrain.metrics.models import MetricDefinition, MetricTarget


def _target(server_id, suffix=""):
    return MetricTarget(
        target_id=f"{server_id}/sqlserver/db{suffix}",
        server_id=server_id,
        ip="127.0.0.1",
        db_type="sqlserver",
        db_name="db",
        credential_name="test",
        platform="windows",
    )


def _definition(metric_code="INSTANCE_STATUS"):
    return MetricDefinition(
        metric_code=metric_code,
        db_type="sqlserver",
        category="availability",
        default_importance=5,
        active=True,
        collector_type="sql",
        default_timeout=5,
    )


def _config(tmp_path):
    return DbaBrainConfig(
        log_dir=tmp_path / "logs",
        runtime_dir=tmp_path / "runtime",
        sqlite_path=tmp_path / "runtime.sqlite",
    )


def _wire(monkeypatch, *, targets, definitions, collect_one, max_parallel):
    monkeypatch.setattr("dbabrain.metrics.collector.load_metric_definitions", lambda *_, **__: definitions)
    monkeypatch.setattr("dbabrain.metrics.collector.load_metric_importance_overrides", lambda *_, **__: [])
    monkeypatch.setattr("dbabrain.metrics.collector.load_metric_targets", lambda **_: targets)
    monkeypatch.setattr("dbabrain.metrics.collector.data_sources.load_secret_text", lambda *_, **__: {})
    monkeypatch.setattr("dbabrain.metrics.collector.load_max_parallel_servers", lambda *_, **__: max_parallel)
    # Since 0.24.0 a target's due metrics run as one `metric-batch`; the fake still sees them one
    # metric at a time, in order, on the worker the target was handed to.
    monkeypatch.setattr(
        "dbabrain.metrics.collector._collect_metric_batch",
        lambda *, target, planned, secrets: [collect_one(target=target, metric=metric)
                                             for metric, _importance in planned])


def test_two_metrics_of_one_server_and_one_category_are_never_in_flight_at_the_same_time(tmp_path, monkeypatch):
    """The guarantee that makes the fan-out safe: one machine and category is touched one call at a time.

    Two targets here share a server_id and both definitions share the 'availability' category —
    the shape of a database instance plus the OS metrics read over the same host's cmd_access.
    """
    lock = threading.Lock()
    in_flight: dict[str, int] = {}
    overlaps: list[str] = []

    def collect_one(**kwargs):
        server_id = kwargs["target"].server_id
        with lock:
            if in_flight.get(server_id):
                overlaps.append(server_id)
            in_flight[server_id] = in_flight.get(server_id, 0) + 1
        time.sleep(0.05)
        with lock:
            in_flight[server_id] -= 1
        return []

    _wire(
        monkeypatch,
        targets=[_target("server-a", "-inst"), _target("server-a", "-os"), _target("server-b")],
        definitions=[_definition("INSTANCE_STATUS"), _definition("OS_CPU_USAGE")],
        collect_one=collect_one,
        max_parallel=16,
    )

    collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    assert overlaps == []


def test_two_categories_of_one_server_do_run_at_the_same_time(tmp_path, monkeypatch):
    """The reason for category batching: a slow category must not hold another category of the same server.

    A slow maintenance query on server-a must not prevent server-a's quick performance read from
    running concurrently. (Until 1.5.0 the quick one was INSTANCE_STATUS; since 1.457 the availability
    batch runs before the server's others - the gate test below - and the rest still run at once.)
    """
    slow_started = threading.Event()
    slow_finished = threading.Event()
    fast_done = threading.Event()
    ran_while_slow_hung = []

    def collect_one(**kwargs):
        metric = kwargs["metric"]
        if metric.category == "maintenance":
            slow_started.set()
            fast_done.wait(timeout=5)
            slow_finished.set()
        else:
            assert slow_started.wait(timeout=5), "the slow category should have started first"
            ran_while_slow_hung.append(not slow_finished.is_set())
            fast_done.set()
        return []

    _wire(
        monkeypatch,
        targets=[_target("server-a")],
        definitions=[
            MetricDefinition(
                metric_code="MAINTENANCE_INDEX_FRAGMENTATION",
                db_type="sqlserver",
                category="maintenance",
                default_importance=5,
                active=True,
                collector_type="sql",
                default_timeout=5,
            ),
            MetricDefinition(
                metric_code="PERFORMANCE_WAIT_STATS",
                db_type="sqlserver",
                category="performance",
                default_importance=5,
                active=True,
                collector_type="sql",
                default_timeout=5,
            ),
        ],
        collect_one=collect_one,
        max_parallel=16,
    )

    began = time.monotonic()
    collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    assert ran_while_slow_hung == [True], "the fast category waited for the slow one to finish"
    assert time.monotonic() - began < 5, "the pass took the slow category's full stall"


def test_a_slow_server_no_longer_holds_the_others_behind_it(tmp_path, monkeypatch):
    """The reason for the change: the fast server must get its turn *while* the slow one hangs.

    The slow worker only returns once the fast one has been served, so a serial pass cannot
    satisfy this — it would have to finish the slow server first, and the fast server would then
    find ``slow_finished`` already set.
    """
    slow_started = threading.Event()
    slow_finished = threading.Event()
    fast_done = threading.Event()
    ran_while_slow_hung = []

    def collect_one(**kwargs):
        if kwargs["target"].server_id == "server-slow":
            slow_started.set()
            fast_done.wait(timeout=5)
            slow_finished.set()
        else:
            assert slow_started.wait(timeout=5), "the slow server should have started first"
            ran_while_slow_hung.append(not slow_finished.is_set())
            fast_done.set()
        return []

    _wire(
        monkeypatch,
        targets=[_target("server-slow"), _target("server-fast")],
        definitions=[_definition()],
        collect_one=collect_one,
        max_parallel=16,
    )

    began = time.monotonic()
    collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    assert ran_while_slow_hung == [True], "the fast server waited for the slow one to finish"
    assert time.monotonic() - began < 5, "the pass took the slow server's full stall"


def test_the_counts_a_pass_reports_do_not_depend_on_the_fan_out(tmp_path, monkeypatch):
    """Every counter is filled per worker and merged, so a wider fan-out must not lose a count."""
    targets = [_target(f"server-{index}") for index in range(6)]
    definitions = [_definition("INSTANCE_STATUS"), _definition("OS_CPU_USAGE")]

    def summary_at(max_parallel, path):
        _wire(monkeypatch, targets=targets, definitions=definitions,
              collect_one=lambda **_: [], max_parallel=max_parallel)
        return collect_metrics(config=_config(path), dry_run=False, force=True)

    serial = summary_at(1, tmp_path / "serial")
    parallel = summary_at(16, tmp_path / "parallel")

    assert (serial.metric_count, serial.executed_count) == (12, 12)
    assert (parallel.metric_count, parallel.executed_count) == (serial.metric_count, serial.executed_count)
    assert parallel.target_count == serial.target_count
    assert sorted(parallel.message.split()) == sorted(serial.message.split())


def test_a_pass_names_the_metrics_that_gave_no_answer(tmp_path, monkeypatch, capsys):
    """A metric that fails is graded as its definition says, a WARNING as often as not: 950 collections run for proof had error_count 0, and in three
    of them the metric had failed."""
    from dbabrain.db.metric_results import MetricResult
    from dbabrain.metrics import cli

    def collect_one(*, target, metric, **_):
        failed = target.server_id == "S2"
        return [MetricResult(server_id=target.server_id, ip=target.ip, db_type=target.db_type, db_name=target.db_name, target_id=target.target_id,
                             metric_code=metric.metric_code, metric_item="x", metric_value="1", metric_unit="", status="WARNING", importance=5, message="said",
                             error_type="QUERY_FAILED" if failed else "CHECK_FAILED", collected_at="2026-12-30T09:48:00Z")]

    _wire(monkeypatch, targets=[_target("S1"), _target("S2")], definitions=[_definition()], collect_one=collect_one, max_parallel=2)
    summary = collect_metrics(config=_config(tmp_path), force=True)
    assert (summary.error_count, summary.not_collected) == (0, ("S2 INSTANCE_STATUS: QUERY_FAILED",)), "a finding about the server is an answer"
    cli._print_collect_summary(summary)
    said = capsys.readouterr().out
    assert "not_collected_count: 1" in said and "not collected: S2 INSTANCE_STATUS: QUERY_FAILED" in said


def test_the_run_message_reads_the_same_however_the_hosts_behaved(tmp_path, monkeypatch):
    """Workers are merged in submission order, not completion order.

    A pass is compared against yesterday's by eye, so the summary must not reshuffle itself
    because one host happened to answer first today.
    """
    targets = [_target("server-a"), _target("server-b"), _target("server-c")]

    def collect_one(**kwargs):
        # Reverse the natural order: the last server returns first.
        delay = {"server-a": 0.06, "server-b": 0.03, "server-c": 0.0}[kwargs["target"].server_id]
        time.sleep(delay)
        return []

    _wire(monkeypatch, targets=targets, definitions=[_definition()],
          collect_one=collect_one, max_parallel=16)
    summary = collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    positions = [summary.message.find(f"server-{letter}") for letter in "abc"]
    assert positions == sorted(positions), summary.message


@pytest.mark.parametrize(
    "payload",
    [
        {},                                                  # no collection block at all
        {"collection": {}},                                  # block present, setting absent
    ],
)
def test_an_unstated_collection_setting_falls_back_to_one_server_at_a_time(tmp_path, payload):
    """A catalog that states no setting runs the old serial pass, never a wider fan-out than asked."""
    import json

    path = tmp_path / "metric_definitions.json"
    path.write_text(json.dumps({**payload, "metrics": []}), encoding="utf-8")

    assert load_max_parallel_servers(path) == 1


@pytest.mark.parametrize(
    "payload, said",
    [
        ({"collection": {"max_parallel_servers": "many"}}, "max_parallel_servers: Input should be a valid integer"),
        ({"collection": {"max_parallel_servers": 0}}, "max_parallel_servers: Input should be greater than or equal to 1"),
        ({"collection": []}, "Input should be a valid dictionary"),
    ],
)
def test_a_malformed_collection_setting_is_refused_rather_than_read(tmp_path, payload, said):
    """Since P4 the block is read through its model (metric_collection), strict: a malformed edit no longer
    degrades to a serial pass - the catalog is refused and says which setting, so it is fixed, not guessed."""
    import json

    from dbabrain.lib.errors import InvalidConfig

    path = tmp_path / "metric_definitions.json"
    path.write_text(json.dumps({**payload, "metrics": []}), encoding="utf-8")

    with pytest.raises(InvalidConfig, match="metric_collection") as caught:
        load_max_parallel_servers(path)
    assert said in str(caught.value)


def test_the_configured_setting_is_what_the_catalog_says(tmp_path):
    import json

    path = tmp_path / "metric_definitions.json"
    path.write_text(json.dumps({"collection": {"max_parallel_servers": 16}, "metrics": []}), encoding="utf-8")

    assert load_max_parallel_servers(path) == 16


@pytest.mark.parametrize("max_parallel", [1, 16])
def test_one_targets_config_error_does_not_end_the_pass(tmp_path, monkeypatch, max_parallel):
    """A mistyped `disabled_collector_types` raises by design. It used to fail the whole pass: every
    other server's tally was lost and `target_health` was never rebuilt for anyone (review 0.25.0,
    F3.1). Now it is that target's error, named in the run message, and the pass is DONE."""
    import dbabrain.metrics.collector as collector

    collected: list[str] = []

    def collect_one(**kwargs):
        collected.append(kwargs["target"].server_id)
        return []

    real = collector._metric_disabled_by_collector_type

    def check(metric, target):
        if target.server_id == "server-bad":
            raise ValueError("disabled_collector_types names an unknown collector type: 'command'")
        return real(metric, target)

    _wire(monkeypatch, targets=[_target("server-bad"), _target("server-good")],
          definitions=[_definition()], collect_one=collect_one, max_parallel=max_parallel)
    monkeypatch.setattr(collector, "_metric_disabled_by_collector_type", check)
    rebuilt = []
    real_rebuild = collector.MetricStore.rebuild_target_health

    def rebuild(self, **kwargs):
        rebuilt.append(kwargs)
        return real_rebuild(self, **kwargs)

    monkeypatch.setattr(collector.MetricStore, "rebuild_target_health", rebuild)

    summary = collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    assert collected == ["server-good"]
    assert summary.error_count >= 1
    assert "server-bad: not collected - ValueError" in summary.message
    assert rebuilt, "the estate-wide health rebuild still runs"


# --------------------------------------------------------------------------- the availability gate (1.5.0, 1.457)
def _gate_definitions():
    return [
        MetricDefinition(metric_code="INSTANCE_STATUS", db_type="sqlserver", category="availability",
                         default_importance=5, active=True, collector_type="sql", default_timeout=5),
        MetricDefinition(metric_code="PERFORMANCE_WAIT_STATS", db_type="sqlserver", category="performance",
                         default_importance=4, active=True, collector_type="sql", default_timeout=5),
        MetricDefinition(metric_code="BACKUP_AGE", db_type="sqlserver", category="backup",
                         default_importance=5, active=True, collector_type="sql", default_timeout=5),
        MetricDefinition(metric_code="OS_INFO", db_type="sqlserver", category="os",
                         default_importance=3, active=True, collector_type="cmd", default_timeout=5),
    ]


def _gated_pass(tmp_path, monkeypatch, *, connects, max_parallel):
    from dbabrain.metrics import collector

    asked = []
    lock = threading.Lock()

    def collect_one(*, target, metric):
        with lock:
            asked.append(metric.metric_code)
        if metric.metric_code == "INSTANCE_STATUS" and not connects:
            return [collector._metric_result(
                metric, target, 5, "2026-11-30T07:35:51Z", status="CRITICAL",
                message="Connection failed: sqlserver connect to 192.0.2.9:1433 failed: Unable to connect")]
        return []

    import dataclasses

    # An OS metric is planned only for a target with a way onto its host.
    target = dataclasses.replace(_target("server-a"), cmd_access={
        "enabled": True, "method": "ssh", "host": "127.0.0.1", "credential_name": "os", "auth_type": "password"})
    _wire(monkeypatch, targets=[target], definitions=_gate_definitions(), collect_one=collect_one,
          max_parallel=max_parallel)
    summary = collect_metrics(config=_config(tmp_path), dry_run=False, force=True)
    return asked, summary


@pytest.mark.parametrize("max_parallel", [1, 16])
def test_a_server_that_does_not_connect_is_asked_once_and_its_os_metrics_still_run(tmp_path, monkeypatch, max_parallel):
    """A SQL Server that answered nothing gave INSTANCE_STATUS CRITICAL and a WARNING row per other metric,
    each after its own connect attempt (~36 rows, over a minute - the operator's walk of a new install,
    2026-11-30). Now its availability batch is asked first, the rest of its SQL metrics wait for it and are
    not asked; the OS metric goes onto the host another way and runs."""
    asked, summary = _gated_pass(tmp_path, monkeypatch, connects=False, max_parallel=max_parallel)

    assert sorted(asked) == ["INSTANCE_STATUS", "OS_INFO"]
    assert asked[0] == "INSTANCE_STATUS"
    assert summary.critical_count == 1 and summary.warning_count == 0
    # one line for the server, the count of every batch left out summed, naming the connect failure
    assert summary.message.count("SKIP unreachable server=server-a") == 1
    assert "SKIP unreachable server=server-a sql_metrics=2: Connection failed" in summary.message


@pytest.mark.parametrize("max_parallel", [1, 16])
def test_a_server_that_connects_runs_every_metric(tmp_path, monkeypatch, max_parallel):
    asked, summary = _gated_pass(tmp_path, monkeypatch, connects=True, max_parallel=max_parallel)

    assert sorted(asked) == ["BACKUP_AGE", "INSTANCE_STATUS", "OS_INFO", "PERFORMANCE_WAIT_STATS"]
    assert asked[0] == "INSTANCE_STATUS"
    assert "unreachable" not in summary.message


def test_a_statement_that_fails_after_connecting_closes_nothing():
    """Only the connect gates: a query that failed or timed out on a server that answered says nothing
    about the server's other metrics, and a per-database row is one database."""
    from dbabrain.metrics import collector

    metric = _gate_definitions()[0]
    target = _target("server-a")

    def row(**kw):
        return collector._metric_result(metric, target, 5, "2026-11-30T07:35:51Z", **kw)

    assert collector._connect_refused(metric, [row(status="CRITICAL", message="Connection failed: refused")])
    assert not collector._connect_refused(metric, [row(status="WARNING", message="SQL execution failed: timeout")])
    assert not collector._connect_refused(metric, [row(status="WARNING", metric_item="db1",
                                                       message="Connection failed: refused")])
    assert not collector._connect_refused(_gate_definitions()[3], [row(status="CRITICAL", message="Connection failed: x")])


def test_the_metrics_of_one_batch_that_met_the_same_refusal_are_one_row(tmp_path, monkeypatch):
    """Inside the availability batch the other SQL metrics met the same refused connect at once (the
    batch asks the target once): they are one fact, kept as INSTANCE_STATUS's CRITICAL row - not four
    WARNING rows more, as a walk of a new install found."""
    from dbabrain.metrics import collector

    definitions = [
        MetricDefinition(metric_code="DATABASE_STATUS", db_type="sqlserver", category="availability",
                         default_importance=5, active=True, collector_type="sql", default_timeout=5),
        # First in its batch by the catalog's word (gates_the_batch, 2.1.0), as the shipped catalog states it.
        MetricDefinition(metric_code="INSTANCE_STATUS", db_type="sqlserver", category="availability",
                         default_importance=5, active=True, collector_type="sql", default_timeout=5,
                         gates_the_batch=True),
        MetricDefinition(metric_code="LINKED_SERVER_STATUS", db_type="sqlserver", category="availability",
                         default_importance=3, active=True, collector_type="sql", default_timeout=5),
    ]

    def collect_one(*, target, metric):
        status = "CRITICAL" if metric.metric_code == "INSTANCE_STATUS" else "WARNING"
        return [collector._metric_result(metric, target, 5, "2026-11-30T07:35:51Z", status=status,
                                         message="Connection failed: Unable to connect")]

    _wire(monkeypatch, targets=[_target("server-a")], definitions=definitions, collect_one=collect_one, max_parallel=1)
    summary = collect_metrics(config=_config(tmp_path), dry_run=False, force=True)

    assert (summary.critical_count, summary.warning_count, summary.result_count) == (1, 0, 1)
    assert summary.message.startswith("SKIP unreachable server=server-a sql_metrics=2")


@pytest.mark.parametrize("max_parallel", [1, 16])
def test_windowed_availability_metrics_of_a_server_that_refused_are_not_asked(tmp_path, monkeypatch, max_parallel):
    """A windowed metric runs in a batch of its own, so the merge of one batch's refusals never saw it: a server
    that answered nothing still gave INSTANCE_STATUS CRITICAL and four WARNING rows on its first pass (found
    writing a guide from a real run, 2026-11-30). INSTANCE_STATUS goes first; once it refused, the target's
    later SQL metrics are not asked, windowed or not."""
    from dbabrain.lib.time_window import TimeWindow
    from dbabrain.metrics import collector

    always = TimeWindow(from_hour=0)
    definitions = [
        MetricDefinition(metric_code="DATABASE_STATUS", db_type="sqlserver", category="availability",
                         default_importance=5, active=True, collector_type="sql", default_timeout=5,
                         schedule_window=always),
        MetricDefinition(metric_code="LINKED_SERVER_STATUS", db_type="sqlserver", category="availability",
                         default_importance=3, active=True, collector_type="sql", default_timeout=5,
                         schedule_window=always),
        # First in its batch by the catalog's word (gates_the_batch, 2.1.0), as the shipped catalog states it.
        MetricDefinition(metric_code="INSTANCE_STATUS", db_type="sqlserver", category="availability",
                         default_importance=5, active=True, collector_type="sql", default_timeout=5,
                         gates_the_batch=True),
    ]
    asked = []

    def collect_one(*, target, metric):
        asked.append(metric.metric_code)
        status = "CRITICAL" if metric.metric_code == "INSTANCE_STATUS" else "WARNING"
        return [collector._metric_result(metric, target, 5, "2026-11-30T07:35:51Z", status=status,
                                         message="Connection failed: Unable to connect")]

    _wire(monkeypatch, targets=[_target("server-a")], definitions=definitions, collect_one=collect_one,
          max_parallel=max_parallel)
    summary = collect_metrics(config=_config(tmp_path), dry_run=False, force=True, include_windowed=True)

    assert asked == ["INSTANCE_STATUS"]
    assert (summary.critical_count, summary.warning_count, summary.result_count) == (1, 0, 1)
    assert "SKIP unreachable server=server-a sql_metrics=2" in summary.message
