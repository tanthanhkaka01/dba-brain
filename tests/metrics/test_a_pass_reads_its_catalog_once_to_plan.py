"""A collect pass reads `metric_definitions.json` once to plan, and asks no more of a metric than its plan needs.

Why it matters: the scheduler starts a pass every few seconds, and a pass plans every metric of every target before it
finds what is due. The catalog - 170 metrics, 420 KB - was read four times for that: twice whole, once of them only for
its list of codes, and once more each time for one number of its `collection` block. Which variant runs on a target was
worked out for each of some three thousand pairs, to ask it for an interval no variant of the metric states.

What the plan is must not change with what it costs: the switched-off metrics are still known to the overrides, a
variant's own interval still counts, and an operator's file still stands in front of the shipped one.
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest

from dbabrain.lib import json_io
from dbabrain.lib.config import DbaBrainConfig
from dbabrain.metrics import collector, definitions
from dbabrain.metrics.collector import collect_metrics

SHIPPED = Path(collector.__file__).parent / "catalogue" / "metric_definitions.json"


@pytest.fixture
def node(estate, monkeypatch):
    """A node with the shipped catalog, `INSTANCE_CLOCK` switched off, and one PostgreSQL server with nothing due."""
    catalog = json.loads(SHIPPED.read_text(encoding="utf-8"))
    for metric in catalog["metrics"]:
        if metric["metric_code"] == "INSTANCE_CLOCK":
            metric["active"] = False
    path = estate.write("metric_definitions.json", catalog)
    estate.db_instances(estate.instance(server_id="ACME-PG-01", db_type="postgresql", port=5432, major_version=16,
                                        service_name="postgres", database_name="postgres", metrics={"enabled": True}))
    path = Path(path) if path else estate.data_dir / "metric_definitions.json"
    monkeypatch.setattr(collector, "DEFAULT_DATA_DIR", estate.data_dir)
    monkeypatch.setattr(collector, "DEFAULT_DEFINITIONS_PATH", path)
    monkeypatch.setattr(collector, "DEFAULT_OVERRIDES_PATH", estate.data_dir / "metric_importance_overrides.json")
    config = DbaBrainConfig(log_dir=estate.root / "logs", runtime_dir=estate.root / "runtime",
                            sqlite_path=estate.root / "store.sqlite3")
    return SimpleNamespace(estate=estate, config=config, catalog=path)


def _overrides(node, *codes):
    node.estate.write("metric_importance_overrides.json", {
        "scale": {"min": 0, "max": 5},
        "instance_overrides": [{"match": {"server_id": "ACME-PG-01"}, "importance": {code: 2 for code in codes}}]})


def _plan(node, monkeypatch) -> set[str]:
    """The codes one pass plans, finding nothing due: everything it does is its plan."""
    planned: list = []
    monkeypatch.setattr(collector, "_still_due", lambda items, **_kw: planned.extend(items) or [])
    collect_metrics(config=node.config)
    return {metric.metric_code for _target, metric, _importance in planned}


def test_the_catalog_is_read_once_for_a_plan(node, monkeypatch):
    opened: list[str] = []
    real = Path.open
    monkeypatch.setattr(Path, "open", lambda self, *a, **k: opened.append(self.name) or real(self, *a, **k))

    planned = _plan(node, monkeypatch)

    assert opened.count(node.catalog.name) == 1
    assert "INSTANCE_STATUS" in planned and "INSTANCE_CLOCK" not in planned, "a switched-off metric is not planned"


def test_an_override_of_a_switched_off_metric_is_known_and_a_misspelled_one_is_said(node, monkeypatch):
    _overrides(node, "INSTANCE_CLOCK", "INSTANCE_STATSU")

    with warnings.catch_warnings(record=True) as said:
        warnings.simplefilter("always")
        _plan(node, monkeypatch)

    unknown = [str(item.message) for item in said if "unknown metric_code" in str(item.message)]
    assert unknown == ["metric_importance_overrides references unknown metric_code: INSTANCE_STATSU"]


def test_the_limit_on_store_reads_is_the_one_the_same_read_states(node):
    """`collection.store_reads_max_reads` came from a read of its own: a declaration above it is refused as before."""
    catalog = json_io.load_json_file(node.catalog, raw=True)
    asked = max(metric["store_reads"]["reads"] for metric in catalog["metrics"]
                if "reads" in (metric.get("store_reads") or {}) and metric["store_reads"]["source"] != "metric_results_by_day")
    catalog["collection"]["store_reads_max_reads"] = asked - 1
    node.estate.write("metric_definitions.json", catalog)

    with pytest.raises(Exception, match=rf"is above collection.store_reads_max_reads \({asked - 1}\)"):
        definitions.load_metric_definitions(node.catalog)


def test_an_operators_file_stands_in_front_of_the_shipped_one_and_only_for_itself(tmp_path):
    own = tmp_path / "metrics"
    (own / "postgresql").mkdir(parents=True)
    shipped = next((SHIPPED.parents[1] / "collectors" / "postgresql").glob("*.sql")).name
    (own / "postgresql" / shipped).write_text("SELECT 1", encoding="utf-8")
    other = next(path.name for path in (SHIPPED.parents[1] / "collectors" / "postgresql").glob("*.sql")
                 if path.name != shipped)

    assert definitions._resolve_metric_file(own, f"postgresql/{shipped}") == (own / "postgresql" / shipped).resolve()
    assert definitions._resolve_metric_file(own, f"postgresql/{other}") == (
        SHIPPED.parents[1] / "collectors" / "postgresql" / other).resolve()
    assert definitions._resolve_metric_file(own, "postgresql/none.sql") == (own / "postgresql" / "none.sql").resolve()


def test_which_variant_runs_is_asked_only_where_one_states_an_interval_of_its_own(monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(collector, "_resolve_metric_file_path",
                        lambda metric, _target: asked.append(metric.metric_code) or Path("b.sql"))
    variant = lambda path, seconds: SimpleNamespace(path=Path(path), repeat_interval=seconds)  # noqa: E731
    none_states = SimpleNamespace(metric_code="PLAIN", interval_seconds=300, variants=[variant("a.sql", None),
                                                                                      variant("b.sql", None)])
    one_states = SimpleNamespace(metric_code="OWN", interval_seconds=300, variants=[variant("a.sql", None),
                                                                                   variant("b.sql", 3600)])

    assert collector._repeat_interval_for(none_states, None) == 300
    assert collector._repeat_interval_for(one_states, None) == 3600
    assert asked == ["OWN"]
