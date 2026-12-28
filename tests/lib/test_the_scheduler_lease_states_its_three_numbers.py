"""The scheduler lease's rules: three stated numbers, a node's own clock, and where each command runs.

Since 2.7.0.20 which node schedules is a lease in the store (plan
`audits/20261221_plan_two_nodes_rolling_upgrade.md`). Three places in such a design go wrong quietly,
and each is a rule held here, offline:

- **A number nobody stated.** How long a lease lasts decides how long the estate has no scheduler when
  a node dies, and how long a cut-off node may still start runs. A value standing in for a missing
  field would decide that without anybody having chosen it - so a block that leaves one out, misspells
  one, or states a lease too short to survive two missed renewals is refused by name.
- **The node's own clock.** The worker's wall clock is set back about a minute every day at 12:00Z.
  A holder that judged its lease's age by that clock would believe it for a minute too long - the
  minute in which the other node has already taken it. The holder's view is counted on a clock that
  does not step, from the moment *before* the renewal was sent, and ends a whole renewal early.
- **Where a command runs.** Every app command states whether every node runs it and whether it may
  start beside another node's run. `upgrade-config` writes both into a node's records; a value a
  record already states is kept. Where a *shipped* command runs is stated once, in the shipped
  `app_commands.json`, and read from there: a second copy of it in the code is how the two disagree.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import dbabrain
from dbabrain.lib import app_schedule
from dbabrain.lib import scheduler_lease as rule

BLOCK = {"lease_seconds": 60, "renew_seconds": 10, "handover_wait_seconds": 1800, "service_leave_seconds": 120}


def _shipped_app_commands() -> dict:
    """The app commands the package ships - what `init` writes and `upgrade-config` reads placements from."""
    path = Path(dbabrain.__file__).resolve().parent / "jobs" / "catalogue" / "app_commands.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_the_block_is_read_as_its_numbers():
    settings = rule.parse_settings(BLOCK, source="store_config.json")

    assert (settings.lease_seconds, settings.renew_seconds, settings.handover_wait_seconds,
            settings.service_leave_seconds) == (60, 10, 1800, 120)
    assert settings.own_view_seconds == 50, "a holder stops a whole renewal before the store lets the lease go"


@pytest.mark.parametrize("name", rule.FIELDS)
def test_a_field_left_out_is_refused_by_name_never_filled(name):
    block = {key: value for key, value in BLOCK.items() if key != name}

    with pytest.raises(rule.LeaseConfigInvalid, match=f"scheduler_lease.{name} is not stated") as refused:
        rule.require(rule.parse_settings(block, source="store_config.json"), source="store_config.json")
    step = "service-leave" if name == "service_leave_seconds" else "scheduler-lease"
    assert f"`upgrade-config` writes it (step {step})" in str(refused.value)


@pytest.mark.parametrize("value", [0, -5, "60", 60.0, True, None])
def test_a_lease_that_is_not_a_whole_number_of_seconds_is_refused(value):
    with pytest.raises(rule.LeaseConfigInvalid, match="lease_seconds must be a whole number"):
        rule.parse_settings({**BLOCK, "lease_seconds": value}, source="store_config.json")


def test_a_misspelled_field_is_refused_and_a_comment_key_is_not():
    with pytest.raises(rule.LeaseConfigInvalid, match="renew_second, which is no field"):
        rule.parse_settings({**BLOCK, "renew_second": 5}, source="store_config.json")

    assert rule.parse_settings({**BLOCK, "_why": "the operator's D2"}, source="store_config.json").lease_seconds == 60


def test_a_lease_shorter_than_three_renewals_is_refused():
    """Two renewals may be lost to a slow store; the third must still come before the lease ends."""
    with pytest.raises(rule.LeaseConfigInvalid, match="at least 3 times renew_seconds"):
        rule.parse_settings({**BLOCK, "lease_seconds": 29}, source="store_config.json")

    assert rule.parse_settings({**BLOCK, "lease_seconds": 30}, source="store_config.json").own_view_seconds == 20


def test_a_node_that_states_no_block_is_refused_with_the_step_that_writes_it():
    with pytest.raises(rule.LeaseNotConfigured, match="states no scheduler_lease block.*upgrade-config"):
        rule.require(None, source="data/store_config.json")


def test_a_holder_believes_its_lease_only_on_a_clock_that_does_not_step():
    settings = rule.parse_settings(BLOCK, source="x")
    view = rule.OwnView(settings)
    assert not view.holds(0.0), "a node that was never granted the lease holds nothing"

    view.granted(1000.0)   # the monotonic reading taken before the renewal was sent

    assert view.holds(1049.9)
    assert not view.holds(1050.0), "lease minus one renewal after it was SENT - the store's lease ends later"
    assert view.seconds_left(1040.0) == 10.0

    view.lost()
    assert not view.holds(1001.0)


def test_the_lease_a_child_is_started_under_travels_as_number_and_node():
    token = rule.LeaseToken(node="node-a", number=7)

    assert rule.parse_token(token.as_env()) == token
    assert rule.token_from_env({rule.ENV_VAR: "7:node-a"}) == token
    for nothing in ("", "node-a", "x:node-a", "7:", None):
        assert rule.parse_token(nothing) is None, "a process handed no lease has none - never a guessed one"
    assert rule.token_from_env({}) is None


def test_a_lease_is_dated_and_a_node_judged_on_the_stores_clock_alone():
    assert rule.expiry("2026-12-22T03:00:00Z", 60) == "2026-12-22T03:01:00Z"
    assert rule.seconds_between("2026-12-22T03:00:00Z", "2026-12-22T03:00:45Z") == 45.0
    assert rule.seconds_between("not a moment", "2026-12-22T03:00:45Z") is None

    running = {"state": "running", "seen_at": "2026-12-22T03:00:00Z"}
    assert rule.node_is_live(running, store_now="2026-12-22T03:01:00Z", lease_seconds=60)
    assert not rule.node_is_live(running, store_now="2026-12-22T03:01:01Z", lease_seconds=60)
    assert not rule.node_is_live({**running, "state": "stopped"}, store_now="2026-12-22T03:00:01Z", lease_seconds=60)
    assert not rule.node_is_live({**running, "state": "gone"}, store_now="2026-12-22T03:00:01Z", lease_seconds=60)
    assert not rule.node_is_live(None, store_now="2026-12-22T03:00:01Z", lease_seconds=60)


def test_upgrade_writes_the_block_into_a_store_config_that_states_none_and_keeps_one_that_does():
    fresh: dict = {"backend": "sqlite"}
    changes = rule.state_lease(fresh)
    assert fresh["scheduler_lease"] == {"lease_seconds": 60, "renew_seconds": 10, "handover_wait_seconds": 1800,
                                        "service_leave_seconds": 120, "held_runs_again_seconds": 900}
    assert len(changes) == 1 and changes[0]["field"] == "scheduler_lease"

    own = {"backend": "sqlite", "scheduler_lease": {"lease_seconds": 30}}   # half stated: the reader's to refuse
    assert rule.state_lease(own) == []
    assert own["scheduler_lease"] == {"lease_seconds": 30}


def test_upgrade_writes_each_shipped_commands_placement_where_the_shipped_files_have_it():
    document = {"app_commands": [
        {"app_command_id": "APP-WEBHOST", "run_mode": "sync", "max_parallel": 1, "time_window": {}, "note": ""},
        {"app_command_id": "APP-BACKUP-RESTORE", "run_mode": "sync", "max_parallel": 1, "note": ""},
        {"app_command_id": "APP-METRICS", "run_mode": "async", "max_parallel": 4, "note": ""},
    ]}

    changes = rule.state_placement(document, _shipped_app_commands())

    web, backup, metrics = document["app_commands"]
    assert (web["on_standby"], web["beside_another_node"]) == (True, False), "every node serves its own console"
    assert (backup["on_standby"], backup["beside_another_node"]) == (False, True)
    assert (metrics["on_standby"], metrics["beside_another_node"]) == (False, True)
    assert list(web) == ["app_command_id", "run_mode", "max_parallel", "on_standby", "beside_another_node",
                         "time_window", "note"]
    assert len(changes) == 6


def test_a_command_the_node_made_runs_on_the_holder_alone_and_a_stated_value_is_kept():
    document = {"app_commands": [
        {"app_command_id": "APP-MINE", "max_parallel": 1},
        {"app_command_id": "APP-METRICS", "max_parallel": 4, "on_standby": True},
    ]}

    changes = rule.state_placement(document, _shipped_app_commands())

    mine, metrics = document["app_commands"]
    assert (mine["on_standby"], mine["beside_another_node"]) == (False, False)
    assert "not a shipped command" in changes[0]["value"], "its owner is told the placement is theirs to change"
    assert metrics["on_standby"] is True, "what a record states is kept, whatever it states"
    assert metrics["beside_another_node"] is True, "the shipped value, where the record states none"
    assert rule.state_placement(document, _shipped_app_commands()) == [], "a second pass changes nothing"


def _command(**fields):
    record = {"app_command_id": "APP-X", "app_code": "APP-X", "app_name": "x", "display_name": "x",
              "log_scope": "x", "working_dir": ".", "command_text": "python -m x", "active": True,
              "node_role": "all", "sort_order": 1, "run_mode": "sync", "max_parallel": 1,
              "time_window": {"repeat_interval": 60, "retry_interval": 30, "timeout": 120}, "note": "", **fields}
    return app_schedule.parse_app_command(record, log_scope="x")[0]


def test_a_command_says_where_it_runs_in_true_or_false_and_nothing_else_counts():
    stated = _command(on_standby=True, beside_another_node=False)
    assert (stated.on_standby, stated.beside_another_node, stated.placement_unstated) == (True, False, ())

    assert _command().placement_unstated == ("on_standby", "beside_another_node")
    for not_a_flag in ("yes", 1, 0, None, "false"):
        assert _command(on_standby=not_a_flag, beside_another_node=False).placement_unstated == ("on_standby",), (
            f"{not_a_flag!r} is not true or false: the daemon refuses the record rather than read it as one")


def test_every_shipped_command_has_a_placement_and_only_the_console_runs_on_every_node():
    shipped = _shipped_app_commands()
    placement = rule.shipped_placement(shipped)
    everywhere = sorted(name for name, (on_standby, _beside) in placement.items() if on_standby)

    assert set(placement) == {record["app_command_id"] for record in shipped["app_commands"]}, (
        "every shipped record states both fields as true or false")
    assert everywhere == ["APP-WEBHOST"], (
        "a node that stands by starts the console and nothing else: no metric batch, no scan, no poll")
    assert {"APP-METRICS", "APP-REPORTS-CREATE", "APP-TELEGRAM", "APP-TELEGRAM-AI", "APP-SLA-VALIDATE",
            "APP-CONTROL", "APP-SQL_TASKS", "APP-BACKUP-RESTORE"} <= set(placement)
    # The units of these three are claimed in the store - a backup's and a SQL task's under the lease's number, a
    # metric batch's by a session lock (db.batch_claims); every other command is claimed by nothing two nodes
    # share, so the holder waits for the other node's run of it.
    assert sorted(name for name, (_on, beside) in placement.items() if beside) == [
        "APP-BACKUP-RESTORE", "APP-METRICS", "APP-SQL_TASKS"]


def test_the_placement_is_read_from_the_shipped_file_and_no_table_of_it_is_in_the_code():
    shipped = {"app_commands": [
        {"app_command_id": "APP-METRICS", "on_standby": True, "beside_another_node": True},
        {"app_command_id": "APP-HALF", "on_standby": True},                     # states one: not a placement
        {"app_command_id": "APP-WORD", "on_standby": "yes", "beside_another_node": False},
    ]}
    document = {"app_commands": [{"app_command_id": "APP-METRICS", "max_parallel": 4},
                                 {"app_command_id": "APP-WEBHOST", "max_parallel": 1}]}

    assert rule.shipped_placement(shipped) == {"APP-METRICS": (True, True)}
    rule.state_placement(document, shipped)

    metrics, web = document["app_commands"]
    assert (metrics["on_standby"], metrics["beside_another_node"]) == (True, True), "what the shipped file states"
    assert (web["on_standby"], web["beside_another_node"]) == (False, False), (
        "a command the shipped file does not hold is the node's own: nothing in the code knows the console")
    assert not hasattr(rule, "SHIPPED_PLACEMENT")
