"""`lift-example` copies one of the operator's files into the example that ships, or writes nothing.

The candidate is read by the identifier scan before it is written. That read is the whole safety of the command: the
example goes to a public repository, and nobody reads ninety records of it by eye.
"""

import json

import pytest
from conftest import whole

from dbabrain.common import example_lift, identifier_scan


@pytest.fixture
def estate(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "db_instances.json").write_text(json.dumps({"db_instances": [
        whole("db_instance", {"server_id": "ACME-10-20-30-40", "ip": "10.20.30.40", "db_type": "sqlserver"})]}),
        encoding="utf-8")
    real = identifier_scan.scan
    monkeypatch.setattr(identifier_scan, "scan", lambda request: real(request, data_dir=data))
    return data


def _lift(estate, note):
    source, dest = estate / "sql_tasks.json", estate / "sql_tasks.example.json"
    source.write_text(json.dumps({"tasks": [{"task_id": "1", "note": note}]}), encoding="utf-8")
    dest.write_text('{"tasks": []}', encoding="utf-8")
    return example_lift.lift_example(source=source, dest=dest), dest


@pytest.mark.parametrize("note", ["runs on 10.20.30.40 at night", "asks ACME-10-20-30-40"])
def test_a_real_name_in_the_source_leaves_the_example_as_it_was(estate, note):
    summary, dest = _lift(estate, note)

    assert summary["identifier_hits"] and summary["written"] is False and "Nothing written" in summary["message"]
    assert dest.read_text(encoding="utf-8") == '{"tasks": []}'
    assert not list(estate.glob("*.lift-candidate")), "the copy the scan read is not left beside the examples"


def test_a_source_that_names_nobody_becomes_the_example(estate):
    summary, dest = _lift(estate, "rebuilds the indexes at night")

    assert summary["written"] is True and json.loads(dest.read_text(encoding="utf-8"))["tasks"][0]["task_id"] == "1"
