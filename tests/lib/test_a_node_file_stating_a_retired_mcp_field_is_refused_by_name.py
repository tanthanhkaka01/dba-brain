"""A node's ``mcp_tools.json`` that still states ``tool_set`` is refused by name, pointing at ``upgrade-config``
(``lib.mcp_tools.RETIRED_FIELDS``, 2.7.0.27, ORD 566).

``tool_set`` chose between the 49 tools and the same operations grouped in 22. The operator, 2026-12-21: *drop that
set altogether* - one catalogue, each operation's request and answer declared once. A node upgraded with the field
still in its file states a choice that no longer exists. Read as an unknown field, the refusal would say only that
the file is wrong; ignored, the node would serve the 49 tools to an agent whose operator chose 22, and nobody would
be told. So it is named for what it is - a field this version no longer reads, and the command that takes it out -
and the node serves nothing until it is gone.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dbabrain.lib import mcp_calls
from dbabrain.lib import mcp_tools as M

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("tool_set", ["grouped", "by-object"])
def test_a_file_stating_tool_set_is_refused_naming_it_and_upgrade_config(tool_set):
    with pytest.raises(M.McpToolsError) as raised:
        M.parse_mcp_tools({**M.DEFAULTS, "tool_set": tool_set})

    said = str(raised.value)
    assert "tool_set" in said and "no longer reads" in said and "upgrade-config" in said
    assert M.RETIRED_FIELDS["tool_set"] in said, "why it is gone is said with it"
    assert "unknown field" not in said, "named as retired, not as a field nobody knows"


def test_a_node_whose_file_states_tool_set_serves_nothing_until_it_is_taken_out(tmp_path):
    shipped = json.loads((REPO / "dbabrain/mcp/catalogue" / M.FILE_NAME).read_text(encoding="utf-8"))
    (tmp_path / M.FILE_NAME).write_text(json.dumps({**shipped, "tool_set": "grouped"}), encoding="utf-8")

    with pytest.raises(M.McpToolsError, match="tool_set"):
        mcp_calls.load_catalog(data_dir=tmp_path)

    (tmp_path / M.FILE_NAME).write_text(json.dumps(shipped), encoding="utf-8")
    settings, _reference, _operations = mcp_calls.load_catalog(data_dir=tmp_path)
    assert settings.tools, "the same file without it is served"


def test_no_mcp_tools_file_this_tree_ships_states_a_retired_field():
    for path in ("dbabrain/mcp/catalogue/mcp_tools.json", "data/mcp_tools.json", "data/mcp_tools.example.json"):
        if not (REPO / path).is_file():
            continue  # the master's own file: a public checkout has only the example
        stated = json.loads((REPO / path).read_text(encoding="utf-8"))
        assert not set(stated) & set(M.RETIRED_FIELDS), path
