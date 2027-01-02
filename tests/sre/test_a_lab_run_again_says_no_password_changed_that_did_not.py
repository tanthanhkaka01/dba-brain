"""A lab playbook run a second time with another password does not end well with the old one still in the database.

R5-05: every step that sets a password was skipped once the lab was there, so whoever changed ``sre_config.json`` and ran it again was told
that it had succeeded. Where the playbook can set it, it does so at every run; where it creates an engine once, it signs in with the
stated password first and stops when that is refused.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

import dbabrain.sre

PLAYBOOKS = Path(dbabrain.sre.__file__).parent / "automation" / "ansible" / "playbooks"


def _tasks(playbook):
    plays = yaml.safe_load((PLAYBOOKS / f"{playbook}.yml").read_text(encoding="utf-8"))
    return [[task for task in play["tasks"]] for play in plays]


@pytest.mark.parametrize("playbook, sign_in, password, there", [
    ("mysql-cluster", "Sign in with the stated cluster admin password where the cluster is already there", "mysql_cluster_admin_password",
     "mysql_cluster_bootstrap_marker.stat.exists"),
    ("oracle-dg-primary", "Sign in with the stated SYSTEM password where the database is already there", "oracle_system_password", "primary_db_marker.stat.exists"),
    ("oracle-rac-db", "Sign in with the stated SYS password where the database is already there", "oracle_sys_password",
     "rac_db_marker.stat.exists and not oracle_db_force_recreate")])
def test_an_engine_that_is_there_is_signed_in_to_with_the_stated_password_or_the_run_stops(playbook, sign_in, password, there):
    [tasks] = [tasks for tasks in _tasks(playbook) if any(task["name"] == sign_in for task in tasks)]
    at = next(n for n, task in enumerate(tasks) if task["name"] == sign_in)
    asked, refused = tasks[at], tasks[at + 1]
    assert password in asked["ansible.builtin.shell"]["stdin"] and password not in asked["ansible.builtin.shell"]["cmd"], "on stdin, never in the command"
    assert asked["no_log"] is True and asked["when"] == refused["when"] == there
    assert asked["register"] in refused["ansible.builtin.assert"]["that"] and password in refused["ansible.builtin.assert"]["fail_msg"]
    assert at < next(n for n, task in enumerate(tasks) if "marker" in task["name"] and ("Write" in task["name"] or "Create" in task["name"])) \
        if any("Write" in task["name"] and "marker" in task["name"] for task in tasks) else True


def test_grafana_is_given_the_password_at_every_run():
    [tasks] = _tasks("observability")
    [task] = [task for task in tasks if task["name"] == "Give the Grafana admin the stated password"]
    assert "when" not in task and task["no_log"] is True
    assert "--password-from-stdin" in task["ansible.builtin.shell"]["cmd"] and "password }}" not in task["ansible.builtin.shell"]["cmd"]
