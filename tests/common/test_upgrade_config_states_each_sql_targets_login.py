"""``upgrade-config`` writes on each SQL target the login it ran with (step ``stated-sql-target-login``, 2.7.0.28).

The operator, 2026-12-21: *no fallback in dbabrain*. A ``sql_targets`` entry that named no ``credential_name`` ran with
its instance's ``default_credential_name`` - a login nobody chose for the task, which changed under it when the
instance's default did. The runner now reads the target's own login and nothing else, so a node upgraded without this
step would stop every target that leaned on its instance. The step writes that login on the target, once, where it is
read and can be changed; what it cannot know - which instance a two-instance server's target meant, or a login its
instance never named - is a conflict, named, and the file is not written.
"""

from __future__ import annotations

import json
from pathlib import Path

from conftest import whole

from dbabrain.common import config_upgrade

INSTANCE = whole("db_instance", {"server_id": "ACME-192-0-2-248", "ip": "192.0.2.248", "db_type": "sqlserver",
                                 "service_name": "GLOBEX", "instance_name": "SQLEXPRESS",
                                 "default_credential_name": "sqlserver_globex_dba"})


def _target(target_no: int, **fields) -> dict:
    record = whole("sql_target", {"sql_id": 17, "target_no": target_no, "server_id": "ACME-192-0-2-248",
                                  "db_type": "sqlserver", **fields})
    if fields.get("credential_name") is None:
        record.pop("credential_name", None)
    return record


def _data(tmp_path: Path, instances: list[dict], targets: list[dict]) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    (data / "db_instances.json").write_text(json.dumps({"db_instances": instances}, indent=2) + "\n", encoding="utf-8")
    (data / "sql_targets.json").write_text(json.dumps({"sql_targets": targets}, indent=2) + "\n", encoding="utf-8")
    return data


def _targets(data: Path) -> list[dict]:
    return json.loads((data / "sql_targets.json").read_text(encoding="utf-8"))["sql_targets"]


def _upgrade(data: Path, **request):
    return config_upgrade.upgrade({"data_dir": str(data), "steps": ["stated-sql-target-login"], **request})[1]


def test_a_target_that_named_no_login_is_given_the_one_it_ran_with(tmp_path):
    data = _data(tmp_path, [INSTANCE], [_target(1), _target(2, credential_name="sqlserver_chosen")])

    plan = _upgrade(data)
    assert plan["steps"][0]["records_changed"] == 1 and plan["conflicts"] == 0
    assert "credential_name" not in _targets(data)[0], "a plan writes nothing"

    result = _upgrade(data, dry_run=False)
    changes = [change for item in result["steps"][0]["files"] for change in item["changes"]]
    assert [change["where"] for change in changes] == ["sql_targets sql_id=17 target_no=1"]
    assert [target["credential_name"] for target in _targets(data)] == ["sqlserver_globex_dba", "sqlserver_chosen"]
    assert _upgrade(data)["records_changed"] == 0, "a second run has nothing to do"


def test_a_server_of_two_instances_is_a_conflict_and_nothing_is_written(tmp_path):
    second = whole("db_instance", {**INSTANCE, "service_name": "TEST", "instance_name": "SQLTEST",
                                   "default_credential_name": "sqlserver_test_dba"})
    data = _data(tmp_path, [INSTANCE, second], [_target(1), _target(2, service_name="GLOBEX",
                                                                       instance_name="SQLEXPRESS")])
    before = (data / "sql_targets.json").read_bytes()

    result = _upgrade(data, dry_run=False)

    conflicts = [text for item in result["steps"][0]["files"] for text in item["conflicts"]]
    assert len(conflicts) == 1 and "target_no=1" in conflicts[0] and "more than one" in conflicts[0]
    assert (data / "sql_targets.json").read_bytes() == before, "a file with a conflict is not written"
