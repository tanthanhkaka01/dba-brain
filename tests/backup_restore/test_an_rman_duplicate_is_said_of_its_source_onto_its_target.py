"""An RMAN duplicate is said as a duplicate of its source's database onto its target's (2.5.0, 2.2.0.10).

Read with the operator on 2026-12-17: *RMAN DUPLICATE of FREE from /opt/db_ops/backup/DRILL_NOW*. FREE
is the target's SID - the database the duplicate replaces - and ``restore_by_id`` wrote it as what was duplicated;
the database copied was another server's SALESDB. A reader took the drill for a copy of the lab container onto itself.

Now the plan carries, beside the step's request, what is duplicated and onto what: the source's server_id and SID
(as its ``db_instances.json`` record states it, the rule the target's SID is read by) and the target's. A source
whose record states no SID is said so - never named by another field, never by the target's SID.
"""

from __future__ import annotations

from types import SimpleNamespace

from conftest import target_instance

from dbabrain.backup_restore import restore_by_id
from dbabrain.lib import data_sources

TAIL = " from /stage (level 0, incrementals and archived logs as RMAN picks them)"


def _plan(monkeypatch, *source_records):
    target_instance(monkeypatch, container_name="c", instance_name="FREE")
    monkeypatch.setattr(data_sources, "load_db_instances", lambda data_dir=None: list(source_records))
    job = SimpleNamespace(restore_timeout_seconds=7200, verify_timeout_seconds=300, checkdb_timeout_seconds=3600,
                          checkdb_jobs=1, restore_id="R", server_id="RAC01",
                          target_server_id="TGT", target_backup_dir="/stage", target_visible_dir="", backup_dir="/o",
                          env={}, env_secrets={}, overwrite_existing=True)
    return restore_by_id._plan_oracle(job, {}, point_in_time="", data_dir=None,
                                      host={"runtime": "docker", "host": "h", "container": "c"})


def test_the_source_and_the_target_are_named_as_they_are(monkeypatch):
    steps = _plan(monkeypatch, {"server_id": "RAC01", "db_type": "oracle", "instance_name": "pridb1"})

    assert restore_by_id.step_said(steps[0]) == "RMAN DUPLICATE of pridb1 on RAC01 onto FREE on TGT" + TAIL


def test_the_targets_sid_is_never_named_as_what_is_duplicated(monkeypatch):
    said = restore_by_id.step_said(_plan(monkeypatch, {"server_id": "RAC01", "instance_name": "pridb1"})[0])

    assert "of FREE" not in said and said.index("pridb1") < said.index("FREE")


def test_the_words_ride_beside_the_request_never_in_it(monkeypatch):
    from dbabrain.lib import request_check

    step = _plan(monkeypatch, {"server_id": "RAC01", "instance_name": "pridb1"})[0]

    assert "duplicated" not in step["request"]
    assert request_check.refusal(request_check.check(step["op"], step["request"])) == ""


def test_a_source_whose_sid_no_record_states_is_said_so(monkeypatch):
    unlisted = restore_by_id.step_said(_plan(monkeypatch)[0])
    unstated = restore_by_id.step_said(_plan(monkeypatch, {"server_id": "RAC01", "db_type": "oracle"})[0])

    assert unlisted == "RMAN DUPLICATE of RAC01 (not in db_instances.json) onto FREE on TGT" + TAIL
    assert unstated == ("RMAN DUPLICATE of RAC01 (its db_instances.json record states no instance_name) "
                        "onto FREE on TGT" + TAIL)


def test_a_step_planned_without_its_source_names_only_what_it_lands_on():
    said = restore_by_id.step_said({"op": "restore-full", "request": {"mode": "duplicate", "oracle_sid": "FREE",
                                                                      "backup_location": "/stage"}})

    assert said == "RMAN DUPLICATE onto FREE" + TAIL
