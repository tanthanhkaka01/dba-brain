r"""A SQL task whose input is produced by a Python script.

Some data does not start in a database. An HTTP API, a vendor export, a device that speaks only
its own protocol — the rows exist, and the only thing standing between them and a table is a
program. Until this existed the answer was a script outside dbabrain that opened its own connection,
held its own copy of the credential, and was scheduled by something else; which is the shape this
whole tool exists to replace.

So a task gains a second axis. ``script_type`` goes on saying what the SQL half is —
``single | array | folder``, unchanged — and **``input_type`` says where the rows come from**:

.. code-block:: json

    {
      "script_type": "single",
      "script_path": "assets/tasks/sqlserver/031_load_attendance.sql",
      "input_type": "python",
      "input": {
        "script": "assets/tasks/python/get_attendance.py",
        "args": ["--fromdate", "{fromdate}", "--todate", "{todate}"],
        "rows_path": "data",
        "parameter": "payload",
        "batch_rows": 2000
      },
      "parameters": [
        {"name": "payload",  "type": "nvarchar(max)"},
        {"name": "fromdate", "type": "date"},
        {"name": "todate",   "type": "date"}
      ]
    }

The two are deliberately separate. Folding "runs a python script" into ``script_type`` makes every
combination of the two a new word, and the first thing it forced was a python task pretending to be
an ``array`` — a spelling that is right about the files and silent about the part that matters.

The task then runs that program, reads **one JSON document from its stdout**, and hands the rows to
its own SQL as a bound parameter, in batches, through the same executor and the same credential as
every other SQL task. The SQL author writes ordinary T-SQL against ``@payload`` and does whatever
they want with it — ``OPENJSON`` into a staging table and ``MERGE`` is the obvious shape, and
nothing here knows or cares which.

**The contract is one document on stdout, not a file.** A file would need a path both sides agree
on, cleanup nobody does, and a decision about what happens when the previous run's file is still
there. stdout has none of that, and it is what a program that prints JSON already does. Progress
and diagnostics go to **stderr**, which is captured into the run row and never parsed.

Three things this refuses, each because the quiet version is worse:

* **A non-zero exit is a failure**, unless the command lists that code in
  ``input.accept_exit_codes``. A fetcher that gives up on half its pages and still prints what it
  got is not obviously wrong — it is a decision, and the config has to make it out loud, or a
  partial load looks exactly like a complete one.
* **stdout that is not one JSON object is a failure**, and the message shows the first bytes. A
  script with a stray ``print()`` in it produces a document that is *almost* JSON, and "expecting
  value: line 1 column 1" says nothing about the ``Traceback`` sitting above it.
* **The rows must be a list.** ``input.rows_path`` names where they are; if that path holds an
  object or a string the task stops rather than sending one row that is the whole document.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

# The placeholder vocabulary lives in `lib` because `common` validates it and this module fills it
# (2026-09-19). The input block's shape and its reading joined it in 0.24.0, with the rest of the
# SQL task configuration (lib/sql_task_catalog.py): reading configuration is lib's. What stays here
# is running the script.
from dbabrain.lib.task_input import (  # noqa: F401 - re-exported for this module's callers
    DEFAULT_BATCH_ROWS, DEFAULT_FETCH_TIMEOUT_SECONDS, TARGET_PLACEHOLDERS, PythonSource,
    PythonSourceError, parse)


#: How much of the script's stderr is kept in the run row. Enough to hold a traceback and the last
#: few progress lines, not enough to turn a chatty script into a megabyte per run.
STDERR_TAIL_CHARS = 4000

#: How much of an unparsable stdout is quoted back. The useful part of "this is not JSON" is
#: whatever the program printed instead, and that is nearly always at the top.
STDOUT_HEAD_CHARS = 600


@dataclass(frozen=True)
class PythonResult:
    """What the script produced, and enough about the run to explain it afterwards."""

    rows: list[Any]
    exit_code: int
    duration_ms: int
    stdout_bytes: int
    stderr_tail: str
    #: Every top-level key of the document except the rows, so a script that reports its own
    #: ``status``/``total``/``errors`` has them on the run row rather than only in its stderr.
    envelope: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        return {
            "rows": len(self.rows), "exit_code": self.exit_code,
            "duration_ms": self.duration_ms, "stdout_bytes": self.stdout_bytes,
            "envelope": self.envelope,
        }


#: Never handed to an `input` script. One that reaches the database itself is given its target's
#: connection on stdin instead (`input.target_connection`) - one login, not the key to all of them.
#: The broker's socket (2.0.0) is withheld for the same reason: it opens every secret in the store.
_WITHHELD_FROM_FETCHERS = ("DBABRAIN_SECRET_KEY", "DBABRAIN_KEY_BASE64", "SQLCMDPASSWORD",
                           "DBABRAIN_SECRET_SOCKET")


def resolve_script(script_path: str, *, tool_root: Path) -> Path:
    """The script, as an absolute path under the tool root.

    Refused if it escapes the root: ``input.script`` is configuration, and configuration that can
    name any file on the machine is configuration that can run any file on the machine.
    """
    candidate = Path(script_path)
    resolved = (candidate if candidate.is_absolute() else tool_root / candidate).resolve()
    root = Path(tool_root).resolve()
    if root not in resolved.parents and resolved != root:
        raise PythonSourceError(
            f"input.script {script_path} resolves outside the tool root ({resolved}). A task's "
            "script lives with the task, under assets/tasks/python/.")
    if not resolved.is_file():
        raise PythonSourceError(f"input.script not found: {resolved}")
    return resolved


def substitute(args: tuple[str, ...], values: dict[str, Any]) -> list[str]:
    """``{name}`` in an argument becomes that parameter's value.

    So one command can be scheduled for its default window and re-run for a named date range from
    Telegram, without a second entry. An unknown name is refused rather than left in place: a
    script handed a literal ``{fromdate}`` fails somewhere far from the config that caused it.
    The runner adds the reserved ``{target_*}`` names (:data:`TARGET_PLACEHOLDERS`) to ``values``.
    """
    out: list[str] = []
    for arg in args:
        text = str(arg)
        for start in range(len(text)):
            if text[start] != "{":
                continue
            end = text.find("}", start)
            if end < 0:
                continue
            name = text[start + 1:end]
            if name and name not in values:
                raise PythonSourceError(
                    f"input.args references {{{name}}}, which this command does not declare as a "
                    f"parameter. Declared: {sorted(values) or 'none'}.")
        out.append(text.format(**{key: "" if value is None else value
                                  for key, value in values.items()}))
    return out


def run(source: PythonSource, *, tool_root: Path,
        parameter_values: dict[str, Any] | None = None,
        target: dict[str, str] | None = None,
        connection: dict[str, Any] | None = None,
        source_connection: dict[str, Any] | None = None,
        host_connection: dict[str, Any] | None = None,
        sql_secrets: dict[str, str] | None = None) -> PythonResult:
    """Run the script and return its rows. Raises :class:`PythonSourceError` with the reason.

    ``target`` fills the reserved ``{target_server_id}`` / ``{target_database}`` placeholders from
    the sql_targets entry the task runs on. A task parameter of the same name wins.

    ``connection`` is the target's connection as the runner resolved it - login included. It is
    written to the script's stdin as ``{"connection": ...}`` when the command says
    ``input.target_connection: true``, and goes nowhere otherwise: never an argument (``ps`` shows
    those) and never the environment (every process the script starts inherits that).

    ``source_connection`` is the same for the second server ``input.source_connection`` names, written
    beside it as ``{"source_connection": ...}``.

    ``sql_secrets`` go with ``connection`` when the target is reached through a bridge (an 8i host):
    the secrets its ``connection.sql_access`` names - the bridge's signing secret - so the program can
    state a whole ``run-sql`` request (rules R09). Only those secrets, never the store.

    ``host_connection`` is the target host's login, the ``access`` block ``run-cmd`` takes, written
    as ``{"host_connection": ...}`` when the command says ``input.host_connection: true``.
    """
    import time

    script = resolve_script(source.script_path, tool_root=tool_root)
    args = substitute(source.args, {**(target or {}), **dict(parameter_values or {})})

    environment = dict(os.environ)
    # The fetcher is an HTTP client or vendor code: it never needs the passphrase that decrypts
    # every credential in the estate, which the daemon put in this process's environment
    # (review 0.25.0, F4.2). A program that does its database work itself asks for its target's
    # connection instead (`input.target_connection`), and gets it on stdin below.
    for name in _WITHHELD_FROM_FETCHERS:
        environment.pop(name, None)
    # An empty stdin unless the connection goes there: a script that reads stdin gets end-of-file
    # at once, not whatever the daemon's own stdin happens to be on that host.
    handed: dict[str, Any] = {}
    if source.target_connection:
        if not connection:
            raise PythonSourceError(
                f"{script.name} asks for its target's connection (input.target_connection) and "
                "the runner has none to give it, so it did not run.")
        handed["connection"] = connection
        if sql_secrets:
            handed["sql_secrets"] = sql_secrets
    if source.source_connection is not None:
        if not source_connection:
            raise PythonSourceError(
                f"{script.name} reads from {source.source_connection.server_id} "
                "(input.source_connection) and the runner has no connection to give it, so it did "
                "not run.")
        handed["source_connection"] = source_connection
    if source.host_connection:
        if not host_connection:
            raise PythonSourceError(
                f"{script.name} asks for its target host's login (input.host_connection) and the "
                "runner has none to give it, so it did not run.")
        handed["host_connection"] = host_connection
    stdin_text = json.dumps(handed, ensure_ascii=False, default=str) if handed else ""
    # Pinned for the same reason `transport.common_cli.spawn` pins it, and this end matters more: the
    # script prints JSON with `ensure_ascii=False`, so a Vietnamese name reaches stdout as UTF-8
    # bytes. Left to `locale.getpreferredencoding()` the child would encode cp1252 on this
    # estate's Windows hosts and die on the first accented character - under the daemon, and never
    # from the console somebody tests it in, because those two have different code pages.
    environment["PYTHONIOENCODING"] = "utf-8"

    started = time.monotonic()
    try:
        completed = subprocess.run(
            [sys.executable, str(script), *args], input=stdin_text,
            cwd=str(tool_root), env=environment, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=source.timeout_seconds,
        )
    except subprocess.TimeoutExpired as exc:
        raise PythonSourceError(
            f"{script.name} did not finish within input.timeout_seconds "
            f"({source.timeout_seconds}s) and was killed, so this task ran no SQL of its own. "
            f"Whatever the program did before it was killed stands.") \
            from exc
    except OSError as exc:
        raise PythonSourceError(f"{script.name} could not run: {exc}") from exc
    duration_ms = int((time.monotonic() - started) * 1000)

    stderr_tail = (completed.stderr or "")[-STDERR_TAIL_CHARS:]
    if completed.returncode not in source.accept_exit_codes:
        raise PythonSourceError(
            f"{script.name} exited {completed.returncode}; accepted (input.accept_exit_codes): "
            f"{list(source.accept_exit_codes)}. This task ran no SQL of its own; whatever the "
            f"program did before it exited stands. "
            f"stderr tail: {stderr_tail or '(empty)'}")

    document = _load_document(completed.stdout or "", script_name=script.name)
    rows = _rows_at(document, source.rows_path, script_name=script.name)
    envelope = {key: value for key, value in document.items()
                if key != source.rows_path.split(".", 1)[0]}

    return PythonResult(
        rows=rows, exit_code=completed.returncode, duration_ms=duration_ms,
        stdout_bytes=len(completed.stdout or ""), stderr_tail=stderr_tail, envelope=envelope,
    )


def _load_document(stdout: str, *, script_name: str) -> dict[str, Any]:
    text = stdout.strip()
    if not text:
        raise PythonSourceError(
            f"{script_name} printed nothing to stdout. A python task's contract is one JSON "
            "object on stdout; progress and diagnostics belong on stderr.")
    try:
        document = json.loads(text)
    except ValueError as exc:
        raise PythonSourceError(
            f"{script_name} did not print JSON to stdout ({exc}). First {STDOUT_HEAD_CHARS} "
            f"characters were: {text[:STDOUT_HEAD_CHARS]!r}") from exc
    if not isinstance(document, dict):
        raise PythonSourceError(
            f"{script_name} printed a {type(document).__name__}, not a JSON object. The rows live "
            "under a named key so the document can also carry status, totals and errors.")
    return document


def _rows_at(document: dict[str, Any], rows_path: str, *, script_name: str) -> list[Any]:
    node: Any = document
    for part in rows_path.split("."):
        if not isinstance(node, dict) or part not in node:
            raise PythonSourceError(
                f"{script_name} printed no {rows_path!r} in its output. Top-level keys: "
                f"{sorted(document)}. Set input.rows_path to where the row array is.")
        node = node[part]
    if not isinstance(node, list):
        raise PythonSourceError(
            f"{script_name} has {rows_path!r} as a {type(node).__name__}, not a list. The task "
            "would otherwise send the whole document as one row.")
    return node


def batches(rows: list[Any], batch_rows: int, payload_format: str = "json") -> list[str]:
    """The rows as JSON arrays (or XML documents) of at most ``batch_rows`` each — **always at least one**.

    An empty pull still runs the SQL once, with ``[]`` (``<rows />``). The alternative is a task that
    silently does nothing on a quiet day, and the SQL is then the only place that can say "nothing to
    load" — which is also where a caller would put anything else the run must do regardless.
    """
    chunks = [rows[start:start + batch_rows] for start in range(0, len(rows), batch_rows)] or [[]]
    if payload_format == "xml":
        return [xml_rows(chunk) for chunk in chunks]
    return [json.dumps(chunk, ensure_ascii=False, default=str) for chunk in chunks]


#: An XML attribute name: what a row's keys must be to become one.
_XML_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")
#: What XML 1.0 cannot carry at all, escaped or not; SQL Server refuses the whole document.
_XML_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def xml_rows(rows: list[Any]) -> str:
    """``<rows><row key="value" .../></rows>``: one element per row, one attribute per key.

    For a SQL Server older than 2016, which has no ``OPENJSON`` but reads this with
    ``@x.nodes('/rows/row')`` and ``r.value('@key', 'nvarchar(255)')``. A ``None`` leaves the
    attribute out, so ``value()`` reads NULL - the same as a JSON null through ``OPENJSON``.

    A key that cannot be an attribute name, or a character XML cannot carry, is refused with the row
    named: changing either to fit would load a value that is not the source's.
    """
    root = ElementTree.Element("rows")
    for number, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise PythonSourceError(
                f"row {number} is a {type(row).__name__}, not an object: an xml payload makes one "
                "attribute per key.")
        attributes: dict[str, str] = {}
        for key, value in row.items():
            if not _XML_NAME.match(str(key)):
                raise PythonSourceError(
                    f"row {number} has the key {key!r}, which cannot be an XML attribute name. Alias "
                    "the column in the program's query, or use payload_format json.")
            if value is None:
                continue
            text = value if isinstance(value, str) else (
                json.dumps(value) if isinstance(value, bool) else str(value))
            bad = _XML_ILLEGAL.search(text)
            if bad:
                raise PythonSourceError(
                    f"row {number}, {key}: holds the character U+{ord(bad.group()):04X}, which XML "
                    "cannot carry, so SQL Server would refuse the batch. Clean it at the source.")
            attributes[str(key)] = text
        ElementTree.SubElement(root, "row", attributes)
    return ElementTree.tostring(root, encoding="unicode")
