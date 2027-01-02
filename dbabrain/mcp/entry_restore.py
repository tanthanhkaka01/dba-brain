"""A restore over MCP runs its entry, as the schedule and the command line run it (2.2).

MCP runs a restore as the command line and the schedule do. Until 2.2 the MCP restore tools ran the ``common.cli``
steps one by one - ``restore-full``, ``-diff``, ``-log``, ``-key``, ``-metadata``, ``verify-restore`` - and those
take every value from the request (rules R09): the caller stated the host, the Oracle home and SID, the backup path.
The schedule and ``backup_restore restore-workflow`` take a ``restore_id`` and build every step from the entry. So
over MCP a restore is now that, and only that:

* ``run-restore`` ``entry`` - ``{restore_id, point_in_time?, dry_run, confirm_target?}``. ``dry_run`` is stated, never
  defaulted. ``confirm_target`` is the target's server_id, which the command asks for the first time an entry with
  ``overwrite_existing: true`` restores there: the caller says it, this module never fills it in. A plan
  runs to its end and is answered; a restore is **started** on the node, as Telegram's restore command starts it
  (detached, the passphrase in the environment it inherits), and the answer says how to follow it - a restore runs for
  longer than one MCP call may wait, and a call cut off could not say what it had done.
* ``check-instance`` ``restore`` - the same entry's plan, read only.

Anything else in the request - ``host``, ``oracle_home``, ``oracle_sid``, a backup path, the databases, their names -
is refused by name: those are the entry's, and an incident restore is an entry of its own (registered inactive, run by
its id). Nothing here reads or writes a restore's configuration.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from dbabrain.lib import errors, process_liveness
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import sealed_tree
from dbabrain.lib.common_cli import was_stopped
from dbabrain.lib.mcp_calls import McpToolError
from dbabrain.lib.restore.moment import MomentError, utc_moment_text

TAKES = {M.RESTORE_ENTRY: ("restore_id", "point_in_time", "dry_run", "confirm_target"),
         M.RESTORE_ENTRY_PLAN: ("restore_id", "point_in_time")}
#: A restore_id as restore_config.json writes them; never one that a command line would read as an option.
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
#: Where a started restore's output goes, under the tool root (beside the daemon's logs); a sealed node seals it there.
LOG_FOLDER = Path(sealed_tree.RUN_LOG_FOLDER)
#: The command line it starts - configuration, as the bot's restore command is: the MCP code builds no other app's
#: command line (rules R42; until 2.2 it was an argv list written here). Declared as ``mcp_restore_entry_command``
#: and validated by its model where it is read.
COMMAND_FILE = Path(__file__).resolve().parent / "catalogue" / "restore_entry_command.json"


def _command() -> dict[str, Any]:
    import json

    from dbabrain.lib.model_rules import validated

    document = json.loads(COMMAND_FILE.read_text(encoding="utf-8"))
    validated("mcp_restore_entry_command", document, where=str(COMMAND_FILE.name), side="output")
    return document


def _filled(argv: list[str], values: dict[str, str]) -> list[str]:
    return [part.format(**values) for part in argv]


def argv_for(command: str, request: dict[str, Any], *, config_path: Path) -> list[str]:
    """The ``restore-workflow`` command line this request runs - or :class:`McpToolError` saying why nothing runs."""
    allowed = TAKES[command]
    # Its own request model refused any other field before this ran (lib.mcp_calls.hold); a caller that reaches
    # this module another way is refused the same.
    other = sorted(set(request) - set(allowed))
    if other:
        raise McpToolError(
            f"{', '.join(other)}: a restore over MCP runs its entry, as the schedule and the CLI run it - it takes "
            f"{', '.join(allowed)}. What is restored, from where, onto which host and under which names (host, "
            "oracle_home, oracle_sid, the backup path, the databases) is the entry's in restore_config.json; an incident "
            "restore is an entry of its own - register it inactive and run it by its restore_id. Nothing ran.")
    restore_id = str(request.get("restore_id") or "").strip()
    if not restore_id:
        raise McpToolError("restore_id is required - the entry to run (list-restores lists them). Nothing ran.")
    if not _ID.fullmatch(restore_id):
        raise McpToolError(f"restore_id {restore_id!r} is not an entry's name. Nothing ran.")
    moment = str(request.get("point_in_time") or "").strip()
    if moment:
        try:
            moment = utc_moment_text(moment)
        except MomentError as exc:
            raise McpToolError(f"{exc} Nothing ran.") from exc
    target = str(request.get("confirm_target") or "").strip()
    if target and not _ID.fullmatch(target):
        raise McpToolError(f"confirm_target {target!r} is not a server's name. Nothing ran.")
    if command == M.RESTORE_ENTRY:
        dry_run = request.get("dry_run")
        if not isinstance(dry_run, bool):
            raise McpToolError("dry_run is stated over MCP - true answers what the restore would do and changes nothing, "
                               "false starts it. There is no default. Nothing ran.")
    else:
        dry_run = True
    command_line = _command()
    values = {"python": sys.executable, "config_path": str(config_path), "restore_id": restore_id,
              "point_in_time": moment, "confirm_target": target}
    stated = {"point_in_time": bool(moment), "dry_run": dry_run, "confirm_target": bool(target)}
    argv = _filled(command_line["command_argv"], values)
    for part in command_line.get("conditional_args") or []:
        if stated[part["parameter"]]:
            argv += _filled(part["argv"], values)
    return argv


class _Stopped(errors.DbaBrainError):
    """The command ran past its time and was ended. ``still_running``: the pids of it that could not be."""

    def __init__(self, still_running: list[int]) -> None:
        super().__init__(was_stopped(still_running))


def _waited_for(argv: list[str], *, timeout: int, **how: Any) -> subprocess.CompletedProcess[str]:
    """What the command answered, or :class:`_Stopped` once ``timeout`` passed.

    ``subprocess.run`` ends the command alone at its timeout. A plan reads its hosts through processes of its own, and those
    lived on past the answer that said the plan was stopped."""
    process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **how)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        raise _Stopped(process_liveness.stop_and_collect(process)) from None
    except BaseException:
        process_liveness.stop_and_collect(process)
        raise
    return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)


def run(command: str, request: dict[str, Any], *, tool_root: Path, config_path: Path, timeout_seconds: int,
        asked_by: str = "", start: Callable[..., Any] = subprocess.Popen,
        wait: Callable[..., Any] = _waited_for, now: Callable[[], datetime] | None = None) -> tuple[dict[str, Any], bool]:
    """Run the entry's plan and answer it, or start the restore and answer how to follow it. ``(answer, ok)``."""
    argv = argv_for(command, request, config_path=config_path)
    restore_id = argv[argv.index("--restore-id") + 1]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    if "--dry-run" in argv:
        try:
            done = wait(argv, cwd=str(tool_root), env=env, text=True, encoding="utf-8", errors="replace",
                        timeout=timeout_seconds)
        except _Stopped as stopped:
            return M.marked_untrusted(M.RESTORE_ENTRY_PLAN, {
                "success": False, "operation": command, "restore_id": restore_id,
                "error": f"the plan did not finish in {timeout_seconds} s (the node's MCP limit) and "
                         f"{stopped}. A plan only reads: nothing was copied or restored."}), False
        ok = done.returncode == 0
        # The plan names what the hosts and the engine answered: files, databases, a driver's error.
        return M.marked_untrusted(M.RESTORE_ENTRY_PLAN, {
            "success": ok, "operation": command, "restore_id": restore_id, "dry_run": True,
            "output": (done.stdout or "")[-20000:], **({} if ok else {"error": (done.stderr or "")[-4000:]})}), ok
    moment = (now or (lambda: datetime.now(timezone.utc)))()
    log = tool_root / LOG_FOLDER / f"{moment:%Y%m%dT%H%M%SZ}_{restore_id}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    flags: dict[str, Any] = {}
    if os.name == "nt":
        flags["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
        flags["start_new_session"] = True
    with open(log, "w", encoding="utf-8") as out:
        out.write(f"# restore-workflow --restore-id {restore_id} started over MCP"
                  + (f" by {asked_by}" if asked_by else "") + f" at {moment:%Y-%m-%dT%H:%M:%SZ}\n")
        out.flush()
        process = start(argv, cwd=str(tool_root), env=env, stdin=subprocess.DEVNULL, stdout=out,
                        stderr=subprocess.STDOUT, **flags)
    return ({"success": True, "operation": command, "restore_id": restore_id, "started": True,
             "pid": getattr(process, "pid", None), "log": str(log.relative_to(tool_root)).replace("\\", "/"),
             "follow": ("read-store, view query: SELECT job_code, status, message, started_at, finished_at FROM "
                        "job_runs WHERE job_code LIKE 'backup_restore.restore-workflow%' ORDER BY started_at DESC "
                        "LIMIT 10 - and restore_runs for the restore itself; read-file the log for its output."),
             "message": f"the restore of entry {restore_id} is started on the node, as the schedule starts it; it runs "
                        "past this call - follow it in the store."}, True)
