"""Each MCP tool operation's own request, held before anything runs (2.7.0.27) - pure: no process, no file, no store.

A tool offered its command's whole request entry, narrowed by lists kept in ``lib.mcp_tools`` - what the confirmation
gate reads, what the node fills, what a field's purpose said was another command's - and a call was checked only by
the command, after the node had completed it. An agent was offered, and could send, what the code never reads:
``window`` to ``read-host facts``, ``log_number`` to ``read-object table`` (traced 2026-12-21). The operator, the same
day: *no hard-coding, a clear pydantic model in and out* - run-select first (2.7.0.25), then the other 48.

So every operation has its own entry in the reference (``mcp_tools``: its :func:`lib.mcp_tools.operation_key`), naming
the fields of its command's entry it takes (``narrows`` / ``takes``) and adding its own - the choosing field, the
server it names - rendered as a model in ``lib.models`` like every other. The request is held to it as the agent sent
it: a field it does not declare is refused by name, a value of the wrong type, a field it requires left out - at
every depth since 2.7.0.38, when the objects and lists inside a request stated their own fields: a key misspelt in a
``source`` or a ``time_window`` was carried along unread, or failed inside the command's process.
"""

from __future__ import annotations

import re
from typing import Any

from dbabrain.lib import errors, model_rules


class McpRequestRefused(errors.RequestError):
    """A request that is not its operation's: the fields that break it, by name, and the fields it takes."""


def request_object(key: str) -> str:
    """The reference object of operation ``key``'s request - a key no entry declares is a KeyError: every operation
    has one, and one without would run unchecked."""
    from dbabrain.lib import models

    return models.MCP_REQUESTS[key]


def request_fields(key: str) -> list[str]:
    """The fields operation ``key`` takes, in its entry's order."""
    return [field.alias or name for name, field in model_rules.model_of(request_object(key)).model_fields.items()]


_CLASS_NAMED = re.compile(r"Input should be a valid dictionary or instance of \w+")


def _got(value: Any) -> str:
    """A refused value as a refusal says it: an object or a list as what it is - never what it holds, which may be a
    login - and anything else as it was sent."""
    return "an object" if isinstance(value, dict) else "a list" if isinstance(value, list) else repr(value)


def findings_of(key: str, request: Any) -> list[dict[str, str]]:
    """Every way ``request`` is not operation ``key``'s, each by its path (``source.hots``, ``files.0.sha256``). A key
    an object inside it does not declare is said with those it does."""
    name = request_object(key)
    found = model_rules.problems(name, request, got=_got)
    deeper = tuple(finding["field"] for finding in found)
    said = []
    for finding in found:
        path = finding["field"]
        # A field of several forms answers once for each: where the fault is inside one of them, that is the answer,
        # and "should be a list; got an object" beside it only hides it.
        if finding["kind"] == "value" and any(other.startswith(path + ".") for other in deeper):
            continue
        # pydantic names the class that holds an object; the caller knows it as an object.
        finding = {**finding, "detail": _CLASS_NAMED.sub("Input should be an object", finding["detail"])}
        outer = path.rpartition(".")[0]
        if finding["kind"] == "unknown" and outer:
            takes = model_rules.fields_at(name, outer)
            finding = {**finding, "detail": f"{finding['detail']} - {outer} takes {', '.join(takes)}"}
        said.append(finding)
    return said


def checked(key: str, request: Any) -> dict[str, Any]:
    """``request`` as operation ``key``'s model holds it - only the fields given - or :class:`McpRequestRefused`
    naming each field that breaks it. A field's value is never echoed for a field it does not declare (a password
    sent by mistake): only its name."""
    findings = findings_of(key, request)
    if findings:
        said = "; ".join(f"{finding['field']}: {finding['detail']}" for finding in findings)
        # The entry's own line after the fields: what the operation is for, and where to go for what it is not.
        what = " ".join(str(model_rules.model_of(request_object(key)).__doc__ or "").split())
        raise McpRequestRefused(f"not a {key} request - {said}. It takes {', '.join(request_fields(key))}. "
                                f"{what} Nothing ran.".replace("  ", " "))
    return model_rules.model_of(request_object(key)).model_validate(request).as_json()


def for_its_command(filled: dict[str, Any], sent: dict[str, Any], command_entry: dict[str, Any]) -> dict[str, Any]:
    """The completed request without what only the node read: a field the agent sent (``sent``) that the command's
    own entry does not declare - the server it named, say - which the command's check would refuse by name. No request
    names a login (2.7.0.76): it is the server's default one."""
    commands = {str(field.get("field")) for field in command_entry.get("fields") or []}
    nodes = set(sent) - commands
    return {key: value for key, value in filled.items() if key not in nodes}
