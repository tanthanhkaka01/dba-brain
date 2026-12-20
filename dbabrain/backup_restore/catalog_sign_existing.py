"""``catalog-sign-existing``: the rows written before the catalog signed, signed once per node (2.4.0.1, phase 2.4).

Since phase 2.3 every writer signs the fact it writes with the node's data key; the rows written before carry no
signature, and a restore, a prune or a release refuses a row that does not verify. This signs them once, on the admin's
word - each entry's backup files walked as ``catalog-verify-chain`` walks them: a row whose hash holds signed, a row from
before the chain signed as found, a broken row and every row of its entry after it refused and named for ever (the
operator, 2026-12-18, Q3). Until it has run the ``backup_restore`` door refuses every changing command, naming this one.

The request is the declared ``input_catalog_sign_existing``, held before the store is opened; the answer is
``output_catalog_sign_existing``. A dry run unless the request says ``apply``.
"""

from __future__ import annotations

from typing import Any

REQUEST = "input_catalog_sign_existing"
COMMAND = "catalog-sign-existing"
USAGE = """\
catalog-sign-existing '<json>' - sign the rows written before the catalog signed, once per node (2.4.0.1).
  {"by": "<operator>"}                  a dry run: what would be signed, signed as found and refused
  {"by": "<operator>", "apply": true}   sign them and record the run

  by      who asked for it - the rows are signed on that admin's word
  apply   true signs and records; without it nothing is written

Each entry's files are walked as catalog-verify-chain walks them: a row whose hash holds is signed; a row from before
the chain began is signed as found; a row whose hash does not hold, and every row of its entry after it, is refused
and named - for ever: its file is restorable with the engine's own tools only. A second applied run is refused.
"""


def refused(request: Any) -> str:
    """Why the request is refused, against ``input_catalog_sign_existing``; empty when it holds."""
    from dbabrain.lib import request_check, shared_objects

    findings = shared_objects.check_record(REQUEST, request, where="request", in_config=False,
                                           reference=request_check.reference(), typed=True)
    return "; ".join(f"{item.get('field') or 'request'}: {item.get('detail')}" for item in findings)


def run(request: dict[str, Any], catalog: Any, *, app_version: str, signer: Any = None) -> dict[str, Any]:
    """The answer envelope: ``output_catalog_sign_existing`` in ``data``, or the refusal."""
    from dbabrain.db import data_signing
    from dbabrain.db.backup_catalog import BackupCatalogError
    from dbabrain.lib import response

    why = refused(request)
    if why:
        return response.fail(COMMAND, f"{why}. Nothing was written.")
    try:
        outcome = catalog.sign_existing(signer=signer or catalog.signer(), apply=request.get("apply") is True,
                                        by=request["by"], app_version=app_version)
    except (BackupCatalogError, data_signing.NoDataKey) as exc:
        return response.fail(COMMAND, str(exc))
    total = {name: sum(kind[name] for kind in outcome["counts"].values())
             for name in ("signed", "as_found", "refused", "already")}
    verb = "signed" if outcome["applied"] else "would sign"
    return response.ok(
        COMMAND,
        message=(f"{verb} {total['signed']} row(s), {total['as_found']} as found (before the row hash chain); "
                 f"{total['refused']} refused; {total['already']} already signed"
                 + (f" - signing run {outcome['signing_run_id']}" if outcome["applied"] else " - nothing was written")),
        data=outcome)
