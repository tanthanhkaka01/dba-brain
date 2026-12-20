"""Running one backup: ship the script to where the database lives, and judge the result honestly.

The judging is the part with history behind it. ``exit 0`` means the shell finished, not that a
backup happened — a script fed to ``bash -s`` can end early with a clean status and no output, and
one did: a ``docker exec -i`` inside it read the rest of the script as its own stdin, so the shell
ran out of work and reported success having backed up nothing. A backup that lies about succeeding
is worse than one that fails, because the failure is only discovered by the restore that needed it.

So every script ends by printing its receipt - ``{"result": {"status": "ok", ...}}``, one declared JSON line
(2.2, 1.620; it was ``RESULT=ok``) - and success here means **that receipt was seen**.
Exit 0 without it is reported as an error naming exactly that, which is a sentence an operator can
act on rather than a silent green run.
"""

from __future__ import annotations

import time
from typing import Any

from dbabrain.common.backup.spec import (
    BACKUP_LEVEL_BY_ENGINE,
    LEVEL_ENV,
    RECEIPT,
    BackupSpec,
    BackupSpecError,
    backup_level_for,
    parse_backup_spec,
)
from dbabrain.common.hostcmd import HostCommandError, HostCommandTimeout, run_script
from dbabrain.lib import integrity, script_receipt
from dbabrain.lib.declared import declared

__all__ = [
    "BACKUP_LEVEL_BY_ENGINE",
    "LEVEL_ENV",
    "RECEIPT",
    "BackupSpec",
    "BackupSpecError",
    "backup_level_for",
    "parse_backup_spec",
    "plan_backup",
    "run_backup",
]

#: How much of a script's output is worth carrying in an error. Enough to see what the engine said,
#: bounded because this ends up in a Telegram message and a store row.
EXCERPT = 2000


@declared(answers="output_backup_database")
def plan_backup(spec: BackupSpec) -> dict[str, Any]:
    """What the run would do, without doing it. Also the dry-run answer.

    Env **names** but never values: the whole point of the plan is that it can be shown to somebody,
    and half of these are passphrases.
    """
    return {
        "db_type": spec.db_type,
        "label": spec.label,
        # Null when the request names none - the script decides; a sentence stood in this field (2.2, 1.617).
        "level": spec.level or None,
        "script": spec.script_source,
        "script_lines": len(spec.script.splitlines()),
        "host": spec.host.host or "(this machine)",
        "runtime": spec.host.runtime,
        "container": spec.host.container,
        "env_names": sorted(spec.env),
        "timeout": spec.timeout,
    }


@declared(answers="output_backup_database")
def run_backup(spec: BackupSpec) -> dict[str, Any]:
    """Run the backup and return what happened. Never raises for a backup that merely failed."""
    planned = plan_backup(spec)
    started = time.monotonic()
    try:
        result = run_script(spec.host, spec.script, env=spec.env, timeout=spec.timeout)
    except HostCommandTimeout as exc:
        # Started, and cut off at its deadline: the script may still be running on the host, and the
        # FILE lines of what it wrote never came back. Said as its own fact, so the caller that owns
        # the run can stop it there (backup-stop) instead of starting the next one beside it.
        return {**planned, "status": "error", "exit_code": None, "duration_ms": _ms(started),
                "stdout": "", "stderr": "", "error": str(exc), "receipt": False, "files": [],
                "timed_out": True}
    except HostCommandError as exc:
        # Could not run at all - a host that refused the connection. Distinct from a backup that
        # ran and failed, because the fix is somewhere else entirely.
        return {**planned, "status": "error", "exit_code": None, "duration_ms": _ms(started),
                "stdout": "", "stderr": "", "error": str(exc), "receipt": False, "files": []}

    out = result.get("stdout") or ""
    err = result.get("stderr") or ""
    exit_code = result.get("exit_code")
    receipt = _ended_ok(out)
    # A receipt line that breaks its declaration is a receipt nobody can read (2.2, 1.620): the run fails on it.
    problems = script_receipt.read(out, where="backup receipt")["problems"]
    status = "done" if exit_code == 0 and receipt else "error"

    if status == "done":
        error = None
    elif problems:
        error = "the backup script's receipt is not as declared (output_script_line): " + "; ".join(problems)[:EXCERPT]
    elif exit_code == 0 and not receipt:
        error = (
            f"Backup script exited 0 without printing {RECEIPT}...}} - it did not run to completion. "
            f"stdout={out.strip()[-800:]!r} stderr={err.strip()[-800:]!r}"
        )
    else:
        # The reason its own error line gave, where it printed one; the raw text where it did not.
        error = (script_receipt.error_reason(err, out) or err.strip() or out.strip())[-EXCERPT:] or f"exit {exit_code}"

    # The files the script wrote, each with the sha256 it took where the file lies and its engine's
    # verdict (0.34.0) - read from the script's own FILE lines, never by listing a folder after it.
    files = integrity.parse_file_lines(out)
    if spec.host.is_wmi and status == "done":
        files, hash_error = _hash_over_share(spec, files)
        if hash_error:
            status, error = "error", hash_error
    result = {**planned, "status": status, "exit_code": exit_code, "duration_ms": _ms(started),
              "stdout": out, "stderr": err, "error": error, "receipt": receipt, "files": files}
    return result


def _ended_ok(out: str) -> bool:
    """Whether the script's last result line is its receipt (2.2, 1.615), read as JSON (1.620).

    It was ``RECEIPT in out``: a substring anywhere in stdout, so an inner tool's line, or an early ok
    followed by an error, read as a backup that ran to its end. Only the last ``{"result": ...}`` line
    speaks for the run, and its ``status`` is ``ok`` - with every receipt line as declared."""
    return script_receipt.ended_ok(out, where="backup receipt")


def _hash_over_share(spec: BackupSpec, files: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    """The sha256 a Windows Server 2003 script could not take, taken here (2026-12-07).

    NT 5 ships no SHA-256 a cmd script can call, so the script's FILE line leaves it empty and this
    node reads each file over the drive's share as soon as the script has ended
    (:mod:`dbabrain.common.filechecksum`) - the bytes on the host, before anything else touches them.
    A file read at another size than the script stated, or not read at all, stays unhashed: the
    catalog records it as such and the run is an error, never a backup nobody verified."""
    from dbabrain.common import filechecksum

    wanted = [entry["host_path"] for entry in files if not entry.get("sha256") and entry.get("host_path")]
    if not wanted:
        return files, ""
    try:
        # Two answers since 2.90.00: what was hashed, and what was opened and not readable (2.5.0.4: read as one,
        # every Oracle 8i export of 2026-12-18 ran to its end and was then lost to an AttributeError here).
        found, unreadable = filechecksum._hash_on(spec.host, wanted, timeout=spec.hash_timeout)
    except Exception as exc:  # noqa: BLE001 - the run's own error, named
        return files, f"the backup ran, and its files could not be hashed over the share: {exc}"
    problems = []
    for entry in files:
        got = found.get(entry.get("host_path") or "")
        if entry.get("sha256") or not entry.get("host_path"):
            continue
        if entry["host_path"] in unreadable:
            problems.append(f"{entry['host_path']}: could not be read: {unreadable[entry['host_path']]['reason']}")
        elif got is None:
            problems.append(f"{entry['host_path']}: not found on the share")
        elif entry.get("size_bytes") is not None and got["size_bytes"] != entry["size_bytes"]:
            problems.append(f"{entry['host_path']}: the script stated {entry['size_bytes']} bytes, the share read "
                            f"{got['size_bytes']}")
        else:
            entry["sha256"] = got["sha256"]
            if entry.get("size_bytes") is None:
                entry["size_bytes"] = got["size_bytes"]
    return files, "; ".join(problems)


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
