"""What a backup, stop or restore script answers: one compact JSON object per line (2.2).

The rule: *JSON in, JSON out, declared* - and where the tool has no JSON of its own, *make a compact JSON
string and read it as JSON in Python*. A script's receipt was ``FILE<TAB>key=value`` lines and a ``RESULT=ok``
word: a tab in a path, a ``=`` in a note or a word the reader did not know was read wrong or not at all. Each
line a script answers is now one object of the declared ``output_script_line`` - exactly one of
``backup_file`` (``output_receipt_backup_file``), ``stop_step`` (``output_receipt_stop_step``),
``restore_phase`` (``output_receipt_restore_phase``) or ``result`` (``output_script_result``) - printed by the
script itself (bash ``printf``, PowerShell string concatenation, a ``cmd`` ``echo``), since none of the shells
it runs in builds JSON on every version this estate has (PowerShell 2.0 on SQL Server 2008 R2, ``cmd`` on
Windows Server 2003).

A line that is JSON but none of these is another tool's output and is left alone. A line that IS one of these
and does not match its declaration is never dropped: it is named in ``problems``, and the caller fails the run -
a receipt that cannot be read is not a receipt.
"""

from __future__ import annotations

import json
from typing import Any

from dbabrain.lib import shared_objects

__all__ = ["LINE", "KEYS", "read", "ended_ok", "error_reason"]

#: The declared object every receipt line is.
LINE = "output_script_line"

#: The key that says what a line is - one per line.
KEYS = ("backup_file", "stop_step", "restore_phase", "result")


def read(output: str, *, where: str, reference: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """``{"backup_files": [...], "stop_steps": [...], "restore_phases": [...], "results": [...], "problems": [...]}`` from a
    script's output, in output order. Each item is the object as the script printed it."""
    found: dict[str, Any] = {"backup_files": [], "stop_steps": [], "restore_phases": [], "results": [], "problems": []}
    # A line ends at a line feed and nowhere else: `splitlines` ends one at U+2028 and U+0085 too, which a database's
    # name may hold and a JSON text need not escape - one receipt became two halves nobody could read.
    for number, raw in enumerate(str(output or "").split("\n"), start=1):
        text = raw.strip()
        if not text.startswith("{"):
            continue
        try:
            line = json.loads(text)
        except ValueError:
            if any(f'"{key}"' in text for key in KEYS):
                found["problems"].append(f"{where}: line {number} is no JSON - {text[:200]}")
            continue
        if not isinstance(line, dict) or not any(key in line for key in KEYS):
            continue
        problems = shared_objects.check_record(LINE, line, where=f"{where} line {number}", in_config=False,
                                               reference=reference)
        if len(line) != 1:
            problems = [*problems, {"field": ", ".join(sorted(line)), "detail": "one receipt object per line"}]
        for problem in problems:
            found["problems"].append(f"{where}: line {number}: {problem.get('field')} - {problem.get('detail')}")
        for key, bucket in (("backup_file", "backup_files"), ("stop_step", "stop_steps"),
                              ("restore_phase", "restore_phases"), ("result", "results")):
            if isinstance(line.get(key), dict):
                found[bucket].append(line[key])
    return found


def ended_ok(output: str, *, where: str = "script") -> bool:
    """The script ran to its end: its LAST result line says ``ok``, and no receipt line broke its declaration.
    Only the last result speaks for the run (2.2) - an early ok followed by an error is an error."""
    found = read(output, where=where)
    return bool(found["results"]) and found["results"][-1].get("status") == "ok" and not found["problems"]


def error_reason(*outputs: str) -> str:
    """The reason the last ``{"result": {"status": "error", ...}}`` line gave, from any of ``outputs``
    (a script's ``die`` writes it to stderr); empty when none did."""
    reason = ""
    for output in outputs:
        for result in read(output, where="script")["results"]:
            if result.get("status") == "error":
                reason = str(result.get("reason") or reason)
    return reason
