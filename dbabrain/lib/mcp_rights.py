"""The level each MCP tool needs (2.3, item 2.3.0.1; plan ``audits/20261217_plan_mcp_users_levels_grants.md``, A1).

The operator, 2026-12-17: *MCP runs per user, with a level* - and the table they set, from the bot's own ladder: 1 to
list, 10 to read an instance, 50 for the store, files, SQL and the emergency actions, 80 for ``send-file`` and
``run-cmd``, 100 (admin) for every tool that changes a JSON file of the node. The table is data - the shipped
``dbabrain/mcp/catalogue/mcp_tool_levels.json`` - never a list in code: a tool added to the catalogue without its
level is refused here by name, so it cannot ship as "no level, so anyone".

Levels are keyed by the **by-object** tools (``lib.mcp_tools.TOOLS``), the tools an operation lives in. A call made
through another name - a former name - is read through the by-object tool that holds the operation it
runs, so a level is never escaped by calling the same thing under another name (threat T05 of the plan).

A node may state its own ``data/mcp_tool_levels.json``: it may raise a level, never lower one below the shipped value
nor leave one out, and it may not restate ``admin_level`` - a node's file is where a user below admin could otherwise
be lifted (T18).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dbabrain.lib import errors
from dbabrain.lib import mcp_tools as M

FILE_NAME = "mcp_tool_levels.json"


class ToolLevelsError(errors.ConfigError):
    """The tool-level table is missing, names a tool or an operation that is not there, or leaves one out."""


@dataclass(frozen=True)
class ToolLevels:
    """The level of every ``(tool, operation)`` of the by-object catalogue, and the admin level."""

    admin_level: int
    levels: dict[tuple[str, str], int]

    def level(self, tool: str, operation: str, *, tools: dict[str, M.Tool] | None = None) -> int:
        """The level of one operation of ``tool``. A tool by another name (a former one; the grouped
        set is gone since 2.7.0.27) is read through the by-object tool that holds the same operation; one with no home there is refused, never given a level."""
        if (tool, operation) in self.levels:
            return self.levels[(tool, operation)]
        spec = (tools or {}).get(tool)
        held = spec.operations.get(operation) if spec is not None else None
        homes = M._by_object_homes(held) if held is not None else []
        found = {self.levels[home] for home in homes if home in self.levels}
        if not found:
            raise ToolLevelsError(f"{tool} {operation!r}: no level - it is not an operation of the by-object tools.")
        # Two homes of one operation would carry one level each; the higher holds, never the lower.
        return max(found)


def _whole(value: Any, where: str, *, low: int, high: int | None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < low or (high is not None and value > high):
        span = f"{low} to {high}" if high is not None else f"{low} or more"
        raise ToolLevelsError(f"{where} must be a whole number {span}; got {value!r}.")
    return value


def parse_tool_levels(document: Any, *, tools: dict[str, M.Tool] | None = None,
                      source: str = FILE_NAME) -> ToolLevels:
    """``document`` held to the catalogue: ``admin_level``, and one level for every operation of every tool - a tool of
    one operation by a number, a tool of several by an object naming each. Every gap and every stranger is refused by
    name; nothing is given a level the table does not state."""
    tools = M.TOOLS if tools is None else tools
    if not isinstance(document, dict):
        raise ToolLevelsError(f"{source}: an object with admin_level and levels; got {type(document).__name__}.")
    unknown = sorted(set(document) - {"notes", "admin_level", "levels"})
    if unknown:
        raise ToolLevelsError(f"{source}: undeclared field(s) {', '.join(unknown)}.")
    if "admin_level" not in document:
        raise ToolLevelsError(f"{source}: admin_level is not stated - the level that runs every tool ungranted.")
    admin = _whole(document["admin_level"], f"{source}: admin_level", low=1, high=None)
    table = document.get("levels")
    if not isinstance(table, dict):
        raise ToolLevelsError(f"{source}: levels must be an object, one entry per tool.")
    strangers = sorted(set(table) - set(tools))
    if strangers:
        raise ToolLevelsError(f"{source}: levels names what is no tool: {', '.join(strangers)}.")
    missing = sorted(set(tools) - set(table))
    if missing:
        raise ToolLevelsError(f"{source}: no level for the tool(s) {', '.join(missing)}.")
    levels: dict[tuple[str, str], int] = {}
    for name, spec in tools.items():
        stated = table[name]
        values = list(spec.operations)
        if values == [""]:
            levels[(name, "")] = _whole(stated, f"{source}: levels.{name}", low=0, high=admin)
            continue
        if not isinstance(stated, dict):
            raise ToolLevelsError(f"{source}: levels.{name} holds several operations ({', '.join(values)}): "
                                  "give each its level in an object.")
        strangers = sorted(set(stated) - set(values))
        if strangers:
            raise ToolLevelsError(f"{source}: levels.{name} names what is no operation of it: {', '.join(strangers)}.")
        missing = [value for value in values if value not in stated]
        if missing:
            raise ToolLevelsError(f"{source}: levels.{name} has no level for {', '.join(missing)}.")
        for value in values:
            levels[(name, value)] = _whole(stated[value], f"{source}: levels.{name}.{value}", low=0, high=admin)
    return ToolLevels(admin_level=admin, levels=levels)


def raised_by_node(shipped: ToolLevels, document: Any, *, tools: dict[str, M.Tool] | None = None,
                   source: str = f"data/{FILE_NAME}") -> ToolLevels:
    """The node's own table over the shipped one: every level stated, none below the shipped value, ``admin_level``
    unchanged. A node raises a level; it never lowers one, drops one, or moves the admin line."""
    if not isinstance(document, dict):
        raise ToolLevelsError(f"{source}: an object with levels; got {type(document).__name__}.")
    if "admin_level" in document:
        raise ToolLevelsError(f"{source}: admin_level is the product's ({shipped.admin_level}) - a node does not "
                              "restate it.")
    node = parse_tool_levels({**document, "admin_level": shipped.admin_level}, tools=tools, source=source)
    lowered = sorted(f"{tool}{'.' + value if value else ''} ({node.levels[(tool, value)]} < {level})"
                     for (tool, value), level in shipped.levels.items() if node.levels[(tool, value)] < level)
    if lowered:
        raise ToolLevelsError(f"{source}: a node raises a level, never lowers one: {', '.join(lowered)}.")
    return node


def shipped_path() -> Path:
    """Where the MCP app ships its table (as ``lib.mcp_calls.load_catalog`` finds ``mcp_tools.json``)."""
    return Path(__file__).resolve().parents[1] / "mcp" / "catalogue" / FILE_NAME


def load_tool_levels(*, data_dir: Path) -> ToolLevels:
    """The levels a node runs on: the shipped table, raised by the node's own file where it has one."""
    from dbabrain.lib.json_io import load_json_file

    shipped = parse_tool_levels(load_json_file(shipped_path()), source=f"the shipped {FILE_NAME}")
    own = Path(data_dir) / FILE_NAME
    return raised_by_node(shipped, load_json_file(own)) if own.is_file() else shipped
