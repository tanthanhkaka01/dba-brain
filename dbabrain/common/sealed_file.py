"""``sealed-file`` - a tool root's files sealed with ``age`` one by one, and opened (2.0.0, item 1.500, S3).

The format and its rules are ``lib.sealed_tree``; this is the operation, from the request alone
(rules R09): the request names the tool root by its full path and the file by its path inside it.
Four actions:

- ``init`` - a new tree: a new age identity into this node's secret store under ``identity_ref``,
  and ``sealed/sealed_tree.json`` naming its public half and the recovery recipients. Never over a
  manifest already there, never over a ref already holding a value.
- ``seal`` - one file into ``sealed/<path>.age`` for every recipient of the manifest: the public
  halves only, so it needs no passphrase - a master seals for a worker it cannot open for.
- ``open`` - one sealed file back to its clear bytes, written to ``out`` (default: its place in the
  tool root) with the mode it was sealed with. The identity comes from the store - through the
  worker's broker where there is one.
- ``check`` - ``open`` without writing: the file opens, is the file it is named as, and is whole.

Nothing a file holds is in an answer - its path, SHA-256 and size only.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from dbabrain.lib import secret_text
from dbabrain.lib import sealed_tree as T
from dbabrain.lib.json_io import atomic_write_text
from dbabrain.lib.vault_file import new_identity, recipient_of

ACTIONS = ("init", "seal", "seal-tree", "seal-in-place", "open", "check")
#: How many of the files a ``seal-in-place`` seals are opened again to prove it, when the passphrase is given.
IN_PLACE_PROVED = 20


class SealedFileError(T.SealedTreeError):
    """A request this command refuses; nothing was written."""


def _root(request: dict[str, Any]) -> Path:
    raw = str(request.get("root") or "").strip()
    if not raw:
        raise SealedFileError("'root' is required: the tool root's full path")
    root = Path(raw).expanduser()
    if not root.is_absolute():
        raise SealedFileError(f"root {raw!r} is not a full path; this command reads no configuration (rules R09)")
    if not root.is_dir():
        raise SealedFileError(f"root {root} is not a folder")
    return root


def manifest_path(root: Path) -> Path:
    return root / T.TREE_DIR / T.MANIFEST_NAME


def read_manifest(root: Path) -> T.Manifest:
    path = manifest_path(root)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SealedFileError(f"{root} has no sealed tree ({T.TREE_DIR}/{T.MANIFEST_NAME}): "
                              "sealed-file {\"action\": \"init\", ...} makes one") from None
    except ValueError as exc:
        raise SealedFileError(f"{path} is not JSON: {exc}") from exc
    return T.parse_manifest(raw)


def _init(root: Path, request: dict[str, Any], *, data_dir: Path, store_key: str) -> dict[str, Any]:
    path = manifest_path(root)
    if path.exists():
        raise SealedFileError(f"{path} exists: a tree's identity is made once - every file of it is sealed for it")
    ref = T.check_ref(request.get("identity_ref") or T.DEFAULT_IDENTITY_REF)
    recovery = request.get("recovery_recipients")
    if not isinstance(recovery, list) or not recovery:
        raise SealedFileError("'recovery_recipients' is required: at least one age1... public key whose private half "
                              "the operator keeps off every machine (age-keygen), so a lost passphrase loses nothing")
    if not store_key:
        raise SealedFileError("the node's passphrase is not given (DBABRAIN_SECRET_KEY): the tree's identity goes "
                              "into the encrypted store, which it opens")
    # A store that already holds the ref, with no manifest: an init whose tree was never finished (a
    # seal-worker stopped before its tree was complete, its folder moved away). Its identity is reused - a
    # second one would be refused by the store, and the first opens nothing that exists.
    held = secret_text.load_secret_text(data_dir, key=store_key).get(ref, "")
    reused = bool(held)
    if reused:
        identity, recipient = held, recipient_of(held)
    else:
        identity, recipient = new_identity()
    manifest = T.parse_manifest({"format": T.TREE_FORMAT, "identity_ref": ref, "recipient": recipient,
                                 "recovery_recipients": recovery})
    # The identity first, proven, then the manifest: a manifest naming a ref that holds nothing would
    # seal files no one here can open.
    if not reused:
        secret_text.set_secret_text(data_dir, ref, identity, key=store_key, overwrite=False)
    held = secret_text.load_secret_text(data_dir, key=store_key).get(ref, "")
    if not held or recipient_of(held) != recipient:
        raise SealedFileError(f"{ref} did not read back from the store as written; no tree was made")
    atomic_write_text(path, json.dumps(manifest.document(), indent=2) + "\n")
    return {"action": "init", "root": str(root), "manifest": str(path), "identity_reused": reused,
            **manifest.document()}


def _seal(root: Path, request: dict[str, Any]) -> dict[str, Any]:
    relative = T.check_relative(request.get("path"))
    sealed = root / T.sealed_relative(relative)
    manifest = read_manifest(root)
    raw_source = str(request.get("source") or "").strip()
    source = Path(raw_source).expanduser() if raw_source else root / relative
    if not source.is_absolute():
        raise SealedFileError(f"source {raw_source!r} is not a full path (rules R09)")
    if not source.is_file():
        raise SealedFileError(f"{source} is not a file: nothing to seal")
    data = source.read_bytes()
    mode = source.stat().st_mode & 0o7777
    T.write_bytes(sealed, T.seal(data, relative=relative, recipients=manifest.recipients, mode=mode), mode=0o600)
    return {"action": "seal", "path": relative, "sealed_path": str(sealed), "sha256": hashlib.sha256(data).hexdigest(),
            "size_bytes": len(data), "recipients": len(manifest.recipients)}


def clear_tree_files(root: Path) -> list[str]:
    """Every file of a clear tool root the tree keeps - what a migration seals (``control seal-worker``)."""
    names: list[str] = []
    for kept in (*T.SEALED_FILES, *T.RAW_FILES):
        if (root / kept).is_file() and not (root / kept).is_symlink():
            names.append(kept)
    for folder in T.SEALED_FOLDERS:
        base = root / folder.rstrip("/")
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            relative = path.relative_to(root).as_posix()
            if relative in names or T.is_transient(relative):
                continue
            if relative in T.RAW_FILES or T.in_scope(relative):
                names.append(relative)
    return sorted(names)


def _seal_tree(root: Path, *, data_dir: Path, store_key: str) -> dict[str, Any]:
    """Every clear file of the root the tree keeps, sealed, then opened again and held to its SHA-256.

    The migration's step: it reads the clear tree and writes only under ``sealed/``; the clear files
    stay where they are for the caller to move away once it has read this answer."""
    manifest = read_manifest(root)
    if not store_key:
        raise SealedFileError("the node's passphrase is not given (DBABRAIN_SECRET_KEY): every sealed file is "
                              "opened again to prove it, with the identity in the store")
    identity = secret_text.load_secret_text(data_dir, key=store_key).get(manifest.identity_ref, "")
    if not identity:
        raise SealedFileError(f"this node's store holds no {manifest.identity_ref}: init first")
    tree = root / T.TREE_DIR
    listing: list[str] = []
    total = 0
    names = clear_tree_files(root)
    for relative in names:
        source = root / relative
        data = source.read_bytes()
        sha = T.seal_into(tree, relative, data, mode=source.stat().st_mode & 0o7777, manifest=manifest)
        opened, _mode = T.open_one(tree, relative, identity)
        if hashlib.sha256(opened).hexdigest() != sha:
            raise SealedFileError(f"{relative} did not open to the bytes it was sealed from; the tree is not complete")
        listing.append(f"{sha}  {relative}")
        total += len(data)
    return {"action": "seal-tree", "root": str(root), "tree": str(tree), "files": len(names),
            "kept_as_is": [name for name in names if name in T.RAW_FILES], "size_bytes": total,
            # One digest over every "sha256  path" line: the caller compares it with the clear tree's.
            "listing_sha256": hashlib.sha256("\n".join(listing).encode("utf-8")).hexdigest()}


def _seal_in_place(root: Path, request: dict[str, Any], *, data_dir: Path, store_key: str) -> dict[str, Any]:
    """Every report page and archived log under the root sealed where it is (plan S7) - the migration of what a
    worker held before its daemon sealed them, and resumable: a sealed file is skipped. Only the manifest's
    public keys are needed; with the passphrase the first files sealed are opened again and held to the
    SHA-256 they had. ``max_bytes`` stops after that much was sealed, for a run in parts."""
    manifest = read_manifest(root)
    limit = request.get("max_bytes")
    limit = int(limit) if limit not in (None, "") else None
    identity = ""
    if store_key:
        identity = secret_text.load_secret_text(data_dir, key=store_key).get(manifest.identity_ref, "")
    sealed = skipped = left = proved = 0
    size = 0
    failed: list[str] = []
    for path, relative in T.in_place_files(root):
        try:
            if T.file_is_sealed(path):
                skipped += 1
                continue
            if limit is not None and size >= limit:
                left += 1
                continue
            before = hashlib.sha256(path.read_bytes()).hexdigest() if identity and proved < IN_PLACE_PROVED else ""
            length = path.stat().st_size
            if not T.seal_in_place(path, relative=relative, recipients=manifest.recipients):
                left += 1
                continue
            sealed += 1
            size += length
            if before:
                opened, _header = T.open_in_place(path.read_bytes(), identity, name=relative)
                if hashlib.sha256(opened).hexdigest() != before:
                    raise SealedFileError(f"{relative} did not open to the bytes it was sealed from - stopped")
                proved += 1
        except (OSError, T.SealedTreeError) as exc:
            failed.append(f"{relative}: {exc}")
    return {"action": "seal-in-place", "root": str(root), "sealed": sealed, "size_bytes": size,
            "already_sealed": skipped, "left": left, "proved": proved, "failed": failed[:20],
            "failed_count": len(failed)}


def _open(root: Path, request: dict[str, Any], *, data_dir: Path, store_key: str, write: bool) -> dict[str, Any]:
    relative = T.check_relative(request.get("path"))
    sealed = root / T.sealed_relative(relative)
    manifest = read_manifest(root)
    if not sealed.is_file():
        raise SealedFileError(f"{sealed} is not there: {relative} was never sealed")
    if not store_key:
        raise SealedFileError("the node's passphrase is not given (DBABRAIN_SECRET_KEY), and the tree's identity is "
                              "in the encrypted store")
    identity = secret_text.load_secret_text(data_dir, key=store_key).get(manifest.identity_ref, "")
    if not identity:
        raise SealedFileError(f"this node's store holds no {manifest.identity_ref}: the tree is not this node's to open")
    data, header = T.open_sealed(sealed.read_bytes(), identity, relative=relative)
    answer = {"action": "open" if write else "check", "path": relative, "sealed_path": str(sealed),
              "sha256": header["sha256"], "size_bytes": header["size"]}
    if write:
        raw_out = str(request.get("out") or "").strip()
        out = Path(raw_out).expanduser() if raw_out else root / relative
        if not out.is_absolute():
            raise SealedFileError(f"out {raw_out!r} is not a full path (rules R09)")
        mode = header.get("mode")
        T.write_bytes(out, data, mode=(int(mode) & 0o777) if isinstance(mode, int) else 0o600)
        answer["out"] = str(out)
    return answer


def run(request: dict[str, Any], *, data_dir: str | Path, store_key: str) -> dict[str, Any]:
    """The answer's ``data`` for one request; raises :class:`~dbabrain.lib.sealed_tree.SealedTreeError` by name."""
    action = str(request.get("action") or "").strip().lower()
    if action not in ACTIONS:
        raise SealedFileError(f"'action' is one of {', '.join(ACTIONS)}; got {request.get('action')!r}")
    root = _root(request)
    if action == "init":
        return _init(root, request, data_dir=Path(data_dir), store_key=store_key)
    if action == "seal":
        return _seal(root, request)
    if action == "seal-in-place":
        return _seal_in_place(root, request, data_dir=Path(data_dir), store_key=store_key)
    if action == "seal-tree":
        return _seal_tree(root, data_dir=Path(data_dir), store_key=store_key)
    return _open(root, request, data_dir=Path(data_dir), store_key=store_key, write=action == "open")
