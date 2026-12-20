"""What a scheduled SQL task's **input** may say — the reserved placeholder names.

The mirror of :mod:`dbabrain.lib.task_output`, which names what a task does with its result set. This
names the one part of its *input* that neither the task nor the operator chooses: the placeholders
the runner fills from the ``sql_targets`` entry it is running for.

**Why it is here and not in either caller.** Two places need it and neither may import the other:
``common.sql_task_admin`` validates ``input.args`` while registering a command, and
``sql_tasks.python_source`` substitutes the values while running one. ``common`` is the API layer and
does not import an app (ORD 13); an app does not import ``common`` either — it invokes its CLI. So
the constant was spelled out twice, with a comment in ``common`` explaining that it had to be, and
``tests/tree/test_no_duplicate_definitions.py`` found the two copies on 2026-09-19. The layer rule was
right and the conclusion was wrong: a value both layers need is exactly what ``lib`` is for, and
both of them may import it.

The cost of two copies is not theoretical. Adding a third placeholder to the runner without adding
it here would make ``sql-command-add`` refuse an ``input.args`` the runner can fill perfectly well,
and the refusal would name the argument rather than the list it was checked against.
"""

from __future__ import annotations

from dbabrain.lib import errors
from dataclasses import dataclass
from typing import Any

#: The names ``input.args`` may use **without declaring them as parameters**: the runner adds them to
#: the substitution values from the target it is running for — its ``server_id`` and
#: ``database_name``, as configured. A script that must reach the target itself takes them from here,
#: which is what lets one command run on every tier it has a target for.
TARGET_PLACEHOLDERS: tuple[str, ...] = ("target_server_id", "target_database")

__all__ = ["TARGET_PLACEHOLDERS", "DEFAULT_BATCH_ROWS", "DEFAULT_FETCH_TIMEOUT_SECONDS", "PythonSource",
           "PythonSourceError", "SourceRef", "PAYLOAD_FORMATS", "parse"]


#: How many rows go into one execution of the SQL. Not one big parameter: the estate's first user
#: of this pulls ten days of attendance scans - tens of thousands of rows, megabytes of JSON - and
#: an ``nvarchar(max)`` that size is a parameter the driver, the network and ``OPENJSON`` each get
#: to be slow about at once. Batching also bounds what a failure costs: the run stops on batch 7
#: of 30 having committed 6, and the log says so.
DEFAULT_BATCH_ROWS = 2000

#: A fetch is allowed longer than a query. The default here is the one the estate's first script
#: needs for ten days across two companies at its own concurrency; a task that needs more says so.
#:
#: Named for the fetch rather than `DEFAULT_TIMEOUT_SECONDS`, which `common/schema_copy.py` already
#: uses for its own unrelated deadline. The two share a number and nothing else, and one name over
#: two rules is how the second gets found by whoever is debugging why the first did not apply.
DEFAULT_FETCH_TIMEOUT_SECONDS = 900

#: How a batch is written into its parameter. ``json`` is read with ``OPENJSON``, which SQL Server
#: has only from 2016; ``xml`` is ``<rows><row col="value" .../></rows>``, read with ``nodes()`` /
#: ``value()`` on any version - the first source-fed task writes to a SQL Server 2008 R2.
PAYLOAD_FORMATS = ("json", "xml")


class PythonSourceError(errors.DbaBrainError, RuntimeError):
    """The task's Python step produced no rows, so the task's SQL never ran.

    It says nothing about what the *program* did. A fetch has written nothing; a program that
    does its own work - a stored procedure per row, say - may have done most of it before it
    failed, and dbabrain cannot see that from here. The messages below are careful about the
    difference: a person reading that nothing reached the database stops looking.
    """

    kind = errors.KIND_CONFIG


@dataclass(frozen=True)
class SourceRef:
    """A second server a task's program reads from, named the way a target is - never a password.

    The runner resolves it like a target: the instance from ``db_instances.json``, the login by
    ``credential_name`` from ``users.json``, the password by that login's ``password_ref`` from
    the secret store. Switching the login is then one edit in ``users.json``, and nothing in the
    task or the program changes.
    """

    server_id: str
    db_type: str
    credential_name: str
    instance_name: str = ""
    service_name: str = ""

    def as_dict(self) -> dict[str, str]:
        return {key: value for key, value in (
            ("server_id", self.server_id), ("db_type", self.db_type),
            ("credential_name", self.credential_name), ("instance_name", self.instance_name),
            ("service_name", self.service_name)) if value}


@dataclass(frozen=True)
class PythonSource:
    """The ``input`` block of an ``input_type: "python"`` command."""

    script_path: str
    args: tuple[str, ...] = ()
    #: Dot path to the row array inside the document, e.g. ``data`` or ``result.items``.
    rows_path: str = "data"
    #: The SQL parameter each batch is bound to. It must also appear in ``parameters`` with a type
    #: — ``nvarchar(max)`` — because that is what writes the ``DECLARE`` the script reads.
    parameter: str = "payload"
    batch_rows: int = DEFAULT_BATCH_ROWS
    timeout_seconds: int = DEFAULT_FETCH_TIMEOUT_SECONDS
    accept_exit_codes: tuple[int, ...] = (0,)
    #: Write the target's connection - the one login this run uses, as the runner resolved it - to
    #: the script's stdin as ``{"connection": {...}}``. For a program that does the task's database
    #: work itself: 0.26.0 withholds the passphrase from every script (review 0.25.0, F4.2), so such
    #: a program could no longer decrypt a login, and SQLSERVER-030 failed every run on the worker
    #: with "No decryption key provided" (2026-10-05). Handing it the passphrase would undo F4.2
    #: for every credential in the estate; handing it the one connection it needs does not.
    target_connection: bool = False
    #: A second server the program reads from, resolved by the runner and written to its stdin as
    #: ``{"source_connection": {...}}`` beside ``connection``. For a program whose rows live in
    #: another database: the attendance fetchers read an open API and a device, and needed no login,
    #: but an asset system on MariaDB does, and a fetcher has no way to open the secret store (F4.2).
    source_connection: SourceRef | None = None
    #: ``json`` (default) or ``xml`` - see :data:`PAYLOAD_FORMATS`.
    payload_format: str = "json"
    #: Write the target's **host** login - its ``cmd_access`` with the password resolved, the
    #: ``access`` block ``common.cli run-cmd`` takes - to the program's stdin as
    #: ``{"host_connection": {...}}``. For a program whose work is partly on the database's host:
    #: the Oracle 8i idle-session task KILLs a session over SQL and then ``orakill``s its thread over
    #: WMI (2.2.0), and a program has no way to open the secret store (F4.2).
    host_connection: bool = False
    #: The program's rows are the run's **first result set** - in the output file and the stored
    #: result - and are not bound to the SQL, which then runs once, as written. For a program that
    #: does the work itself and reports what it did, row by row; its SQL reads what the work left.
    rows_as_result: bool = False


def parse_source_ref(raw: Any, *, command_name: str) -> SourceRef | None:
    """Read ``input.source_connection``, or say what is missing. ``None`` when absent."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise PythonSourceError(
            f"SQL command {command_name} input.source_connection must be an object: "
            '{"server_id": ..., "db_type": ..., "credential_name": ...}.')
    named = {key: str(raw.get(key) or "").strip()
             for key in ("server_id", "db_type", "credential_name", "instance_name", "service_name")}
    unknown = sorted(set(raw) - set(named))
    if unknown:
        # A password here would be the copy of a credential this exists to avoid.
        raise PythonSourceError(
            f"SQL command {command_name} input.source_connection does not take {unknown}: the "
            "source is named by server_id, db_type and credential_name, and its login comes from "
            "users.json and the secret store.")
    missing = [key for key in ("server_id", "db_type", "credential_name") if not named[key]]
    if missing:
        raise PythonSourceError(
            f"SQL command {command_name} input.source_connection is missing {', '.join(missing)}.")
    return SourceRef(**{**named, "db_type": named["db_type"].lower()})


def parse(block: dict[str, Any], *, command_name: str) -> PythonSource:
    """Read one ``input`` block (``input_type: "python"``), or say what is missing.

    The keys are unprefixed because the block already says what it is: ``input.script``, not
    ``python_path``. A prefix here would be doing the naming that ``input_type`` does properly.
    """
    script_path = str(block.get("script") or block.get("path") or "").strip()
    if not script_path:
        raise PythonSourceError(
            f"SQL command {command_name} input_type=python requires input.script - the program "
            "whose stdout is this task's input, e.g. assets/tasks/python/fetch_x.py.")

    raw_args = block.get("args") or []
    if not isinstance(raw_args, list):
        raise PythonSourceError(
            f"SQL command {command_name} input.args must be an array of strings.")

    raw_codes = block.get("accept_exit_codes")
    if raw_codes is None:
        accept = (0,)
    elif isinstance(raw_codes, list) and all(isinstance(code, int) for code in raw_codes):
        accept = tuple(raw_codes) or (0,)
    else:
        raise PythonSourceError(
            f"SQL command {command_name} input.accept_exit_codes must be an array of integers, "
            "e.g. [0, 1] for a fetcher that exits 1 when some pages failed but still prints what "
            "it got. Listing a code is a decision that a partial load is acceptable.")

    batch_rows = int(block.get("batch_rows") or DEFAULT_BATCH_ROWS)
    if batch_rows < 1:
        raise PythonSourceError(
            f"SQL command {command_name} input.batch_rows must be at least 1.")

    # A boolean or nothing: "yes" or 1 read as true would hand out a login on a spelling.
    target_connection = _flag(block, "target_connection", command_name=command_name, meaning=(
        "true writes the target's connection to the script's stdin - only for a program that "
        "reaches the database itself."))
    host_connection = _flag(block, "host_connection", command_name=command_name, meaning=(
        "true writes the target host's login (its cmd_access) to the script's stdin - only for a "
        "program that runs commands on the database's host."))
    rows_as_result = _flag(block, "rows_as_result", command_name=command_name, meaning=(
        "true makes the program's rows the run's first result set instead of binding them to the SQL."))

    payload_format = str(block.get("payload_format") or "json").strip().lower()
    if payload_format not in PAYLOAD_FORMATS:
        raise PythonSourceError(
            f"SQL command {command_name} input.payload_format must be one of {list(PAYLOAD_FORMATS)}, "
            f"got {payload_format!r}. xml is for a SQL Server older than 2016, which has no OPENJSON.")

    return PythonSource(
        script_path=script_path,
        args=tuple(str(value) for value in raw_args),
        rows_path=str(block.get("rows_path") or "data").strip(),
        parameter=str(block.get("parameter") or "payload").strip(),
        batch_rows=batch_rows,
        timeout_seconds=int(block.get("timeout_seconds") or DEFAULT_FETCH_TIMEOUT_SECONDS),
        accept_exit_codes=accept,
        target_connection=target_connection,
        source_connection=parse_source_ref(block.get("source_connection"), command_name=command_name),
        payload_format=payload_format,
        host_connection=host_connection,
        rows_as_result=rows_as_result,
    )


def _flag(block: dict[str, Any], name: str, *, command_name: str, meaning: str) -> bool:
    """``input.<name>``: true, false or absent (false). Anything else is refused, not read."""
    value = block.get(name)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise PythonSourceError(
            f"SQL command {command_name} input.{name} must be true or false, got {value!r}. {meaning}")
    return value
