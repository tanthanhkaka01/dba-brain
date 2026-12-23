"""The least answer a command's model holds - for a fake ``spawn`` to answer as the command would.

Every MCP tool operation's answer is held to its model before it is sent (``lib.mcp_answers``, 2.7.0.27), so a fake
that answered ``{"success": true, "data": {}}`` is refused as the half-answer it is. This builds the smallest answer
each command's reference object declares - every required field, the first value an enum allows, the least a count
may be - read off the reference, never written per command. What a real call answers is held by each operation's
own test (the live samples of ``tests/mcp/test_every_mcp_operation_answers_its_model.py``).
"""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any

from dbabrain.lib import models, response, shared_objects

ROOT = Path(__file__).resolve().parents[2]


@cache
def _entries() -> dict[str, dict[str, Any]]:
    return {entry["object"]: entry for entry in shared_objects.load(ROOT / "dbabrain" / "common" / "catalogue")}


def _value(constraint: dict[str, Any]) -> Any:
    kind = constraint.get("kind")
    if constraint.get("enum"):
        return constraint["enum"][0]
    if kind == "string":
        return "" if constraint.get("allow_empty", True) else "x"
    if kind in ("integer", "number"):
        return max(int(constraint.get("min") or 0), 0)
    if kind == "boolean":
        return False
    if kind == "array":
        return [] if constraint.get("allow_empty", True) else [_item(constraint)]
    if kind == "object":
        return sample(constraint["object"]) if constraint.get("object") else {}
    raise ValueError(f"no sample for a {kind} field")


def _item(constraint: dict[str, Any]) -> Any:
    if constraint.get("item_object"):
        return sample(constraint["item_object"])
    return _value({"kind": constraint.get("item_kind") or "string", "allow_empty": False})


def _fields(name: str) -> list[dict[str, Any]]:
    entry = _entries()[name]
    own = list(entry.get("fields") or [])
    parent = entry.get("extends")
    if not parent:
        return own
    mine = {field["field"] for field in own}
    return [field for field in _fields(parent) if field["field"] not in mine] + own


def sample(name: str) -> dict[str, Any]:
    """The least object ``name`` declares: its required fields, each the least its constraint allows; one of each
    ``one_of`` group named first."""
    entry = _entries()[name]
    fields = _fields(name)
    out = {field["field"]: _value(field.get("constraint") or {}) for field in fields if field.get("required")}
    for group in entry.get("one_of") or []:
        if not any(member in out for member in group):
            first = next(field for field in fields if field["field"] == group[0])
            out[first["field"]] = _value(first.get("constraint") or {})
    return out


def command_data(command: str) -> dict[str, Any]:
    """The least ``data`` ``command`` answers when it succeeded."""
    return sample(models.COMMAND_ANSWERS[command])


def command_answer(command: str, **data: Any) -> dict[str, Any]:
    """The envelope ``common.cli <command>`` prints when it succeeded, its ``data`` the least it declares and
    ``data`` laid over it."""
    return response.ok(command, data={**command_data(command), **data})
