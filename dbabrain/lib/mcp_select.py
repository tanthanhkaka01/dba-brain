"""run-select's own request and answer over MCP (2.7.0.25) - pure: no process, no file, no store.

The tool runs ``common.cli run-sql``, and offered run-sql's request whole: 26 fields, none required, among them what
the node fills (``connection``, ``sql_access``, ``secrets``, ``access``), what run-select never does (``commit``,
``autocommit``), what the node's inventory decides (``profile``, ``driver``, ``oracle_client_mode``), and two
spellings of one thing (``define`` / ``defines``). What was not to be sent was refused by lists in code
(``NOT_OFFERED_FIELDS``, a commit branch in ``read_only_request``), and the answer had no model at all. The operator,
2026-12-21: *no hard-coding, and a clear pydantic model in and out* - run-select first, then the other 48.

So the tool has its own objects in the reference (``mcp_tools: ["run-select"]``), rendered as models in
``lib.models`` like every other. The request, ``input_mcp_run_select``, is held to its model before anything runs: a
field it does not declare is refused by name, and the statement is ``sql_text`` or ``sql_file`` - exactly one. The
login is the server's own ``default_credential_name``, filled by the node (``request_fill``): until 2.7.0.76 the caller
could name another stored for that server, so what a grant gave was the strongest login there, not the one meant. Its answer is one of two, as its ``format`` chooses: the rows as data (``output_mcp_run_select``, json, the
default) or as text or a written workbook (``output_mcp_run_select_rendered``) - each held to its model before it is
sent, and both the tool's ``outputSchema`` (``mcp.server.build_server``).
"""

from __future__ import annotations

from typing import Any

from dbabrain.lib import errors, model_rules

#: The tool this module is.
TOOL = "run-select"
#: Its request's object. Its answers - the rows as data, or rendered - are ``lib.models.MCP_ANSWERS``'.
REQUEST_OBJECT = "input_mcp_run_select"
#: The format that writes a file - and so the only one that takes an ``output_path``.
FILE_FORMAT = "xlsx"


class RunSelectRefused(errors.RequestError):
    """A request that is not run-select's: the fields that break it, by name, and what it takes."""


def request_fields() -> list[str]:
    """The fields run-select takes, in the reference's order."""
    return [field.alias or name for name, field in model_rules.model_of(REQUEST_OBJECT).model_fields.items()]


def _refused(said: str) -> RunSelectRefused:
    return RunSelectRefused(f"not a run-select request - {said}. It takes {', '.join(request_fields())}: one SELECT, "
                            "always rolled back; a change goes through run-sql-write.")


def checked_request(request: Any) -> dict[str, Any]:
    """``request`` as run-select's model holds it - only the fields given - or :class:`RunSelectRefused` naming each
    field that breaks it: one it does not declare (``commit``, ``target``, a ``connection``), a value of the wrong
    type, ``sql_text`` and ``sql_file`` both or neither, an ``output_path`` without the format that writes one."""
    findings = model_rules.problems(REQUEST_OBJECT, request)
    if findings:
        raise _refused("; ".join(f"{finding['field']}: {finding['detail']}" for finding in findings))
    checked = model_rules.model_of(REQUEST_OBJECT).model_validate(request).as_json()
    # Checked before the statement runs: xlsx found its missing path only after the rows had been read.
    if (checked.get("format") == FILE_FORMAT) != bool(checked.get("output_path")):
        raise _refused(f"output_path: required with format {FILE_FORMAT}, and only with it")
    return checked


def answer_object(request: dict[str, Any], tool: str = TOOL) -> str:
    """The answer ``request`` chooses by its ``format``: ``tool``'s first answer (the rows as data) for json, its
    second (rendered) for any other - run-select's, or run-sql-write's (2.7.0.27)."""
    from dbabrain.lib import models

    rows, rendered = models.MCP_ANSWERS[tool]
    return rows if str(request.get("format") or "json") == "json" else rendered


def answer(envelope: dict[str, Any], request: dict[str, Any], *, tool: str = TOOL) -> dict[str, Any]:
    """run-sql's envelope as ``tool`` - run-select, or run-sql-write (2.7.0.27) - answers it: ``operation`` names the
    tool the caller called, not the command behind it, and a workbook is answered as the file it is. A succeeded
    answer is held to the model its request chose - one that is not becomes a failure naming what broke, never an
    answer sent unchecked (``lib.mcp_answers``)."""
    from dbabrain.lib import mcp_answers

    said = {**envelope, "operation": tool} if envelope.get("operation") in ("run-sql", None) else dict(envelope)
    if request.get("format") == FILE_FORMAT and "output_path" in envelope and "success" not in envelope:
        # The workbook's own report (lib.result_format) is printed in place of the envelope, so it carried no
        # `success`, and an xlsx that was written read as a call that failed.
        written = {key: envelope[key] for key in ("output_path", "bytes", "row_count", "truncated_cells", "note")
                   if key in envelope}
        said = {key: value for key, value in said.items() if key == "untrusted"}
        said.update(success=bool(envelope.get("ok", True)), operation=tool, file=written)
    if said.get("success") is not True:
        return said
    return mcp_answers.held(tool, said, chosen=answer_object(request, tool))
