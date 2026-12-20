"""A ``common.cli`` request, held to its command's model before the command reads it (rules R49).

The reference describes every request field - its kind, its range, whether it is required - and until 0.26.0
nothing held a request to it: the 0.22.0 rename of ``engine`` broke every scripted restore because the old key
arrived and nobody read it, and a wrong type surfaced three calls deep as a ``KeyError`` instead of as the
caller's mistake (``audits/20261002_audit_typed_requests_and_errors.md`` section 1).

**Since 2.2 the check is the command's strict pydantic model** (``lib.models``, rendered from the reference; plan
``audits/20261216_plan_pydantic_models_in_out.md`` P2; the operator, 2026-12-16: *no fallback of any kind*). Every
finding refuses: a value of another type (``"60"`` is not a number), out of range or not one of a closed list; a
required field absent; **a key the request does not declare**, and an older spelling of a field. Until then an
unknown key and a deprecated spelling were measured and not refused, and a blank optional field was read as not
given - three second readings of one request.

The reference read is the **packaged** one, never a node's ``data/`` copy: a ``common.cli`` command works from its
request alone (rules R09), and the packaged copy is part of the code, identical on every node.
"""

from __future__ import annotations

import re
from typing import Any

from dbabrain.lib import model_rules, shared_objects
from dbabrain.lib.paths import PACKAGED_CATALOGUE

#: The reference, read once per process - for a caller that passes its own entries' commands.
_REFERENCE: list[dict[str, Any]] | None = None


def reference() -> list[dict[str, Any]]:
    """The packaged reference - the copy that ships with the code (rules R09)."""
    global _REFERENCE
    if _REFERENCE is None:
        _REFERENCE = shared_objects.load(PACKAGED_CATALOGUE)
    return _REFERENCE


def input_entry(command: str, entries: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The ``input`` entry describing ``command``'s request, or ``None`` for a command without one.

    Every command has exactly one (``tests/lib/test_every_json_the_tool_reads_or_writes_is_described.py``),
    so ``None`` means a name this build does not route - the dispatcher answers that itself.
    """
    for entry in entries if entries is not None else reference():
        if entry.get("kind") == "input" and command in (entry.get("commands") or []):
            return entry
    return None


def request_object(command: str, entries: list[dict[str, Any]] | None = None) -> str:
    """The name of ``command``'s request object, ``""`` for a command without one."""
    if entries is None:
        from dbabrain.lib import models

        return models.COMMAND_REQUESTS.get(command, "")
    entry = input_entry(command, entries)
    return str(entry["object"]) if entry else ""


def check(command: str, request: Any, *,
          entries: list[dict[str, Any]] | None = None) -> list[dict[str, str]]:
    """Every finding for ``request`` against ``command``'s request model; ``[]`` when it has none.

    ``entries``: a reference of the caller's own (a test's), rendered into models the way the packaged one is."""
    name = request_object(command, entries)
    if not name:
        return []
    return model_rules.problems(name, request, where="request", reference=entries)


#: A parenthesis that opens on one of the project's own marks - a work item (``1.518``), an ORD, a rule (``R09``,
#: ``rules R09``), a plan's decision (``D12``, ``G2.10``) - and whatever follows it inside: the history of a field,
#: written for the people who keep the reference. A caller reads what the field is.
INTERNAL_MARK = re.compile(
    r"\s*\((?:rules\s+)?(?:\d\.\d{3}\b|ORD\s*\d+|R\d{2}\b|G\d+(?:\.\d+)+|D\d{1,2}\b)[^()]*\)")


def readable(text: str) -> str:
    """``text`` without the project's own marks in parentheses (ORD 526, 2026-12-12): a refusal over MCP read
    *"required (1.518; 600 was the code's)"* - a number from a work sheet and a default that no longer exists."""
    return INTERNAL_MARK.sub("", str(text or ""))


def refusal(findings: list[dict[str, str]]) -> str:
    """The refusal sentence for ``findings`` - every one refuses - or ``""`` when there is none."""
    if not findings:
        return ""
    return "The request does not match its reference: " + "; ".join(
        f"{f['where']}.{f['field']}: {readable(f['detail'])}" for f in findings)
