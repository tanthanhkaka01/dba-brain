"""``upgrade-config`` takes ``tool_set`` out of a node's ``mcp_tools.json`` and its example, saying what each held
(step ``stated-mcp-tools``, 2.7.0.27, ORD 566).

The grouped tool set is gone (the operator, 2026-12-21: *drop that set altogether*), and a node's file that still
states ``tool_set`` is refused by name: the node serves nothing until the field is out. The refusal points here, so
this is the way back - and what the field said is written into the change, because a node that had chosen
``grouped`` now offers the 49 tools, and its operator should read that it was their choice that went, not find it
missing. The copy the run made before writing keeps the file as it was.
"""

from __future__ import annotations

import json
from pathlib import Path

from dbabrain.common import config_upgrade
from dbabrain.lib import mcp_tools as M

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = "mcp_tools.example.json"


def _shipped() -> dict:
    return json.loads((REPO / "dbabrain/mcp/catalogue" / M.FILE_NAME).read_text(encoding="utf-8"))


def _data(tmp_path: Path) -> Path:
    """A node's data folder whose file and example are the shipped one, each stating a tool_set of its own."""
    data = tmp_path / "data"
    data.mkdir()
    (data / M.FILE_NAME).write_text(json.dumps({**_shipped(), "tool_set": "grouped"}, indent=2) + "\n",
                                    encoding="utf-8")
    (data / EXAMPLE).write_text(json.dumps({**_shipped(), "tool_set": "by-object"}, indent=2) + "\n",
                                encoding="utf-8")
    return data


def _read(data: Path, name: str) -> dict:
    return json.loads((data / name).read_text(encoding="utf-8"))


def _upgrade(data: Path, **request) -> dict:
    return config_upgrade.upgrade({"data_dir": str(data), "steps": ["stated-mcp-tools"], **request})[1]


def test_a_plan_names_tool_set_in_both_files_and_writes_nothing(tmp_path):
    data = _data(tmp_path)
    before = {name: (data / name).read_bytes() for name in (M.FILE_NAME, EXAMPLE)}

    plan = _upgrade(data)

    [step] = plan["steps"]
    assert step["records_changed"] == 2 and step["conflicts"] == 0
    assert {item["file"] for item in step["files"]} == {M.FILE_NAME, EXAMPLE}
    assert all(item["written"] is False for item in step["files"])
    assert {name: (data / name).read_bytes() for name in before} == before, "a plan writes nothing"


def test_tool_set_is_taken_out_of_the_file_and_its_example_each_change_saying_what_it_held(tmp_path):
    data = _data(tmp_path)

    result = _upgrade(data, dry_run=False)

    [step] = result["steps"]
    changes = {item["file"]: item["changes"] for item in step["files"]}
    assert all(item["written"] is True for item in step["files"])
    for name, held in ((M.FILE_NAME, "'grouped'"), (EXAMPLE, "'by-object'")):
        [change] = changes[name]
        assert change["where"] == name and change["field"] == "tool_set", change
        assert change["value"].startswith(f"removed (it said {held})") and M.RETIRED_FIELDS["tool_set"] in change["value"]
        assert _read(data, name) == _shipped(), "only the field is taken out; every other value is the node's"


def test_the_file_it_writes_is_served_again_and_a_second_run_has_nothing_to_do(tmp_path):
    data = _data(tmp_path)

    _upgrade(data, dry_run=False)

    M.parse_mcp_tools(_read(data, M.FILE_NAME))
    M.parse_mcp_tools(_read(data, EXAMPLE))
    assert _upgrade(data)["steps"][0]["records_changed"] == 0


def test_the_file_as_it_was_is_kept_beside_the_node_before_it_is_written(tmp_path):
    data = _data(tmp_path)

    _upgrade(data, dry_run=False)

    [kept] = sorted((tmp_path / "runtime" / "config_upgrade").glob(f"*/{M.FILE_NAME}"))
    assert json.loads(kept.read_text(encoding="utf-8"))["tool_set"] == "grouped"
