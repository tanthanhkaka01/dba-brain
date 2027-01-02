"""A change between two reads of an inventory metric is an event - and only a change is (1.324; a store metric since 2.1.0).

Who is in the host's administrator groups, which keys open root, whether a database's files are
encrypted: these metrics are inventories, and their rows are OK on purpose - a WARNING for every
member of ``sudo`` would fire on every host, on every read, for ever, and teach its reader to ignore
it. What somebody has to look at is the moment one of them changes: an account added to an admin
group, a new root key, password login turned on, a database's encryption turned off.

Until 2.1.0 the engine held each read to the one before it (``change_alert``). Since then the change is a
metric of its own - ``SECURITY_HOST_ADMINS_CHANGE``, ``SECURITY_DATA_ENCRYPTION_CHANGE``, one ``store``
file - handed the inventory's two newest reads from the store, its levels in ``collector_env``
(plan audits/20261211_plan_metrics_read_from_the_store.md, section 6a row 1). These tests hold the rules
that keep it honest, now against that file: the first read is the baseline; a read that failed reports
nothing and is never a baseline; a section the collector could not read is never "everything was
removed"; a kind the metric does not state is not reported; each change names both reads and the stored
rows it was made from; and a node's own ``change_alert`` is moved by ``upgrade-config``.
"""
from __future__ import annotations

import dataclasses
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import metric_run

from dbabrain.lib import severity_map, store_reads_upgrade
from dbabrain.lib.interval_rates import message_fields
from dbabrain.metrics import collector
from dbabrain.metrics.definitions import load_metric_definitions
from dbabrain.metrics.models import MetricResult, MetricTarget
from dbabrain.metrics.storage import MetricStore

REPO = Path(__file__).resolve().parents[2]
SHIPPED = REPO / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
_spec = importlib.util.spec_from_file_location(
    "inventory_change", REPO / "dbabrain" / "metrics" / "collectors" / "store" / "inventory_change.py")
inventory_change = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inventory_change)

T1, T2, T3 = "2026-11-11T08:00:00Z", "2026-11-11T09:00:00Z", "2026-11-11T10:00:00Z"
HOST_ENV = {"CHANGE_ADDED_STATUS": "ERROR", "CHANGE_REMOVED_STATUS": "WARNING", "CHANGE_CHANGED_STATUS": "ERROR",
            "FRESH_READ_SECONDS": "600"}
TARGET = MetricTarget(target_id="ACME-192-0-2-10/host", server_id="ACME-192-0-2-10", ip="192.0.2.10",
                      db_type="host", db_name="", credential_name="", platform="linux",
                      cmd_access={"enabled": True, "method": "ssh"})


def _read(at, *rows, first_id=1):
    """One handed read: ``rows`` are ``(item, value, unit)``."""
    items = {}
    for offset, (item, value, unit) in enumerate(rows):
        items[item] = {"result_id": first_id + offset, "metric_code": "SECURITY_HOST_ADMINS",
                       "metric_value": value, "metric_unit": unit}
    return {"collected_at": at, "items": items}


def test_a_port_a_client_opens_for_seconds_is_no_change_where_the_setting_names_it():
    """The DHCP client's: 84 changes of one host's ports, and every one of them its own."""
    before = _read(T1, ("listen:tcp:1433", "any", "listener"))
    after = _read(T2, ("listen:tcp:1433", "any", "listener"), ("listen:udp:68", "address", "listener"), ("listen:tcp:4444", "any", "listener"), first_id=10)
    leave = {"CHANGE_LEAVE_OUT": "listen:udp:68 listen:udp:546"}
    told = {name: [row["metric_item"] for row in inventory_change.evaluate(_handover(after, before), env) if row["metric_unit"] == "change"]
            for name, env in (("named", {**HOST_ENV, **leave}), ("not", HOST_ENV))}
    assert told == {"named": ["change:added:listen:tcp:4444"], "not": ["change:added:listen:tcp:4444", "change:added:listen:udp:68"]}
    stated = next(metric for metric in json.loads(SHIPPED.read_text(encoding="utf-8"))["metrics"] if metric["metric_code"] == "SECURITY_HOST_LISTENERS_CHANGE")
    assert stated["collector_env"]["CHANGE_LEAVE_OUT"] == leave["CHANGE_LEAVE_OUT"]


def _member(item, value="member", unit="account"):
    return (item, value, unit)


def _kinds(found):
    return [(change["kind"], change["item"]) for change in found]


def _handover(*reads, as_of=None):
    return {"state": "ok" if reads else "none", "metric_code": "SECURITY_HOST_ADMINS",
            "as_of": as_of or (reads[0]["collected_at"] if reads else T3), "reads": list(reads)}


def _changes(rows):
    return [(row["metric_item"], row["status"]) for row in rows if row["metric_unit"] == "change"]


# --------------------------------------------------------------------------- the comparison itself
def test_an_account_added_to_an_admin_group_is_an_added_change():
    before = _read(T1, _member("group:sudo:alice"))
    after = _read(T2, _member("group:sudo:alice"), _member("group:sudo:mallory"), first_id=10)
    assert _kinds(inventory_change.changes(before, after)) == [("added", "group:sudo:mallory")]


def test_an_account_taken_out_of_a_group_is_a_removed_change():
    before = _read(T1, _member("group:sudo:alice"), _member("group:sudo:bob"))
    after = _read(T2, _member("group:sudo:alice"), first_id=10)
    assert _kinds(inventory_change.changes(before, after)) == [("removed", "group:sudo:bob")]


def test_a_setting_with_another_value_is_a_changed_change_naming_both_values():
    before = _read(T1, ("sshd:PasswordAuthentication", "no", "setting"))
    after = _read(T2, ("sshd:PasswordAuthentication", "yes", "setting"), first_id=10)
    found = inventory_change.changes(before, after)
    assert [(item["kind"], item["before"], item["after"], item["before_id"], item["after_id"]) for item in found] == [
        ("changed", "no", "yes", "1", "10")]
    line = inventory_change.change_message(found[0], previous_at=T1, current_at=T2)
    assert "sshd:PasswordAuthentication: no -> yes" in line and T1 in line and T2 in line


def test_two_reads_that_say_the_same_report_nothing():
    rows = [_member("group:sudo:alice"), ("uid0:root", "uid 0", "account"), ("root_key:SHA256:abc", "ED25519", "key")]
    assert inventory_change.changes(_read(T1, *rows), _read(T2, *reversed(rows), first_id=10)) == []


def test_a_section_that_could_not_be_read_is_never_everything_was_removed():
    # Yesterday root's keys were read; today sudo no longer answers without a password.
    before = _read(T1, ("root_key:SHA256:abc", "ED25519", "key"), _member("group:sudo:alice"))
    after = _read(T2, ("root_key", "unreadable", "unreadable"), _member("group:sudo:alice"), first_id=10)
    assert inventory_change.changes(before, after) == []
    # ... and the day access comes back, the keys are not all "new".
    assert inventory_change.changes(after, before) == []


def test_an_unreadable_section_hides_only_its_own_items():
    before = _read(T1, ("group:Administrators", "unreadable", "unreadable"), ("rdp:enabled", "no", "setting"))
    after = _read(T2, _member("group:Administrators:CORP\\mallory", "User"), ("rdp:enabled", "yes", "setting"),
                  first_id=10)
    assert _kinds(inventory_change.changes(before, after)) == [("changed", "rdp:enabled")]


def test_what_the_read_was_made_with_is_not_inventory():
    assert inventory_change.changes(_read(T1, ("read_as", "dbadmin", "summary")),
                                    _read(T2, ("read_as", "root", "summary"), first_id=10)) == []


# --------------------------------------------------------------------------- the rows the file gives
def test_a_section_only_one_of_the_two_reads_is_made_of_is_a_baseline_and_not_news():
    """The first read after an upgrade: a collector that looks at more would have raised an ERROR for each account it found."""
    before = _read(T1, ("read_as", "dev", "summary"), _member("group:sudo:dev"), _member("uid0:root", "uid 0"), ("root_key", "unreadable", "unreadable"))
    after = _read(T2, ("read_as", "root", "summary"), ("sections", "account|uid0|sudo|key", "summary"), _member("account:dev", "/bin/bash"),
                  _member("uid0:root", "uid 0"), _member("uid0:toor", "uid 0"), _member("sudo:dev", "(ALL) ALL"), _member("key:dev:SHA256:a", "RSA"), first_id=50)

    assert _kinds(inventory_change.changes(before, after)) == [("added", "uid0:toor")], "what both reads looked at is still compared"
    summary = inventory_change.evaluate(_handover(after, before), HOST_ENV)[-1]
    assert summary["message"].endswith("read for the first time, the baseline: account key sudo")

    later = _read(T3, ("read_as", "root", "summary"), ("sections", "account|uid0|sudo|key", "summary"), _member("account:dev", "/bin/bash"),
                  _member("uid0:root", "uid 0"), _member("uid0:toor", "uid 0"), first_id=90)
    assert _kinds(inventory_change.changes(after, later)) == [("removed", "key:dev:SHA256:a"), ("removed", "sudo:dev")], (
        "a section whose last item went is news: both reads say they are made of it")


def test_a_section_listed_in_another_way_is_a_baseline_and_the_others_are_still_compared():
    """A collector that gave each program a row of its own told 595 changes on 70 hosts; no host had changed."""
    before = _read(T1, ("sections", "task|service", "summary"), _member("service:windows", "12 services"), _member("task:a", "x"))
    after = _read(T2, ("sections", "task|service@2", "summary"), _member("service:windows", "11 services"), _member("service:sshd", "auto"),
                  _member("task:a", "x"), _member("task:b", "y"), first_id=50)
    assert _kinds(inventory_change.changes(before, after)) == [("added", "task:b")]
    assert inventory_change.evaluate(_handover(after, before), HOST_ENV)[-1]["message"].endswith(
        "listed in another way than at the read before, the baseline: service")

    later = _read(T3, ("sections", "task|service@2", "summary"), _member("service:windows", "11 services"), _member("task:a", "x"),
                  _member("task:b", "y"), first_id=90)
    assert _kinds(inventory_change.changes(after, later)) == [("removed", "service:sshd")], "the same way twice is compared"

    unsaid = _read(T1, _member("service:windows", "12 services"), _member("task:a", "x"))
    assert _kinds(inventory_change.changes(unsaid, after)) == [("added", "task:b")], "a read that says nothing was listed the first way"


def test_the_first_read_is_the_baseline_and_reports_nothing():
    rows = inventory_change.evaluate(_handover(_read(T1, _member("group:sudo:alice"))), HOST_ENV)
    assert _changes(rows) == [] and "the baseline" in rows[-1]["message"]


def test_an_added_account_is_one_error_row_naming_both_reads_and_the_rows_it_was_made_from():
    rows = inventory_change.evaluate(_handover(
        _read(T2, _member("group:sudo:alice"), _member("group:docker:mallory"), first_id=10),
        _read(T1, _member("group:sudo:alice"))), HOST_ENV)
    assert _changes(rows) == [("change:added:group:docker:mallory", "ERROR")]
    cited = message_fields(rows[0]["message"])
    assert T1 in rows[0]["message"] and T2 in rows[0]["message"]
    assert cited["source_metric"] == "SECURITY_HOST_ADMINS" and cited["source_ids"] == "11"
    assert cited["source_at"] == T2


def test_a_removed_account_is_a_warning_and_an_unchanged_read_is_silent():
    removed = inventory_change.evaluate(_handover(
        _read(T2, _member("group:sudo:alice"), first_id=10),
        _read(T1, _member("group:sudo:alice"), _member("group:sudo:bob"))), HOST_ENV)
    assert _changes(removed) == [("change:removed:group:sudo:bob", "WARNING")]
    assert message_fields(removed[0]["message"])["source_ids"] == "2"
    unchanged = inventory_change.evaluate(_handover(
        _read(T3, _member("group:sudo:alice"), first_id=20), _read(T2, _member("group:sudo:alice"), first_id=10)),
        HOST_ENV)
    assert _changes(unchanged) == [] and unchanged[-1]["status"] == "OK"


def test_a_read_that_failed_this_pass_reports_nothing_and_the_last_good_read_stays_the_baseline():
    # The source's read of this pass failed, so the store hands T2 and T1 - the newest is not this pass's.
    stale = _handover(_read(T2, _member("group:sudo:alice"), _member("group:sudo:mallory"), first_id=10),
                      _read(T1, _member("group:sudo:alice")), as_of=T3)
    rows = inventory_change.evaluate(stale, HOST_ENV)
    assert _changes(rows) == [] and "nothing compared" in rows[-1]["message"]


def test_a_kind_the_metric_does_not_state_is_not_reported():
    # The encryption inventory states `changed` only: a database created or dropped is not an event.
    env = {**HOST_ENV, "CHANGE_ADDED_STATUS": "NONE", "CHANGE_REMOVED_STATUS": "NONE"}
    rows = inventory_change.evaluate(_handover(
        _read(T2, ("SalesDb", "not encrypted", "tde"), ("Scratch", "not encrypted", "tde"), first_id=10),
        _read(T1, ("SalesDb", "encrypted", "tde"))), env)
    assert _changes(rows) == [("change:changed:SalesDb", "ERROR")]
    assert "encrypted -> not encrypted" in rows[0]["message"]
    assert "1 of a kind not reported" in rows[-1]["message"]


def test_a_store_that_could_not_answer_is_said_and_compares_nothing():
    rows = inventory_change.evaluate({"state": "store_error", "error": "down", "metric_code": "SECURITY_HOST_ADMINS",
                                      "reads": []}, HOST_ENV)
    assert [(row["metric_item"], row["status"]) for row in rows] == [("changes", "UNKNOWN")]


# --------------------------------------------------------------------------- through the engine
def _now(minutes_ago=0.0):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stored(item, at, value="member", unit="account"):
    return MetricResult(target_id=TARGET.target_id, server_id=TARGET.server_id, ip=TARGET.ip, db_type="host",
                        db_name="", metric_code="SECURITY_HOST_ADMINS", metric_item=item, metric_value=value,
                        metric_unit=unit, status="OK", importance=1, message=None, collected_at=at)


@pytest.fixture
def shipped():
    return {metric.metric_code: metric for metric in load_metric_definitions(SHIPPED)}


@pytest.fixture
def store(tmp_path):
    store = MetricStore(tmp_path / "store.sqlite")
    collector._STORE_READER[0] = store
    yield store
    collector._STORE_READER[0] = None


def _run(target, shipped):
    return collector._collect_metric_batch(target=target, planned=[(shipped["SECURITY_HOST_ADMINS_CHANGE"], 1)],
                                           secrets={})[0]


def test_an_added_account_through_the_engine_is_a_finding_about_the_target(store, shipped):
    first, second = _now(60), _now(0.5)
    store.insert_results(run_id=metric_run(store, 1), results=[
        _stored("group:sudo:alice", first), _stored("group:sudo:alice", second), _stored("group:docker:mallory", second)])
    rows = _run(TARGET, shipped)
    change = [row for row in rows if row.metric_unit == "change"]
    assert [(row.metric_code, row.metric_item, row.status) for row in change] == [
        ("SECURITY_HOST_ADMINS_CHANGE", "change:added:group:docker:mallory", "ERROR")]
    # A finding about the target, not a broken collector: the coverage panel reads error_type.
    assert change[0].error_type == "CHECK_FAILED"
    assert "source_ids=" in change[0].message


def test_a_targets_severity_map_reaches_a_change_row_under_the_change_metrics_code(store, shipped):
    first, second = _now(60), _now(0.5)
    store.insert_results(run_id=metric_run(store, 1), results=[
        _stored("group:sudo:alice", first), _stored("group:sudo:alice", second), _stored("group:sudo:mallory", second)])
    lab = dataclasses.replace(TARGET, metrics_config={"metric_overrides": {
        "SECURITY_HOST_ADMINS_CHANGE": {"severity_map": {"ERROR": "LOGGING"}}}})
    changes = [row for row in _run(lab, shipped) if row.metric_unit == "change"]
    # Stored at its grade; told at LOGGING where an alert is decided (2.4.0.3).
    assert [row.status for row in changes] == ["ERROR"]
    assert [severity_map.alert_level(lab.metrics_config, row.metric_code, row.metric_item, row.status)
            for row in changes] == ["LOGGING"]


# --------------------------------------------------------------------------- the catalog and its upgrade
def test_the_two_shipped_change_metrics_state_their_levels_and_follow_their_inventory(shipped):
    host, encryption = shipped["SECURITY_HOST_ADMINS_CHANGE"], shipped["SECURITY_DATA_ENCRYPTION_CHANGE"]
    assert {key: host.collector_env[key] for key in store_reads_upgrade.KIND_ENV.values()} == {
        "CHANGE_ADDED_STATUS": "ERROR", "CHANGE_REMOVED_STATUS": "WARNING", "CHANGE_CHANGED_STATUS": "ERROR"}
    assert {key: encryption.collector_env[key] for key in store_reads_upgrade.KIND_ENV.values()} == {
        "CHANGE_ADDED_STATUS": "NONE", "CHANGE_REMOVED_STATUS": "NONE", "CHANGE_CHANGED_STATUS": "ERROR"}
    assert host.store_reads["metric_code"] == "SECURITY_HOST_ADMINS" and host.store_reads["reads"] == 2
    assert encryption.store_reads["metric_code"] == "SECURITY_DATA_ENCRYPTION"


def test_no_metric_states_change_alert_any_more():
    for path in (SHIPPED, REPO / "data" / "metric_definitions.example.json"):
        document = json.loads(path.read_text(encoding="utf-8"))
        assert [item["metric_code"] for item in document["metrics"] if "change_alert" in item] == [], path


def test_a_node_catalog_still_stating_change_alert_leaves_that_metric_out_until_it_is_upgraded(tmp_path, capsys):
    """Since P4 the catalog is read through its model, strict: ``change_alert`` is a key the model does not
    declare, so the metric stating it is left out and said on stderr - and its change metric, which reads it
    from the store, then names a metric the catalog does not hold. ``upgrade-config`` (the next test) is the way
    back."""
    from dbabrain.lib.errors import InvalidConfig

    document = json.loads(SHIPPED.read_text(encoding="utf-8"))
    next(item for item in document["metrics"] if item["metric_code"] == "SECURITY_HOST_ADMINS")["change_alert"] = {
        "added": "ERROR"}
    path = tmp_path / "metric_definitions.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(InvalidConfig, match="'SECURITY_HOST_ADMINS' is not a metric of this catalog"):
        load_metric_definitions(path)
    assert "change_alert: Extra inputs are not permitted" in capsys.readouterr().err


def test_upgrade_config_moves_a_nodes_change_alert_into_its_change_metric():
    shipped = json.loads(SHIPPED.read_text(encoding="utf-8"))
    node = json.loads(SHIPPED.read_text(encoding="utf-8"))
    node.pop("collection")
    node["metrics"] = [item for item in node["metrics"] if not item["metric_code"].endswith("_CHANGE")
                       and item["metric_code"] != "OS_CPU_BUSY_INTERVAL"]
    for item in node["metrics"]:
        if item["metric_code"] == "SECURITY_HOST_ADMINS":
            item["change_alert"] = {"added": "CRITICAL", "removed": "WARNING"}
    changes = store_reads_upgrade.state_store_reads(node, shipped)
    by_code = {item["metric_code"]: item for item in node["metrics"]}
    assert "change_alert" not in by_code["SECURITY_HOST_ADMINS"]
    assert {key: by_code["SECURITY_HOST_ADMINS_CHANGE"]["collector_env"][key]
            for key in store_reads_upgrade.KIND_ENV.values()} == {
        "CHANGE_ADDED_STATUS": "CRITICAL", "CHANGE_REMOVED_STATUS": "WARNING", "CHANGE_CHANGED_STATUS": "NONE"}
    # The encryption inventory stated none on this node: it never reported a change, and is not made to.
    assert by_code["SECURITY_DATA_ENCRYPTION_CHANGE"]["active"] is False
    assert node["collection"]["store_reads_max_reads"] == shipped["collection"]["store_reads_max_reads"]
    assert {change["where"] for change in changes} >= {"metrics[SECURITY_HOST_ADMINS]", "collection"}
    # Idempotent: a second run plans nothing.
    assert store_reads_upgrade.state_store_reads(node, shipped) == []
