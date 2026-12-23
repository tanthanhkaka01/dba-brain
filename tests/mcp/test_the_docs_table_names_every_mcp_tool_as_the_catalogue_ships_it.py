"""The table of ``docs/16_mcp_app.md`` names every MCP tool, as this version ships it.

A person reads there what each tool does, whether it changes something, what it needs and who may call it - and decides
from it what to grant. A tool added, an operation renamed or a level raised in the code would leave the table saying the
old thing, and nothing else in the suite reads it. So each fact of the table but the sentence in words is held to where
it comes from: the catalogue (``mcp.server.catalogue_document``) and the shipped levels.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

pytest.importorskip("mcp.server")

from dbabrain.mcp import server  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "docs" / "16_mcp_app.md"
LEVELS = REPO / "dbabrain" / "mcp" / "catalogue" / "mcp_tool_levels.json"


def _said(text: str) -> dict[str, tuple]:
    """``{tool: (operations with the level each needs, reads or changes, registration, emergency)}`` of the table."""
    rows = {}
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        name = re.fullmatch(r"`([a-z-]+)`", cells[0]) if len(cells) == 7 else None
        if name is None:
            continue
        what, operations, kind, registration, emergency, lowest = cells[1:]
        assert what.endswith("."), f"{name[1]}: no sentence says what it does"
        assert name[1] not in rows, f"{name[1]} is in the table twice"
        needs = {value: int(level or lowest) for value, level in re.findall(r"`([a-z0-9-]+)`(?: \((\d+)\))?", operations)}
        rows[name[1]] = (needs or {"": int(lowest)}, kind, registration, emergency)
    return rows


def _shipped() -> dict[str, tuple]:
    levels = json.loads(LEVELS.read_text(encoding="utf-8"))["levels"]
    rows = {}
    for tool in server.catalogue_document()["tools"]:
        stated = levels[tool["name"]]
        values = [operation["value"] for operation in tool["operations"] if operation["value"]] or [""]
        rows[tool["name"]] = ({value: stated[value] if isinstance(stated, dict) else stated for value in values},
                              "reads" if tool["read_only"] else "changes", "yes" if tool["needs_key"] else "no",
                              "yes" if tool["emergency"] else "no")
    return rows


def test_the_table_is_the_catalogue():
    assert _said(DOC.read_text(encoding="utf-8")) == _shipped()


def test_the_figures_beside_it_are_the_catalogues():
    counts = server.catalogue_document()["counts"]
    text = " ".join(DOC.read_text(encoding="utf-8").replace("*", "").split())

    assert (f"A node offers {counts['tools']} tools with {counts['operations']} operations: {counts['read_only']} tools "
            f"only read, {counts['changing']} change something.") in text
    assert f"The {counts['needs_key']} need the node's registration certificate" in text
    assert f"{counts['emergency']} of them are emergency actions" in text


@pytest.mark.parametrize("was, now", [
    ("| `read-guide` |", "| `read-manual` |"),
    ("`errorlog`, `transactions` (50)", "`errorlog`, `transactions` (10)"),
    ("always rolled back. | - | changes | yes |", "always rolled back. | - | reads | yes |"),
])
def test_a_table_left_behind_is_seen(was, now):
    text = DOC.read_text(encoding="utf-8")
    assert text.count(was) == 1, was

    assert _said(text.replace(was, now)) != _shipped()
