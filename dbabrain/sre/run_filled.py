"""``run-filled`` - one ``common.cli`` command, its login and policy filled from this node's inventory.

A ``common.cli`` command works from its request alone (rules R09): ``host-restart`` wants the host's
``access`` object, ``shrink-log`` the ``connection``, both the ``rules`` of ``emergency_operations.json``.
The MCP fills them from a ``server_id`` (``lib.data_sources.request_fill``); a terminal had no door that
did, so a session once wrote a script of its own - import ``fill_request``, pipe the result into
``common.cli`` - to restart a SQL Server host after its Windows updates. A script the work needed is a
missing command; this is it.

**Nothing is decided here.** The request goes to the command as it was written, with only what
``request_fill`` adds for its ``target`` / ``server_id``; the command's own gate (``confirm``,
``assume_yes``, ``reason``, a typed yes at the terminal) is the gate, exactly as over the MCP.
Two commands are refused and pointed at their own door, because those doors ask the question the
bare command does not: ``run-cmd`` (``run-cmd-adhoc``) and ``run-sql`` (``sql_tasks run-sql-adhoc``).

``--dry-run`` prints the filled request, every password masked: which login a ``server_id`` resolves
to, and nothing runs.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable

from dbabrain.lib import errors, response
from dbabrain.lib.cmd_access import SECRET_FIELDS
from dbabrain.lib.json_io import read_json_request_answered
from dbabrain.transport import common_cli

COMMAND = "run-filled"

#: Commands with a door of their own that asks what the bare command does not.
OWN_DOOR = {
    "run-cmd": "sre run-cmd-adhoc (one typed yes for every shell command)",
    "run-sql": "sql_tasks run-sql-adhoc (rolled back unless the request commits)",
    "authorize": "the command it authorizes",
}

USAGE = (
    'run-filled <command> {"target": "<server_id>", ...}\n'
    "\n"
    "  command   a common.cli command this node fills a request for (host-restart, host-service,\n"
    "            host-facts, shrink-log, kill-spid, start-job, list-jobs, sqlserver-precheck ...)\n"
    "  request   that command's own request, with target / server_id in place of the login:\n"
    "            inline, @file or - (on Windows use @file). Its confirm / assume_yes / reason are\n"
    "            the command's own gate, passed as written.\n"
)


def fillable() -> tuple[str, ...]:
    """The commands this door runs: every one ``request_fill`` fills, less those with their own door."""
    from dbabrain.lib.data_sources import request_fill

    return tuple(sorted(name for name in request_fill.FILLS if name not in OWN_DOOR))


def filled(command: str, request: dict[str, Any], *, data_dir: Path) -> dict[str, Any]:
    """``request`` with what ``command`` needs stated; refused for a command this door does not run."""
    from dbabrain.lib.data_sources import request_fill

    if command in OWN_DOOR:
        raise errors.InvalidRequest(f"{COMMAND}: {command} has its own door - use {OWN_DOOR[command]}.")
    if command not in request_fill.FILLS:
        raise errors.InvalidRequest(
            f"{COMMAND}: this node fills no request for '{command}'. It runs: {', '.join(fillable())}.")
    if not (request.get("target") or request.get("server_id")):
        raise errors.InvalidRequest(f"{COMMAND}: the request names no target / server_id to fill from.")
    try:
        return request_fill.fill_request(command, request, data_dir=data_dir)
    except request_fill.RequestFillError as exc:
        raise errors.NotConfigured(f"{COMMAND} {command}: {exc}") from exc


def masked(request: dict[str, Any]) -> dict[str, Any]:
    """``request`` fit to print: every password, key and secret replaced, at any depth."""
    hidden = {*SECRET_FIELDS, "key_text", "private_key", "secret", "token"}

    def walk(node: Any, parent: str = "") -> Any:
        if isinstance(node, dict):
            return {key: ("***" if (key in hidden or parent == "secrets") and value else walk(value, key))
                    for key, value in node.items()}
        if isinstance(node, list):
            return [walk(item, parent) for item in node]
        return node

    return walk(json.loads(json.dumps(request, default=str)))


def main(command: str, source: str, *, data_dir: Path, dry_run: bool = False,
         note: Callable[[str, str], Any] | None = None) -> int:
    """Run ``command`` with the request in ``source`` filled; the exit code of its answer."""
    raw, code = read_json_request_answered(source, operation=COMMAND)
    if raw is None:
        return code
    try:
        built = filled(command, raw, data_dir=data_dir)
    except (errors.InvalidRequest, errors.NotConfigured) as exc:
        return response.emit(response.fail(COMMAND, str(exc), kind=exc.kind))

    target = str(raw.get("target") or raw.get("server_id"))
    if dry_run:
        print(json.dumps({"dry_run": True, "command": command, "request": masked(built)},
                         ensure_ascii=False, indent=1))
        return 0

    if note is not None:
        note("logging", f"sre.run_filled.start|command={command}|target={target}")
    result, error = common_cli.spawn(command, built)
    if result is None:
        if note is not None:
            note("error", f"sre.run_filled.failed|command={command}|target={target}|error={error}")
        return response.emit(response.fail(COMMAND, error))
    # The command's answer as it gave it: its gate's refusal included.
    sys.stdout.write(result.stdout)
    if result.stderr:
        sys.stderr.write(result.stderr)
    if note is not None:
        note("logging" if result.returncode == 0 else "error",
             f"sre.run_filled.done|command={command}|target={target}|returncode={result.returncode}")
    return int(result.returncode or 0)
