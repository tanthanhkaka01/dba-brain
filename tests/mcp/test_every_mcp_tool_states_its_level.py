"""Every MCP tool states the level it needs, in data - and no call escapes it under another name.

2.3 (item 2.3.0.1; the operator, 2026-12-17): a relayed MCP call runs as its user, and a user below admin runs only a
tool their level reaches. The levels are a shipped table (``dbabrain/mcp/catalogue/mcp_tool_levels.json``), set by the
operator from the bot's ladder. What makes the table safe is that it is complete: a tool added to the catalogue
without a level must fail here, by name, rather than ship as "no level, so anyone". A node may raise a level in its
own copy, never lower one, drop one or move the admin line - that file is where a user could otherwise be lifted.
A former name reaches the same operation, so it is read through the tool that holds it.
"""

from __future__ import annotations

import copy
import json

import pytest

from dbabrain.lib import mcp_rights as R
from dbabrain.lib import mcp_tools as M


@pytest.fixture(scope="module")
def shipped_document():
    return json.loads(R.shipped_path().read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def shipped(shipped_document):
    return R.parse_tool_levels(shipped_document)


def test_every_tool_and_operation_has_one_level(shipped):
    expected = {(tool, value) for tool, spec in M.TOOLS.items() for value in spec.operations}
    assert set(shipped.levels) == expected
    assert shipped.admin_level == 100
    assert all(0 <= level <= shipped.admin_level for level in shipped.levels.values())


def test_the_levels_are_the_ones_the_operator_set(shipped):
    # The operator's reading of 2026-12-17: send-file and run-cmd at 80, a JSON-changing tool at admin, the store at 50.
    assert shipped.level("run-cmd", "") == 80
    assert shipped.level("send-file", "file") == 80
    assert shipped.level("read-store", "query") == 50
    assert shipped.level("read-config-reference", "") == 100
    assert shipped.level("manage-metric", "switch") == 100
    assert shipped.level("list-targets", "") == 1
    assert shipped.level("read-instance", "status") == 10
    assert shipped.level("read-instance", "transactions") == 50


def test_a_script_of_the_engines_own_client_needs_what_a_command_on_the_host_needs(shipped):
    """`!!` in sqlcmd, `\\!` in psql and mysql and `HOST` in sqlplus start a command of the host: at level 50 whoever might
    run a script on a server had a shell there, which is `run-cmd`."""
    assert shipped.level("run-sql-script", "") == shipped.level("run-cmd", "")
    assert shipped.level("run-select", "") == shipped.level("run-sql-write", "") == 50


def test_a_tool_without_a_level_is_named(shipped_document):
    document = copy.deepcopy(shipped_document)
    del document["levels"]["run-cmd"]
    with pytest.raises(R.ToolLevelsError, match="no level for the tool.*run-cmd"):
        R.parse_tool_levels(document)


def test_an_operation_without_a_level_is_named(shipped_document):
    document = copy.deepcopy(shipped_document)
    del document["levels"]["read-instance"]["transactions"]
    with pytest.raises(R.ToolLevelsError, match="read-instance has no level for transactions"):
        R.parse_tool_levels(document)


def test_a_level_for_what_is_no_tool_or_operation_is_refused(shipped_document):
    document = copy.deepcopy(shipped_document)
    document["levels"]["run-anything"] = 1
    with pytest.raises(R.ToolLevelsError, match="no tool: run-anything"):
        R.parse_tool_levels(document)
    document = copy.deepcopy(shipped_document)
    document["levels"]["read-host"]["shell"] = 1
    with pytest.raises(R.ToolLevelsError, match="no operation of it: shell"):
        R.parse_tool_levels(document)


@pytest.mark.parametrize("bad", ["50", -1, 101, 1.5, True, None])
def test_a_level_that_is_not_a_whole_number_within_the_ladder_is_refused(shipped_document, bad):
    document = copy.deepcopy(shipped_document)
    document["levels"]["run-select"] = bad
    with pytest.raises(R.ToolLevelsError, match="run-select must be a whole number 0 to 100"):
        R.parse_tool_levels(document)


def test_the_admin_level_must_be_stated(shipped_document):
    document = copy.deepcopy(shipped_document)
    del document["admin_level"]
    with pytest.raises(R.ToolLevelsError, match="admin_level is not stated"):
        R.parse_tool_levels(document)


def test_a_node_may_raise_a_level(shipped, shipped_document):
    node = copy.deepcopy(shipped_document)
    del node["admin_level"]
    node["levels"]["list-targets"] = 50
    assert R.raised_by_node(shipped, node).level("list-targets", "") == 50


def test_a_node_cannot_lower_a_level(shipped, shipped_document):
    node = copy.deepcopy(shipped_document)
    del node["admin_level"]
    node["levels"]["run-cmd"] = 10
    with pytest.raises(R.ToolLevelsError, match="never lowers one: run-cmd \\(10 < 80\\)"):
        R.raised_by_node(shipped, node)


def test_a_node_states_what_it_raises_and_the_shipped_table_is_the_rest(shipped):
    """The file had to restate every tool: a version that brought one found it a tool short, and refused each MCP call."""
    node = R.raised_by_node(shipped, {"levels": {"run-sql-write": 80, "read-instance": {"errorlog": 50}}})

    raised = {("run-sql-write", ""): 80, ("read-instance", "errorlog"): 50}
    assert {key: node.levels[key] for key in raised} == raised
    assert {key: level for key, level in node.levels.items() if key not in raised} \
        == {key: level for key, level in shipped.levels.items() if key not in raised}


@pytest.mark.parametrize("levels, said", [
    ({"run-cmnd": 100}, "no tool: run-cmnd"),
    ({"read-instance": {"errorlogs": 50}}, "no operation of it: errorlogs"),
    ({"read-instance": 50}, "read-instance holds several operations"),
    ({"run-sql-write": {"commit": 80}}, "run-sql-write must be a whole number"),
    ({"read-instance": {"transactions": 10}}, r"never lowers one: read-instance.transactions \(10 < 50\)"),
    ([], "levels must be an object"),
])
def test_what_a_node_misspells_or_lowers_is_refused_by_name(shipped, levels, said):
    with pytest.raises(R.ToolLevelsError, match=said):
        R.raised_by_node(shipped, {"levels": levels})


def test_a_node_cannot_restate_the_admin_level(shipped, shipped_document):
    node = copy.deepcopy(shipped_document)
    node["admin_level"] = 50
    with pytest.raises(R.ToolLevelsError, match="admin_level is the product's"):
        R.raised_by_node(shipped, node)


def test_a_node_without_its_own_table_runs_on_the_shipped_one(tmp_path, shipped):
    assert R.load_tool_levels(data_dir=tmp_path) == shipped


def test_an_operation_with_no_home_has_no_level(shipped):
    lone = {"made-up": M.Tool("", {"": M.Operation("made-up-command")})}
    with pytest.raises(R.ToolLevelsError, match="no level"):
        shipped.level("made-up", "", tools=lone)
