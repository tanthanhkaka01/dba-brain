"""The one response shape every `common` CLI command returns.

`common` is a library whose callers are programs: the dbabrain daemon, another app, a shell script,
a Telegram action. None of them should have to learn a different result shape per command, and
none of them should ever have to read stderr or an exit code to find out what happened - the exit
code says "did the process run", the response says "did the work succeed".

So every command prints exactly this, on stdout, whether it worked or not::

    {"success": true,
     "operation": "restore-full",
     "message": "Restored SALESDB_STG to 2026-08-07 01:40:00.",
     "error": null,
     "error_kind": null,
     "data": {...},
     "metrics": {"duration_ms": 41230, ...}}

The seven keys are always present, even when empty. A caller writing ``result["data"]`` must not
have to guard for a key that some commands omit - an absent key and an empty one are the same
fact, and making them look different is how callers grow branches nobody tests.

* ``success`` - the work, not the process. ``false`` with a filled ``error`` is a normal outcome.
* ``operation`` - which command answered. Kept in the body so a stored or forwarded response is
  still self-describing after it has been separated from the command line that produced it.
* ``message`` - one line for a human. This is what a Telegram message or a log line quotes.
* ``error`` - ``null`` on success; the reason on failure, in the words the operator needs.
* ``error_kind`` - ``null`` on success; on failure what *kind* of failure it was - one of
  ``lib.errors.KINDS`` (``request``, ``not_configured``, ``refused``, ``unreachable``, ``failed``,
  ``config``, ``internal``) - so a caller decides by the kind and never by matching the sentence,
  which is written for a person and changes (2026-10-02).
* ``data`` - the result proper. Shape is per command and documented there.
* ``metrics`` - numbers about the run: durations, counts, bytes. Separate from ``data`` because
  the caller charts these and rarely charts the result.

Secrets never appear in any of them; redact before building the response, not after.
"""

from __future__ import annotations

import json
from typing import Any

from dbabrain.lib import errors


def ok(
    operation: str,
    *,
    message: str = "",
    data: Any = None,
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A successful response. ``data`` defaults to an empty object, never to a missing key."""
    return {
        "success": True,
        "operation": str(operation),
        "message": str(message),
        "error": None,
        "error_kind": None,
        "data": {} if data is None else data,
        "metrics": dict(metrics or {}),
    }


def fail(
    operation: str,
    error: str,
    *,
    message: str = "",
    data: Any = None,
    metrics: dict[str, Any] | None = None,
    kind: str = errors.KIND_FAILED,
) -> dict[str, Any]:
    """A failed response. Still a response - the caller reads it the same way it reads success.

    ``kind`` defaults to ``failed`` - the work was attempted and did not succeed, which is what most
    explicit failures are; the request reader passes ``request`` and ``common.cli``'s catch-all the
    exception's own kind (``lib.errors.kind_of``). An unknown kind is recorded as ``internal``
    rather than passed on: a caller that branches on the kind must only ever see the listed ones.
    """
    text = str(error)
    return {
        "success": False,
        "operation": str(operation),
        # Defaulting the human line to the error saves every caller a `or` when it renders one.
        "message": str(message) if message else text,
        "error": text,
        "error_kind": kind if kind in errors.KINDS else errors.KIND_INTERNAL,
        "data": {} if data is None else data,
        "metrics": dict(metrics or {}),
    }


def exit_code(response: dict[str, Any]) -> int:
    """0 when the work succeeded, 1 when it did not.

    The exit code is a summary *of the response*, never a second opinion: a shell caller that only
    checks ``$?`` and a program that parses the JSON must never reach different conclusions.
    """
    return 0 if response.get("success") else 1


def emit(result: dict[str, Any]) -> int:
    """Print a response and return the exit code that matches it.

    Two lines, and they were written out five times — once in each ``common/cli_*.py`` facade —
    because two lines never look worth sharing. They are: the exit code is a *summary of the
    response*, never a second opinion, and a copy is where the two start disagreeing. The one
    place that must never drift is the place a shell caller checking ``$?`` and a program parsing
    the JSON both depend on.

    **Indented, because a person reads this too.** Four Telegram emergency commands render the
    raw stdout into a chat reply (``success_text: "{stdout}"``), and a ``host-restart`` gate report
    on one line is unreadable on a phone — which is what compact output did to them the moment the
    gate commands moved onto this function. Every consumer parses the whole stream with
    ``json.loads``, so the whitespace costs nothing; ``indent=1`` is what those commands and
    ``cli_catalog`` already printed before they shared this one.
    """
    result = held_to_its_answer(result)
    print(json.dumps(result, ensure_ascii=False, default=str, indent=1))
    return exit_code(result)


def one_line(result: dict[str, Any]) -> str:
    """The response :func:`emit` prints, as one line - for a command's standing form (2.7.0.34).

    A process that stays answers many requests on one pipe, and the line is what tells one answer
    from the next. The same response, held to the same answer model: only the whitespace differs,
    and no reader of an envelope reads whitespace.
    """
    return json.dumps(held_to_its_answer(result), ensure_ascii=False, default=str)


def held_to_its_answer(result: dict[str, Any]) -> dict[str, Any]:
    """``result``, or - when its ``data`` breaks the answer object its command declares - the failure of that command.

    Since 2.2 (plan ``audits/20261216_plan_pydantic_models_in_out.md`` P2; the operator, 2026-12-16: *every output a
    model, no fallback*): a successful answer is printed only as its command's strict model (``lib.models``). One
    that breaks it - a count where a list is declared, an undeclared key - is a defect of the command, answered as
    ``internal`` with every field named, never handed to a caller that would read it. A failure's ``data`` is what
    the command got to, and is not held to the answer of a success.
    """
    if not result.get("success"):
        return result
    operation = str(result.get("operation") or "")
    from dbabrain.lib import models

    name = models.COMMAND_ANSWERS.get(operation)
    if not name:
        return result
    from dbabrain.lib import model_rules

    found = model_rules.problems(name, result.get("data"), where=f"{operation} answer")
    if not found:
        return result
    return fail(operation, f"{operation}'s answer does not match {name}: " + "; ".join(
        f"{finding['field']}: {finding['detail']}" for finding in found), kind=errors.KIND_INTERNAL)
