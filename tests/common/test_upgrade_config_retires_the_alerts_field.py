"""``upgrade-config`` takes the instance field ``alerts`` out of a node's ``db_instances.json`` (step ``retired-alerts``).

The operator, 2026-12-21 (ORD 552): *remove the alerts field entirely, since it is not used, and let
disabled_metric_codes take ``*``*. ``alerts`` was the last flag of the ``active`` -> ``metrics`` -> ``reports`` ->
``alerts`` cascade, defaulting to ``reports`` and read only by a report built for one target. The estate's five
records that set it said what ``reports`` already said, so removing it changes nothing - and that is the only case the
step removes on its own. ``alerts`` off on a machine still reported did something; what replaces it
(``report_policy.disabled_metric_codes: ["*"]`` also leaves the machine out of the hourly messages) is the operator's
to choose, so it is a conflict, named, and the file is not written.
"""

from __future__ import annotations

import json
from pathlib import Path

from dbabrain.common import config_upgrade

SAYS_WHAT_REPORTS_SAYS = [
    {"server_id": "ACME-1", "active": True, "reports": {"enabled": True}, "alerts": {"enabled": True}},
    {"server_id": "ACME-2", "active": True, "reports": {"enabled": False}, "alerts": {"enabled": False}},
    {"server_id": "ACME-3", "active": True, "alerts": True},
    {"server_id": "ACME-4", "active": True},
]


def _data(tmp_path: Path, records: list[dict], *, example: list[dict] | None = None) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    (data / "db_instances.json").write_text(json.dumps({"db_instances": records}, indent=2) + "\n", encoding="utf-8")
    if example is not None:
        (data / "db_instances.example.json").write_text(json.dumps({"db_instances": example}, indent=2) + "\n",
                                                         encoding="utf-8")
    return data


def _records(data: Path, name: str = "db_instances.json") -> list[dict]:
    return json.loads((data / name).read_text(encoding="utf-8"))["db_instances"]


def _upgrade(data: Path, **request):
    return config_upgrade.upgrade({"data_dir": str(data), "steps": ["retired-alerts"], **request})[1]


def test_an_alerts_that_says_what_reports_says_is_removed_and_the_change_said(tmp_path):
    data = _data(tmp_path, SAYS_WHAT_REPORTS_SAYS, example=[dict(SAYS_WHAT_REPORTS_SAYS[0])])

    plan = _upgrade(data)
    assert plan["steps"][0]["records_changed"] == 4 and plan["conflicts"] == 0
    assert _records(data) == SAYS_WHAT_REPORTS_SAYS, "a plan writes nothing"

    result = _upgrade(data, dry_run=False)
    changes = [change for item in result["steps"][0]["files"] for change in item["changes"]]
    assert {change["field"] for change in changes} == {"alerts"}
    assert all("report_policy.disabled_metric_codes" in change["value"] for change in changes)
    assert [record.get("alerts") for record in _records(data)] == [None] * 4
    assert _records(data)[1] == {"server_id": "ACME-2", "active": True, "reports": {"enabled": False}}
    assert "alerts" not in _records(data, "db_instances.example.json")[0]
    assert _upgrade(data)["records_changed"] == 0, "a second run has nothing to do"


def test_alerts_off_on_a_machine_still_reported_is_a_conflict_and_its_file_left_alone(tmp_path):
    records = [dict(SAYS_WHAT_REPORTS_SAYS[0]),
               {"server_id": "ACME-5", "active": True, "reports": {"enabled": True}, "alerts": {"enabled": False}}]
    data = _data(tmp_path, records)
    before = (data / "db_instances.json").read_bytes()

    result = _upgrade(data, dry_run=False)

    [file] = result["steps"][0]["files"]
    assert result["conflicts"] == 1 and file["written"] is False
    assert "ACME-5" in file["conflicts"][0]["where"] and '["*"]' in file["conflicts"][0]["reason"]
    assert (data / "db_instances.json").read_bytes() == before


def test_the_file_keeps_its_own_layout(tmp_path):
    """A hand-formatted db_instances.json is written back line for line, minus the alerts lines."""
    data = tmp_path / "data"
    data.mkdir()
    text = ('{\n  "db_instances": [\n    {\n      "server_id": "ACME-1",\n      "reports": {"enabled": true},\n'
            '      "alerts": {\n        "enabled": true\n      },\n      "metrics": {"enabled": true}\n    },\n'
            '    {\n      "server_id": "ACME-2",\n      "alerts": {"enabled": true}\n    }\n  ]\n}\n')
    (data / "db_instances.json").write_text(text, encoding="utf-8")

    _upgrade(data, dry_run=False)

    assert (data / "db_instances.json").read_text(encoding="utf-8") == (
        '{\n  "db_instances": [\n    {\n      "server_id": "ACME-1",\n      "reports": {"enabled": true},\n'
        '      "metrics": {"enabled": true}\n    },\n'
        '    {\n      "server_id": "ACME-2"\n    }\n  ]\n}\n')


def test_the_step_is_one_of_upgrade_configs():
    assert "retired-alerts" in config_upgrade.STEPS
