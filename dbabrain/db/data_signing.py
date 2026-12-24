"""The catalog facts a restore, a prune or a release acts on, signed with the node's data key (layer 2).

The rule: *this is only to stop others changing the code and using it without registering with dbabrain.dev*. Every
registered node gets a data key from dbabrain.dev, wrapped to it in its certificate (``db.data_keys``); the catalog's
writers sign each fact with it as they write it, and the readers refuse one that does not verify. Remove the gate's
``if`` from a copy of the code and a restore still refuses: the catalog carries no signature from a key only
dbabrain.dev hands out.

What is signed - one ``lib.data_signature`` kind each, its fields read back from the store in the transaction that
wrote them (as the row hash is), so the reader renders them as the writer did:

==================  =================================================================  ===========================
kind                fields                                                             column
==================  =================================================================  ===========================
``backup_file``     ``file_id``, the row hash's ``CHAIN_FIELDS`` as written, ``row_hash``  ``backup_files.row_sig``
``late_checksum``   the first checksum a later pass took, when, how late                  ``backup_files.late_sig``
``offload``         where the repository copy is and since when, the source's release     ``backup_files.offload_sig``
``copy_proof``      a proven copy's hashes, sizes and verdict                             ``restore_run_files.proof_sig``
``rman_chain``      the RMAN chain the source named after the run                         ``backup_runs.chain_sig``
``correction``      a ``catalog_corrections`` row whole                                   ``catalog_corrections.sig``
``restore_plan``    a restore run's ordered chain of files                                ``restore_runs.plan_sig``
==================  =================================================================  ===========================

Beside the row hash, not inside it: the hash chain still verifies with no key (``catalog-verify-chain``), and the
``backup_file`` signature covers the hash, so it covers the chain's order too. Metric samples are not signed: metrics
are free.

**Where the key comes from** (:func:`signer_here`): the node's store - the certificate it holds now names the data key
that signs (``data_key.dkid``), and the keyring (``db.data_keys.load``) opens every key it ever received, so a fact
signed before a relink or a rotation still verifies. A node whose certificate carries no key, or whose keyring does not
hold it, signs nothing: :class:`NoDataKey`, by name, before anything is written.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dbabrain.lib import data_signature as ds
from dbabrain.lib import errors
from dbabrain.lib.integrity import CHAIN_FIELDS

#: Each kind's fields, in the row they are read from. ``restore_plan`` is a run and its chain: see :func:`plan_fields`.
FIELDS: dict[str, tuple[str, ...]] = {
    "backup_file": ("file_id", *CHAIN_FIELDS, "row_hash"),
    "late_checksum": ("file_id", "checksum_after_backup", "checksum_taken_late_at", "checksum_late_gap_seconds"),
    "offload": ("file_id", "offload_state", "offload_server_id", "offload_path", "offload_run_id",
                "offload_verified_at", "source_deleted_at"),
    "copy_proof": ("run_file_id", "restore_run_id", "file_id", "target_path", "checksum_after_backup",
                   "checksum_source_before_copy", "checksum_target_after_copy", "size_source_bytes",
                   "size_target_bytes", "verdict"),
    "rman_chain": ("backup_run_id", "rman_chain_json"),
    "correction": ("correction_id", "file_id", "column_name", "old_value", "new_value", "how", "tables_changed",
                   "reason", "corrected_by", "app_version", "corrected_at"),
}
#: The columns of a planned chain file a ``restore_plan`` signature covers, per position.
PLAN_FIELDS = ("position", "file_id", "file_name", "file_path", "database_name", "restored_as", "step", "stopat",
               "with_recovery")
#: Where each kind's signature is kept: (table, column).
COLUMN_OF: dict[str, tuple[str, str]] = {
    "backup_file": ("backup_files", "row_sig"),
    "late_checksum": ("backup_files", "late_sig"),
    "offload": ("backup_files", "offload_sig"),
    "copy_proof": ("restore_run_files", "proof_sig"),
    "rman_chain": ("backup_runs", "chain_sig"),
    "correction": ("catalog_corrections", "sig"),
    "restore_plan": ("restore_runs", "plan_sig"),
}
#: The signed fact that is no row: an instance's metadata bundle, whose signature travels inside it
#: (``backup_restore.instance_bundle_store``).
KEPT_BESIDE_THE_FACT = ("instance_bundle",)
#: The signature columns the catalog adds (schema 26), each ``VARCHAR(200) NULL``.
SIGNATURE_COLUMNS = tuple(COLUMN_OF.values())
#: How long one process keeps the signer it opened before it reads the store again - a certificate renewed while a
#: long process runs then signs with its own key within this time, and nothing is opened per row.
SIGNER_SECONDS = 300


class NoDataKey(errors.Refused):
    """This node holds no data key to sign with - the sentence says why and what to do; nothing was written."""


class NotSignedYet(errors.Refused):
    """The rows written before the catalog signed have not been signed on this node - the door names the command."""


def require_signed(open_catalog: Any) -> None:
    """:class:`NotSignedYet` while the catalog's rows written before signing have not been signed once
    (``data_signing_runs`` holds no run): a restore would refuse every one of them. What the ``backup_restore`` door
    asks before a changing command; ``catalog-sign-existing`` itself is the one it lets through. ``open_catalog()``
    answers the node's catalog, or None when it does not open - left to the command to report, as before."""
    catalog = open_catalog()
    if catalog is not None and catalog.signing_run() is None:
        raise NotSignedYet(
            "the backup catalog's rows written before it signed have not been signed on this node - a "
            "restore refuses a row that does not verify. Sign them once: backup_restore catalog-sign-existing "
            "'{\"by\": \"<admin>\", \"apply\": true}' (a dry run without apply says what it would sign and "
            "refuse). Nothing was run.")


def text(value: Any) -> str | None:
    """A stored value as the text a signature covers: a moment as UTC ``...Z`` whatever the backend hands back, a flag
    as ``1`` / ``0`` (a typed store answers a boolean, SQLite an integer), anything else as ``str``."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value)


def fields_of(kind: str, row: Mapping[str, Any]) -> dict[str, str | None]:
    """The fields of ``kind`` a signature covers, from a row as the store holds it."""
    if kind not in FIELDS:
        raise ds.SignatureRefused(f"{kind!r} is not a signed row (kinds: {', '.join(FIELDS)}, restore_plan)")
    return {name: text(row.get(name)) for name in FIELDS[kind]}


def plan_fields(restore_run_id: int, chain: Iterable[Mapping[str, Any]]) -> dict[str, str | None]:
    """A restore run's plan as a signature covers it: the run and each planned file in its order."""
    items = [[text(item.get(name)) for name in PLAN_FIELDS] for item in sorted(chain, key=lambda r: int(r["position"]))]
    return {"restore_run_id": text(restore_run_id), "chain": json.dumps(items, separators=(",", ":"))}


@dataclass(frozen=True)
class Signer:
    """The node's id and its keyring opened in memory (``db.data_keys.DataKeys``): signs with the key the held
    certificate names, verifies with any key the node ever received. Never written anywhere."""

    node_id: str
    keys: Mapping[str, bytes]
    signing: str = ""

    def sign(self, kind: str, fields: Mapping[str, str | None]) -> str:
        if not self.signing or self.signing not in self.keys:
            raise NoDataKey(no_key_sentence("the certificate this node holds carries no data key"))
        return ds.sign(kind, self.node_id, fields, dkid=self.signing, key=self.keys[self.signing])

    def verdict(self, kind: str, fields: Mapping[str, str | None], signature: str | None,
                refused: str = "") -> ds.Verdict:
        return ds.verify(signature, kind, self.node_id, fields, keys=self.keys, refused_at_migration=refused)


def no_key_sentence(why: str) -> str:
    return (f"{why} - a backup or restore fact is signed with the node's data key, and this node has none to "
            "sign with. Register the node again (dbabrain mcp register) so dbabrain.dev issues its certificate with "
            "one. Nothing was written.")


_HELD: dict[tuple[str, str], tuple[float, Signer]] = {}


def signer_here(data_dir: str | Path | None = None, *, key: str | None = None) -> Signer:
    """This node's signer, opened from its store - :class:`NoDataKey` naming why when it has none. Kept by this process
    for :data:`SIGNER_SECONDS`."""
    from dbabrain.db import data_keys, node_certificate
    from dbabrain.lib.paths import resolve_data_dir

    data = Path(data_dir if data_dir is not None else resolve_data_dir())
    passphrase = node_certificate.resolve_store_key(key) or None
    cached = _HELD.get((str(data.resolve()), passphrase or ""))
    if cached is not None and time.monotonic() - cached[0] < SIGNER_SECONDS:
        return cached[1]
    try:
        store = node_certificate.open_store(data, key=passphrase)
        record = node_certificate.held(store, key=passphrase)
        if not record.certificate.strip():
            raise NoDataKey(no_key_sentence("this node holds no registration certificate"))
        opened = data_keys.load(store, key=passphrase, signing_certificate=record.certificate)
    except NoDataKey:
        raise
    except Exception as exc:  # noqa: BLE001 - every reason the key does not open is said, nothing written
        raise NoDataKey(no_key_sentence(f"this node's data key did not open ({type(exc).__name__}: "
                                        f"{str(exc)[:200]})")) from None
    if not opened.signing:
        raise NoDataKey(no_key_sentence("the certificate this node holds carries no data key"))
    signer = Signer(node_id=record.node_id, keys=dict(opened.keys), signing=opened.signing)
    _HELD[(str(data.resolve()), passphrase or "")] = (time.monotonic(), signer)
    return signer


def sign_row(conn: Any, signer: Signer, kind: str, table: str, id_column: str, row_id: int) -> str:
    """Sign one row's ``kind`` as the store holds it now, in the caller's transaction, and keep the signature in its
    column - what every signed writer does after its write."""
    columns = ", ".join(dict.fromkeys(FIELDS[kind]))
    row = conn.execute(f"SELECT {columns} FROM {table} WHERE {id_column} = ?", (int(row_id),)).fetchone()
    if row is None:
        raise ds.SignatureRefused(f"no {table} row {row_id} to sign")
    return keep(conn, kind, row_id, signer.sign(kind, fields_of(kind, dict(row))), id_column=id_column)


def keep(conn: Any, kind: str, row_id: int, signature: str, *, id_column: str) -> str:
    table, column = COLUMN_OF[kind]
    conn.execute(f"UPDATE {table} SET {column} = ? WHERE {id_column} = ?", (signature, int(row_id)))
    return signature


def sign_plan(conn: Any, signer: Signer, restore_run_id: int) -> str:
    """Sign a restore run's whole planned chain as the store holds it, in the caller's transaction."""
    chain = [dict(r) for r in conn.execute(
        f"SELECT {', '.join(PLAN_FIELDS)} FROM restore_chain_files WHERE restore_run_id = ? ORDER BY position",
        (int(restore_run_id),)).fetchall()]
    signature = signer.sign("restore_plan", plan_fields(restore_run_id, chain))
    return keep(conn, "restore_plan", restore_run_id, signature, id_column="restore_run_id")
