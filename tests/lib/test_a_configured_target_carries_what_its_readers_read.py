"""The target the reports load carries every field they read, and names each server as the collector does (2.7.0.37).

``load_config_metric_targets`` answered an object with whatever fields it happened to set. ``metrics_config`` was not
one of them, its readers asked for it with a default, and for four days every ``severity_map`` of the estate was read
as absent. What is held here is the hand-over itself: the fields, both loaders agreeing on a target's id and settings
(a report looks a stored row up by the id the collector wrote), and a target without the field being an error.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dbabrain.lib import data_sources
from dbabrain.lib.data_sources.collection_targets import load_metric_targets
from dbabrain.reports import metrics_reports as mr

METRICS = {"enabled": True, "severity_map": {"CRITICAL": "LOGGING"},
           "metric_overrides": {"OS_CPU_USAGE": {"severity_map": {"WARNING": "LOGGING"}}}}


def _load(estate, *records):
    estate.db_instances(*records)
    return data_sources.load_config_metric_targets(data_dir=estate.data_dir)


def test_a_target_carries_its_record_s_metrics_whole(estate):
    [target] = _load(estate, estate.instance(metrics=METRICS))

    assert target.metrics_config == METRICS


@pytest.mark.parametrize("metrics", [None, {}, {"enabled": True}], ids=["absent", "empty", "no-map"])
def test_a_record_with_no_map_carries_no_map(estate, metrics):
    record = estate.instance() if metrics is None else estate.instance(metrics=metrics)

    [target] = _load(estate, record)

    assert target.metrics_config == (metrics or {})


def test_the_target_found_by_its_server_id_carries_them_too(estate):
    estate.db_instances(estate.instance(metrics=METRICS))

    target = data_sources.resolve_config_metric_target(server_id="ACME-192-0-2-10", data_dir=estate.data_dir)

    assert target.metrics_config == METRICS


def test_the_reports_and_the_collector_name_a_target_alike_and_read_the_same_settings(estate):
    """A report finds a row's map by ``target_id``: an id spelled another way would lose the map just as silently."""
    records = [estate.instance(metrics=METRICS),
               estate.instance(server_id="ACME-192-0-2-20", ip="192.0.2.20", db_type="postgresql", port=5432,
                               service_name="", instance_name="PG16", metrics={"enabled": True}),
               estate.instance(server_id="ACME-192-0-2-30-HOST", ip="192.0.2.30", db_type="host", service_name="",
                               instance_name="", server_name="HOST-30", platform="linux", metrics=METRICS),
               estate.instance(server_id="ACME-192-0-2-40", ip="192.0.2.40", target_id="ACME-40/stated/ID",
                               metrics=METRICS)]
    reports = {t.target_id: t.metrics_config for t in _load(estate, *records)}

    collector = {t.target_id: t.metrics_config for t in load_metric_targets(data_dir=estate.data_dir)}

    assert len(reports) == 4
    assert reports == collector


def test_a_target_without_the_field_is_an_error_not_a_server_with_no_map():
    """The default that hid it: a missing field read as *nothing is lowered here*, with no line in any log."""
    row = {"target_id": "A/host/A", "metric_code": "OS_CPU_USAGE", "metric_item": "cpu", "status": "CRITICAL",
           "message": ""}

    with pytest.raises(AttributeError, match="metrics_config"):
        mr._told_at_alert_level([row], [SimpleNamespace(target_id="A/host/A")])


def test_a_configured_target_is_a_declared_type_that_refuses_a_field_it_does_not_have(estate):
    [target] = _load(estate, estate.instance())

    assert isinstance(target, data_sources.ConfiguredTarget)
    with pytest.raises(TypeError, match="metrics_config"):
        data_sources.ConfiguredTarget(**{name: value for name, value in vars(target).items() if name != "metrics_config"})
