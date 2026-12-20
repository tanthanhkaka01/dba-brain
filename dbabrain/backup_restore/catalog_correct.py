"""``catalog-correct``: one catalogued file's type corrected through dbabrain, with who and why (2.1, G-25).

Its request is the declared ``input_catalog_correct`` and its answer the declared ``output_catalog_correct``
(2.2, 1.628 - the operator, 2026-12-15: *JSON in, JSON out, declared, every step*). The request is held to its
declaration before anything is read: a key it does not declare, a missing fact or a wrong type is refused by
name, and nothing is written. Until 1.628 the command checked the keys and two types it remembered, in words of
its own, and its answer was declared nowhere.
"""

from __future__ import annotations

from typing import Any

REQUEST = "input_catalog_correct"
ANSWER = "output_catalog_correct"

USAGE = """\
catalog-correct '<json>' - correct one catalogued file's type, recorded with who and why (2.1, G-25).

  {"file_id": 116571, "was": "FULL", "value": "EXP_DUMP",
   "reason": "an 8i export catalogued before EXP_DUMP existed", "by": "<operator>", "apply": true}

  file_id   the backup_files row (list-backups / the backup page name it)
  column    file_type - the only column a correction may change
  was       the type the row holds, or held when it was changed outside dbabrain
  value     the type it should hold
  reason    why - kept with the correction
  by        who asked for it
  apply     true writes; without it the answer says what would be written

The row holding `was`: the new type is written to the file and to every row that copies it, how=applied.
The row already holding `value`: only the record is written, how=recorded, and only when the row's hash
proves it was written as `was`. catalog-verify-chain then hashes a corrected row as it was written.
"""


def refused(request: Any) -> str:
    """Why the request is refused, against ``input_catalog_correct``; empty when it holds."""
    from dbabrain.lib import request_check, shared_objects

    # Typed: a JSON request says a number as a number - `"file_id": "1"` was refused before 1.628 and still is.
    findings = shared_objects.check_record(REQUEST, request, where="request", in_config=False,
                                           reference=request_check.reference(), typed=True)
    return "; ".join(f"{item.get('field') or 'request'}: {item.get('detail')}" for item in findings)


def run(request: dict[str, Any], catalog: Any, *, command: str, app_version: str) -> dict[str, Any]:
    """The answer envelope: ``output_catalog_correct`` in ``data``, or the refusal."""
    from dbabrain.db.backup_catalog import BackupCatalogError
    from dbabrain.lib import response

    why = refused(request)
    if why:
        return response.fail(command, f"{why}. Nothing was written.")
    try:
        outcome = catalog.correct_file(
            file_id=request["file_id"], column=request.get("column", "file_type"), value=request["value"],
            was=request["was"], reason=request["reason"], corrected_by=request["by"],
            apply=request.get("apply", False), app_version=app_version)
    except BackupCatalogError as exc:
        return response.fail(command, str(exc))
    verb = ("corrected" if outcome["how"] == "applied" else "recorded") if outcome["applied"] else "would correct"
    return response.ok(
        command,
        message=(f"{verb} file_id {outcome['file_id']} ({outcome['file_name']}): {outcome['column']} "
                 f"{outcome['was']} -> {outcome['value']}, how={outcome['how']}"),
        data=outcome)
