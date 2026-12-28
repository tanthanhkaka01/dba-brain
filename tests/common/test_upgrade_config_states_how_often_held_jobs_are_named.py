"""`upgrade-config` states how often the jobs a silent node holds are named on Telegram: `held_runs_again_seconds`.

The alert was told once. On 2026-12-26 that one message was missed, and six jobs - two log backups among them - stood for 29 minutes.
The field may be left out, and then it is told once as before: a daemon of 2.10 on a file from before it must start.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.common import config_upgrade
from dbabrain.lib import scheduler_lease as rule

BLOCK = {"lease_seconds": 60, "renew_seconds": 10, "handover_wait_seconds": 1800, "service_leave_seconds": 120}


def _upgrade(tmp_path, document):
    path = tmp_path / "store_config.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    _message, answer = config_upgrade.upgrade({"data_dir": str(tmp_path), "dry_run": False, "steps": ["held-runs"]})
    return answer["steps"][0]["records_changed"], json.loads(path.read_text(encoding="utf-8"))


def test_a_block_from_before_it_starts_a_daemon_and_is_given_it_by_the_upgrade(tmp_path):
    before = rule.require(rule.parse_settings(BLOCK, source="x"), source="x")
    assert before.held_runs_again_seconds is None

    changed, after = _upgrade(tmp_path, {"scheduler_lease": dict(BLOCK)})
    assert changed == 1 and after == {"scheduler_lease": {**BLOCK, "held_runs_again_seconds": 900}} == {"scheduler_lease": rule.SHIPPED_SETTINGS}
    assert _upgrade(tmp_path, after)[0] == 0, "a second run writes nothing"


@pytest.mark.parametrize("document", [{"scheduler_lease": {**BLOCK, "held_runs_again_seconds": 3600}}, {"backend": "sqlite"}])
def test_a_nodes_own_number_stays_and_a_file_with_no_block_is_another_steps(tmp_path, document):
    assert _upgrade(tmp_path, document) == (0, document)


@pytest.mark.parametrize("value", [59, 0, "900", True, None])
def test_a_number_that_cannot_be_is_refused_by_name(value):
    with pytest.raises(rule.LeaseConfigInvalid, match="held_runs_again_seconds must be a whole number of seconds, 60 or more"):
        rule.parse_settings({**BLOCK, "held_runs_again_seconds": value}, source="store_config.json")


def test_the_step_is_one_of_an_upgrade_and_is_told_of():
    assert "held-runs" in config_upgrade.STEPS and "held-runs" in config_upgrade.USAGE
