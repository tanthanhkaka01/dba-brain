"""Each MCP tool operation's own answers, held before they are sent (2.7.0.27) - pure: no process, no file, no store.

A command held its answer's ``data`` to its model before it printed (R49); what the MCP layer then sent around it -
``untrusted``, ``warning``, the slimmed rows of run-sql and query-plan, the restore entry's own shapes, read-store's -
had no model, and only run-select stated an ``outputSchema`` (2.7.0.25). The operator, 2026-12-21: *a clear pydantic
model in and out* for every tool.

So every operation has its answers in the reference (``mcp_tools``: its :func:`lib.mcp_tools.operation_key`) - a
command's the envelope every answer carries (``output_mcp_answer``) with the command's own ``operation`` and ``data``
- rendered as models in ``lib.models``. An answer that succeeded is held to them; one that is not theirs is never sent
as a success: it becomes a failure saying the operation ran, so a caller never runs a change twice believing it did
not happen. A tool's answers are its ``outputSchema`` (``mcp.server.build_server``).
"""

from __future__ import annotations

from typing import Any

from dbabrain.lib import model_rules


def answer_objects(key: str) -> tuple[str, ...]:
    """The reference objects operation ``key`` answers with - a key no entry declares is a KeyError: every operation
    has its answers, and one without would be sent unchecked."""
    from dbabrain.lib import models

    return models.MCP_ANSWERS[key]


def tool_answers(tool: str, tools: dict[str, Any]) -> tuple[str, ...]:
    """Every answer object of ``tool``'s operations, once each, in its operations' order - its ``outputSchema``."""
    from dbabrain.lib import mcp_tools as M

    names: list[str] = []
    for value in tools[tool].operations:
        names += [name for name in answer_objects(M.operation_key(tool, value, tools)) if name not in names]
    return tuple(names)


def succeeded(answer: Any) -> bool:
    """An answer that says it did what it was asked - a command's ``success: true``; read-store's rows or tables,
    which carry no ``success`` (only a refusal or a failure says false)."""
    return isinstance(answer, dict) and answer.get("success") is not False


def holds(names: tuple[str, ...], answer: Any) -> bool:
    """``answer`` is one of ``names``."""
    return any(not model_rules.problems(name, answer) for name in names)


def held(key: str, answer: dict[str, Any], *, chosen: str = "") -> dict[str, Any]:
    """``answer`` as operation ``key`` sends it: unchanged when it failed or is one of its answers (``chosen``: the
    one its request chose, run-select's ``format``) - else a failure naming what broke, never an answer sent
    unchecked."""
    if not succeeded(answer):
        return answer
    names = (chosen,) if chosen else answer_objects(key)
    if holds(names, answer):
        return answer
    findings = model_rules.problems(names[0], answer)
    return {"success": False, "operation": answer.get("operation") or key, "error_kind": "error",
            "error": f"{key} ran, and its answer is not one {key} answers - "
                     + "; ".join(f"{finding['field']}: {finding['detail']}" for finding in findings)
                     + ". The node's reference and its code disagree: tell the node's admin."}
