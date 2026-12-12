"""A metric definition is switched on or off in one call, in every copy that is in step (2.1, G-16).

Switching INSTANCE_CLOCK back on was the same hand edit in three files - the node's
``data/metric_definitions.json``, the example beside it, and the catalogue the package ships - and a missed
one brings the old flag back at the next install. ``metrics.cli definition-active`` writes the node's file
always, and the other two only where they agree with it before the call: a copy that already differed is
named, never overwritten, and the shipped catalogue is never written inside an installed package.
"""

from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
import pytest

from dbabrain.metrics import definition_active as D

def _catalogue(flags):
    return {"schema_version": 2, "notes": "é - kept as written",
            "metrics": [{"metric_code": code, "db_type": "sqlserver", "active": flag} for code, flag in flags.items()]}


@pytest.fixture
def tree(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    shipped = tmp_path / "pkg" / "catalogue" / D.DEFINITIONS_FILE
    shipped.parent.mkdir(parents=True)
    for path in (data / D.DEFINITIONS_FILE, data / D.EXAMPLE_FILE, shipped):
        D._write(path, _catalogue({"INSTANCE_CLOCK": False, "CPU": True}))
    return data, shipped


def _flag(path, code="INSTANCE_CLOCK"):
    return next(m["active"] for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]
                if m["metric_code"] == code)


def test_the_three_copies_in_step_are_switched_together(tree):
    data, shipped = tree
    answer = D.set_definitions_active({"metric_codes": ["INSTANCE_CLOCK"], "active": True},
                                      data_dir=data, catalogue=shipped)
    assert answer["changed"] == ["INSTANCE_CLOCK"] and answer["in_step"] == ["node", "example", "catalogue"]
    assert all(_flag(p) for p in (data / D.DEFINITIONS_FILE, data / D.EXAMPLE_FILE, shipped))
    assert _flag(shipped, "CPU") is True and answer["left"] == []


def test_a_copy_that_already_differed_is_named_and_left(tree):
    data, shipped = tree
    D._write(shipped, _catalogue({"INSTANCE_CLOCK": True, "CPU": True}))
    answer = D.set_definitions_active({"metric_codes": ["INSTANCE_CLOCK"], "active": False},
                                      data_dir=data, catalogue=shipped)
    assert answer["changed"] == [] and answer["files_written"] == []
    assert [item["copy"] for item in answer["left"]] == ["catalogue"] and _flag(shipped) is True


def test_the_file_keeps_its_formatting_apart_from_the_flag(tree):
    data, shipped = tree
    node = data / D.DEFINITIONS_FILE
    before = node.read_text(encoding="utf-8").splitlines()
    D.set_definitions_active({"metric_codes": ["INSTANCE_CLOCK"], "active": True}, data_dir=data, catalogue=shipped)
    after = node.read_text(encoding="utf-8").splitlines()
    assert len(before) == len(after) and sum(a != b for a, b in zip(before, after)) == 1
    assert "é - kept as written" in node.read_text(encoding="utf-8")


def test_the_shipped_catalogue_is_never_written_inside_an_installed_package(tree, monkeypatch):
    data, shipped = tree
    monkeypatch.setattr(D, "is_installed_package_root", lambda path: True)
    answer = D.set_definitions_active({"metric_codes": ["INSTANCE_CLOCK"], "active": True},
                                      data_dir=data, catalogue=shipped)
    assert answer["in_step"] == ["node", "example"] and _flag(shipped) is False


@pytest.mark.parametrize("request_, match", [
    ({"metric_codes": ["INSTANCE_CLOCK"]}, "active is required"),
    ({"metric_codes": [], "active": True}, "metric_codes is required"),
    ({"metric_codes": ["NO_SUCH"], "active": True}, "no definition named"),
    ({"metric_codes": ["CPU"], "active": True, "scope": "all"}, "unknown field"),
])
def test_a_request_without_its_facts_writes_nothing(tree, request_, match):
    data, shipped = tree
    before = (data / D.DEFINITIONS_FILE).read_bytes()
    with pytest.raises(D.DefinitionActiveError, match=match):
        D.set_definitions_active(request_, data_dir=data, catalogue=shipped)
    assert (data / D.DEFINITIONS_FILE).read_bytes() == before


def test_the_command_answers_in_the_envelope(tree, monkeypatch):
    from dbabrain.metrics import cli

    data, shipped = tree
    monkeypatch.setattr(D, "resolve_data_dir", lambda: data)
    monkeypatch.setattr(D, "SHIPPED_CATALOGUE", shipped)
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main(["definition-active", json.dumps({"metric_codes": ["INSTANCE_CLOCK"], "active": True})])
    answer = json.loads(out.getvalue())
    assert code == 0 and answer["success"] and "switched on: INSTANCE_CLOCK" in answer["message"]

