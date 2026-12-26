"""A collection moves the samples older than the age its node states, and none on a node that states none.

The age was the default of a command line flag, 30 days, so it stood in the code and no file said it. It is
``metric_results_archive_after_seconds`` of ``store_config.json`` now. The flag is left for one run by hand.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from dbabrain.common import config_upgrade
from dbabrain.lib.config import StoreConfig, parse_config
from dbabrain.lib.errors import InvalidConfig
from dbabrain.metrics import cli
from dbabrain.metrics.collector import collect_metrics
from tests.metrics.test_a_metric_batch_is_claimed_by_one_pass_at_a_time import _config, _definition, _Store, wired  # noqa: F401

DAY = 86400


class _Recording(_Store):
    def __init__(self) -> None:
        super().__init__((None, None))
        self.asked: list[dict] = []

    def archive_old_results(self, **asked):
        self.asked.append(asked)
        return 3


@pytest.mark.parametrize("stated, by_hand, moved_at", [
    (30 * DAY, None, [30 * DAY]), (7 * DAY, None, [7 * DAY]), (30 * DAY, 2 * DAY, [2 * DAY]), (None, 2 * DAY, [2 * DAY]),
    (None, None, [])], ids=["the node's", "another node's", "a run by hand", "by hand on a node that states none", "none"])
def test_a_pass_moves_at_the_age_that_is_stated(tmp_path, wired, stated, by_hand, moved_at):  # noqa: F811
    store = _Recording()
    wired(store=store, definitions=[_definition()])
    config = replace(_config(tmp_path), store=StoreConfig(metric_results_archive_after_seconds=stated))

    summary = collect_metrics(config=config, archive_after_seconds=by_hand)

    assert [asked["after_seconds"] for asked in store.asked] == moved_at
    assert (f"older than {moved_at[0]} s" in summary.message) if moved_at else ("Archived" not in summary.message)


def test_the_flag_states_no_number_of_its_own():
    assert cli.parse_args(["collect"]).archive_days is None and cli.parse_args(["collect", "--archive-days", "7"]).archive_days == 7


@pytest.mark.parametrize("table", ["job_runs", "sql_runs", "metric_results", "sla_results", "target_health"])
def test_each_age_is_whole_seconds_of_the_store_file_and_absent_is_none(tmp_path, table):
    def read(**fields):
        path = tmp_path / "store_config.json"
        path.write_text(json.dumps({"backend": "sqlite", **fields}), encoding="utf-8")
        return parse_config({"store_config_file": str(path)}, base_dir=tmp_path).store

    field = f"{table}_archive_after_seconds"
    assert getattr(read(**{field: 7 * DAY}), field) == 7 * DAY and getattr(read(), field) is None
    for wrong in (0, -1, "30d", True, 1.5):
        with pytest.raises((ValueError, InvalidConfig), match=field):
            read(**{field: wrong})


# --------------------------------------------------------------------------- #
# A node that comes from an earlier version
# --------------------------------------------------------------------------- #
def _upgraded(tmp_path, **fields) -> dict:
    data = tmp_path / "data"
    data.mkdir()
    (data / "store_config.json").write_text(json.dumps({"backend": "sqlite", **fields}), encoding="utf-8")
    config_upgrade.upgrade({"data_dir": str(data), "dry_run": False})
    return json.loads((data / "store_config.json").read_text(encoding="utf-8"))


def test_the_upgrade_writes_the_thirty_days_every_node_ran_on_and_no_number_for_what_never_moved(tmp_path):
    after = _upgraded(tmp_path)
    assert after["metric_results_archive_after_seconds"] == 30 * DAY
    assert "sla_results_archive_after_seconds" not in after and "target_health_archive_after_seconds" not in after


def test_a_nodes_own_age_is_kept(tmp_path):
    assert _upgraded(tmp_path, metric_results_archive_after_seconds=7 * DAY)["metric_results_archive_after_seconds"] == 7 * DAY
