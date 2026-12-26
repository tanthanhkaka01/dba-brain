"""Render one result set the way the caller needs to read it.

``run-sql`` and every other JSON-request command answered in exactly one shape: a JSON object on
stdout. That is right for a program and wrong for a person — an operator holding a runbook wants a
table they can read, a ticket wants a file they can attach, and a shell pipeline wants the values
with nothing around them. Each of those was being produced by piping the JSON into something else,
which meant the formatting lived in whatever shell history happened to survive.

``xlsx`` already existed here as :mod:`dbabrain.lib.xlsx_export`, reached only from the
``sql_tasks`` app through its ``output`` config. Putting the other renderings beside it, behind one
selector, is what makes "how do I get this as a file" have a single answer instead of one per app.

The formats and what each is for:

``json``  the default, and the only one that survives being parsed by a program.
``txt``   an aligned table with a header — for a human reading a terminal.
``csv``   for a spreadsheet or another tool, without writing a file.
``xml``   for a consumer that wants structure without a JSON parser; column names become
          attributes rather than tags, because a column may be named ``1`` or ``order by`` and
          neither is a legal tag name.
``xlsx``  writes a workbook and returns where it went; the only format that produces a file.
``raw``   values only, tab-separated, no header and no wrapper — for piping into ``cut``/``awk``.

``NULL`` is deliberately distinguishable in every text format: an empty cell and a SQL NULL mean
different things, and a report that renders both as nothing has thrown away the difference. In
``csv`` that distinction follows PostgreSQL's ``COPY ... WITH CSV`` convention rather than the
literal ``NULL`` the other text formats print — an empty **unquoted** field is NULL, an empty
**quoted** field (``""``) is the empty string. Writing the word NULL there would make it
indistinguishable from a four-character string that happens to say NULL, which in a file destined
for a spreadsheet is the more likely reading.
"""

from __future__ import annotations

from dbabrain.lib import errors
from dbabrain.lib.coerce import span_text
import datetime
import decimal
import json
import re
from pathlib import Path
from typing import Any
from dbabrain.lib.paths import TOOL_ROOT  # noqa: F401 - one definition, see that module


#: Every format the CLI accepts. ``json`` first because it is the default.
RESULT_FORMATS = ("json", "txt", "csv", "xml", "xlsx", "raw")

#: What a SQL NULL renders as in the text formats. Chosen over "" so it cannot be confused with
#: an empty string, and over "None" so it does not look like a Python object leaked through.
NULL_TEXT = "NULL"

__all__ = [
    "NULL_TEXT",
    "RESULT_FORMATS",
    "ResultFormatError",
    "compact_json",
    "normalize_format",
    "render_result",
    "said_once",
    "slim_plan_envelope",
    "slim_sql_envelope",
    "write_result",
]

#: What run-sql answers about HOW it connected - the login, the driver it chose and why, the engine it found.
#: A person debugging a connection reads them; an agent reading rows pays for them on every call and every turn
#: after (measured: 62 rows were 2,195 characters as a table and 14,602 as the MCP sent them).
CONNECTION_DIAGNOSTICS = ("ok", "credential_name", "username", "target_profile", "tool", "transport", "db_version")


def slim_sql_envelope(envelope: dict[str, Any]) -> dict[str, Any]:
    """A ``run-sql`` JSON answer with what an agent reads and nothing else: the rows once, the counts, whether it
    committed, the warnings when there are any. Every other key of the envelope is kept as it is.

    The rows were there twice - ``columns``/``rows`` (the first set, for callers written before result sets) and
    ``result_sets[0]`` - so one set is kept: the top-level pair for one result set, ``result_sets`` for several.
    An answer that is not run-sql's (a failure, another command) comes back unchanged."""
    data = envelope.get("data")
    if not isinstance(data, dict) or "rows" not in data:
        return envelope
    slim = {k: v for k, v in data.items() if k not in CONNECTION_DIAGNOSTICS}
    sets = slim.get("result_sets") or []
    if len(sets) <= 1:
        slim.pop("result_sets", None)
        if not slim.get("result_sets_truncated"):
            slim.pop("result_sets_truncated", None)
    else:
        for key in ("columns", "rows", "truncated"):
            slim.pop(key, None)
    if not slim.get("warnings"):
        slim.pop("warnings", None)
    return {**envelope, "data": slim}


#: A run of text this long or longer that follows itself at once is a driver saying one thing twice.
_REPEATED = re.compile(r"(.{40,}?)\1+", re.DOTALL)


def said_once(envelope: dict[str, Any]) -> dict[str, Any]:
    """A failed answer that says its error once: ``message`` is left out when it is the ``error`` word for word,
    and a run the driver repeated back to back is kept once - pymssql prints its DB-Lib lines twice, so a SQL
    Server that could not be reached read as the same three lines two times over, and then again in ``message``.
    An answer that succeeded comes back unchanged."""
    if envelope.get("success") is not False:
        return envelope
    error = envelope.get("error")
    if not isinstance(error, str):
        return envelope
    once = _REPEATED.sub(r"\1", error)
    shaped = {key: value for key, value in envelope.items()
              if not (key == "message" and isinstance(value, str) and value in (error, once))}
    shaped["error"] = once
    return shaped


def slim_plan_envelope(envelope: dict[str, Any], *, keep_plan: bool = False) -> dict[str, Any]:
    """A ``query-plan`` answer an agent reads: the summary (cost, top operators, missing indexes) without the plan
    document itself unless ``keep_plan`` - its length said instead - and without how the connection was opened.

    Measured with an agent: each plan came back as ~35,000 characters of showplan XML beside the summary that already
    said what it showed; two of them were a fifth of the run's input. An answer that is not query-plan's comes back
    unchanged."""
    data = envelope.get("data")
    if not isinstance(data, dict) or "plan" not in data:
        return envelope
    slim = {k: v for k, v in data.items() if k not in CONNECTION_DIAGNOSTICS}
    if not keep_plan:
        slim["plan_chars"] = len(str(slim.pop("plan") or ""))
        slim["plan_note"] = 'the plan document is left out; "plan_xml": true returns it'
    return {**envelope, "data": slim}


def compact_json(value: Any) -> str:
    """JSON on one line - for an answer a program or a model reads, where indentation is only tokens."""
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))


#: Characters that draw nothing: zero width, joiners, the marks that turn a line's direction, tags, fillers, variation
#: selectors, the blank braille cell, delete and the second block of control characters, the two line ends no other line end
#: is written as, and private-use characters, which mean something in one font and nothing in the next. ``U+FE0F`` is one only
#: behind another: an ordinary emoji carries one, and a run of them carries a text. Built from numbers - written as
#: themselves, nobody could read this line.
_UNSEEN = "".join(
    f"{chr(first)}-{chr(last)}" for first, last in (
        (0x7F, 0x9F), (0xAD, 0xAD), (0x34F, 0x34F), (0x61C, 0x61C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
        (0x200B, 0x200F), (0x2028, 0x202E), (0x2060, 0x206F), (0x2800, 0x2800), (0x3164, 0x3164), (0xE000, 0xF8FF),
        (0xFE00, 0xFE0E), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFFB), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A),
        (0xE0000, 0xE0FFF), (0xF0000, 0xFFFFD), (0x100000, 0x10FFFD)))
_HIDDEN = re.compile(f"[{_UNSEEN}]|(?<=[{_UNSEEN}\uFE0F])\uFE0F")


def shown(text: str) -> str:
    """``text`` with every character that draws nothing written out, ``<U+200B>``.

    A model reads such characters and the person beside it does not: 350 of them after ``SELECT 1`` in another session's
    SQL were a whole instruction (2.9). Written out and not dropped - a DBA has to know the data holds one."""
    return _HIDDEN.sub(lambda found: f"<U+{ord(found.group(0)):04X}>", text)


class ResultFormatError(errors.RequestError):
    """An unusable format name, or a format that needs an output path and was not given one."""


def normalize_format(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    if not text:
        return "json"
    if text in {"text", "plain", "table"}:  # what an operator types when they mean txt
        return "txt"
    if text not in RESULT_FORMATS:
        raise ResultFormatError(
            f"format must be one of {', '.join(RESULT_FORMATS)}; got {raw!r}."
        )
    return text


def _cell_text(value: Any) -> str:
    if value is None:
        return NULL_TEXT
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, datetime.timedelta):
        return span_text(value)
    if isinstance(value, decimal.Decimal):
        return format(value, "f")
    if isinstance(value, (bytes, bytearray)):
        # Bytes have no faithful text rendering; say how many rather than mangle them into
        # replacement characters that look like data.
        return f"<{len(value)} bytes>"
    return str(value)


def _columns_and_rows(result: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    columns = [str(name) for name in (result.get("columns") or [])]
    rows = [list(row) for row in (result.get("rows") or [])]
    return columns, rows


def render_result(
    result: dict[str, Any],
    *,
    fmt: str = "json",
    output_path: str | Path | None = None,
    sheet_name: str = "Result",
) -> tuple[str, dict[str, Any]]:
    """Return ``(text_for_stdout, extra)`` for ``result`` in ``fmt``.

    ``extra`` carries what the caller should know that the rendering itself cannot say — where an
    ``xlsx`` landed, how many cells Excel forced us to clamp. It is empty for the text formats.
    """
    fmt = normalize_format(fmt)
    columns, rows = _columns_and_rows(result)

    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, default=str, indent=1), {}
    if fmt == "txt":
        return _render_txt(result, columns, rows), {}
    if fmt == "csv":
        return _render_csv(columns, rows), {}
    if fmt == "xml":
        return _render_xml(result, columns, rows), {}
    if fmt == "raw":
        return _render_raw(columns, rows), {}
    return _render_xlsx(result, columns, rows, output_path=output_path, sheet_name=sheet_name)


def write_result(
    result: dict[str, Any],
    *,
    fmt: str,
    path: str | Path,
    sheet_name: str = "Result",
) -> dict[str, Any]:
    """Write ``result`` to ``path`` in ``fmt`` and return what was written.

    The single entry point for "put this result set in a file", whatever the format. Callers that
    export get one call and no branch — before this, a caller had to know that ``xlsx`` writes
    itself while the text formats hand back a string, and every exporter grew the same
    ``if fmt == "xlsx"`` in a slightly different place.

    Returns ``{path, format, bytes, row_count}`` plus ``truncated_cells`` for xlsx.
    """
    fmt = normalize_format(fmt)
    if fmt == "json":
        # Allowed, and occasionally what an operator wants attached to a ticket — but it is the
        # one format render_result does not treat as a *file*, so say so rather than guess.
        text, _ = render_result(result, fmt="json")
        return _write_text(result, text, fmt=fmt, path=path)

    destination = Path(path)
    if not destination.is_absolute():
        destination = TOOL_ROOT / destination
    destination.parent.mkdir(parents=True, exist_ok=True)

    if fmt == "xlsx":
        _text, extra = render_result(
            result, fmt="xlsx", output_path=destination, sheet_name=sheet_name,
        )
        return {"path": str(destination), "format": fmt, **extra}

    text, _ = render_result(result, fmt=fmt)
    return _write_text(result, text, fmt=fmt, path=destination)


def _write_text(result: dict[str, Any], text: str, *, fmt: str, path: str | Path) -> dict[str, Any]:
    destination = Path(path)
    if not destination.is_absolute():
        destination = TOOL_ROOT / destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    # newline="" so the csv writer's own "\n" is not translated to "\r\n" on Windows — a file
    # written on the master and read on Linux would otherwise show a blank line per row.
    destination.write_text(text + "\n", encoding="utf-8", newline="")
    return {
        "path": str(destination),
        "format": fmt,
        "bytes": destination.stat().st_size,
        "row_count": len(result.get("rows") or []),
    }


def _render_txt(result: dict[str, Any], columns: list[str], rows: list[list[Any]]) -> str:
    if not columns:
        # A statement with no result set (an UPDATE, a DDL) still has something to report, and
        # printing nothing at all reads as "it did not run".
        return _no_result_set_line(result)
    text_rows = [[_cell_text(value) for value in row] for row in rows]
    widths = [len(name) for name in columns]
    for row in text_rows:
        for index, cell in enumerate(row):
            if index < len(widths):
                widths[index] = max(widths[index], len(cell))
    lines = [
        "  ".join(name.ljust(widths[index]) for index, name in enumerate(columns)),
        "  ".join("-" * width for width in widths),
    ]
    lines.extend(
        "  ".join(cell.ljust(widths[index]) if index < len(widths) else cell
                  for index, cell in enumerate(row))
        for row in text_rows
    )
    lines.append("")
    lines.append(_row_count_line(result, len(rows)))
    return "\n".join(lines)


def _render_csv(columns: list[str], rows: list[list[Any]]) -> str:
    """RFC 4180 through the stdlib writer, never hand-rolled quoting.

    ``QUOTE_STRINGS`` is what keeps NULL and the empty string apart: it quotes strings and leaves
    ``None`` as a bare empty field, which is exactly PostgreSQL's ``COPY ... WITH CSV`` output and
    what a spreadsheet reads back correctly. It also leaves numbers unquoted, so Excel treats them
    as numbers instead of text — ``QUOTE_ALL`` would have been unambiguous and unusable.

    **It is also why this package requires Python 3.12.** ``QUOTE_STRINGS`` arrived in 3.12, and
    the 3.11 stdlib cannot express the same thing: ``QUOTE_NONNUMERIC`` quotes ``None`` into the
    same ``""`` it writes for an empty string, collapsing the distinction this function exists to
    preserve. Hand-rolling the quoting to get it back is the one thing the line above refuses.
    """
    import csv
    import io

    buffer = io.StringIO()
    writer = csv.writer(buffer, quoting=csv.QUOTE_STRINGS, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_csv_value(value) for value in row])
    return buffer.getvalue().rstrip("\n")


def _csv_value(value: Any) -> Any:
    """Numbers stay numbers so they land in the spreadsheet as numbers; everything else becomes
    the same text the other formats print, and ``None`` stays ``None`` so the writer can mark it."""
    if value is None or isinstance(value, (int, float, decimal.Decimal)) and not isinstance(value, bool):
        return value
    return _cell_text(value)


def _render_xml(result: dict[str, Any], columns: list[str], rows: list[list[Any]]) -> str:
    parts = ['<?xml version="1.0" encoding="UTF-8"?>', "<result>"]
    for key in ("ok", "server_id", "database", "row_count", "truncated"):
        if key in result:
            parts.append(f"  <{key}>{_escape(_cell_text(result[key]))}</{key}>")
    parts.append("  <rows>")
    for row in rows:
        parts.append("    <row>")
        for index, value in enumerate(row):
            name = columns[index] if index < len(columns) else f"column{index + 1}"
            # The column name is an attribute, never a tag: SQL happily returns a column called
            # "1" or "count(*)", and neither can be an XML element name.
            null = ' null="true"' if value is None else ""
            body = "" if value is None else _escape(_cell_text(value))
            parts.append(f'      <value name="{_escape(name)}"{null}>{body}</value>')
        parts.append("    </row>")
    parts.append("  </rows>")
    parts.append("</result>")
    return "\n".join(parts)


def _render_raw(columns: list[str], rows: list[list[Any]]) -> str:
    # No header, no counts, no trailing summary: raw exists so `| cut -f2` works, and anything
    # extra on stdout is something the pipeline has to be taught to skip.
    return "\n".join("\t".join(_cell_text(value) for value in row) for row in rows)


def _render_xlsx(
    result: dict[str, Any], columns: list[str], rows: list[list[Any]], *,
    output_path: str | Path | None, sheet_name: str,
) -> tuple[str, dict[str, Any]]:
    if not output_path:
        raise ResultFormatError('format "xlsx" writes a file, so "output_path" is required.')
    from dbabrain.lib import xlsx_export

    path = Path(output_path)
    if not path.is_absolute():
        # Same rule as file_transfer: relative resolves against the tool root, never the
        # process's working directory, which the daemon does not let a caller predict.
        path = TOOL_ROOT / path
    written = xlsx_export.write_result_set_xlsx(
        path, columns=columns, rows=rows, sheet_name=sheet_name,
    )
    extra = {
        "output_path": str(written.path),
        "bytes": written.path.stat().st_size,
        "row_count": len(rows),
        "truncated_cells": written.truncated_cells,
    }
    payload = {"ok": bool(result.get("ok", True)), "format": "xlsx", **extra}
    if written.truncated_cells:
        # Excel discards an over-long cell and then reports the whole file as damaged, so the
        # clamp is not cosmetic and the caller has to be told it happened.
        payload["note"] = (
            f"{written.truncated_cells} cell(s) exceeded Excel's per-cell limit and were clamped."
        )
    return json.dumps(payload, ensure_ascii=False, indent=1), extra


def _row_count_line(result: dict[str, Any], rendered: int) -> str:
    count = result.get("row_count", rendered)
    line = f"({count} row{'' if count == 1 else 's'})"
    if result.get("truncated"):
        line += " — truncated at the row cap; not the whole result set."
    return line


def _no_result_set_line(result: dict[str, Any]) -> str:
    affected = result.get("affected_rows")
    if affected is not None:
        return f"(no result set; {affected} row(s) affected)"
    return "(no result set)"


def _escape(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
