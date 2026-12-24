"""The master's side of a sealed worker: what it sends is sealed, what it reads is opened here (2.0.0).

A sealed worker (``docs/03``, *A sealed worker*) keeps ``config.json``, ``data/``, ``assets/`` and some of
``runtime/`` on its disk only as ``sealed/<path>.age``. Every master command that reads or writes those
files over SSH - the deploys, ``--merge``, ``worker-pull-data-config``, the passphrase rotation - goes
through :func:`worker_host`, which hands back the host unchanged for a worker that keeps its files clear,
and for a sealed one a :class:`SealedWorkerHost`:

- **a write** of a file the tree keeps is sealed here, with the public halves in the worker's
  ``sealed/sealed_tree.json``, and lands in the tree: no clear byte crosses the wire or touches the
  worker's disk. The worker's daemon opens it into memory on its next pass;
- **a read** fetches the sealed file and opens it here - with the tree's identity, which the worker's own
  secret store holds and the same passphrase opens on the master - so the merge logic is unchanged;
- the secret store, already sealed by the passphrase, is read and written as it is.

Whether a worker is sealed is read from it - the manifest is there or it is not - never from a setting
that could say otherwise. A ``sealed/`` folder without a manifest is refused: sending clear files to a
worker that meant to be sealed is the one mistake this exists to make impossible.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable

from dbabrain.lib import sealed_tree as T
from dbabrain.lib.remote_host import RemoteEntry


def tree_dir(remote_dir: str) -> str:
    return f"{remote_dir.rstrip('/')}/{T.TREE_DIR}"


def read_manifest(client: Any, remote_dir: str) -> T.Manifest | None:
    """The worker's tree manifest, or ``None`` for a worker that keeps its files clear."""
    tree = tree_dir(remote_dir)
    path = f"{tree}/{T.MANIFEST_NAME}"
    if not client.exists(path):
        if client.exists(tree):
            raise T.SealedTreeError(f"{tree} exists on the worker but holds no {T.MANIFEST_NAME}: refused - "
                                    "a clear file sent there would sit on its disk (run `control seal-worker`, "
                                    "or move the folder away)")
        return None
    with tempfile.TemporaryDirectory(prefix="dbabrain_manifest_") as tmp:
        local = Path(tmp) / T.MANIFEST_NAME
        client.get(path, local)
        try:
            return T.parse_manifest(json.loads(local.read_text(encoding="utf-8")))
        except ValueError as exc:
            raise T.SealedTreeError(f"the worker's {path} is not JSON: {exc}") from exc


def _default_passphrase() -> str:
    from dbabrain.control import _support
    from dbabrain.lib.secret_text import resolve_key

    return (_support._STORE_KEY[-1] if _support._STORE_KEY else "") or resolve_key()


class SealedWorkerHost:
    """A worker host whose tool-root files are read and written through its sealed tree.

    Everything that is not one of those files goes to the host as it is (``__getattr__``).
    """

    def __init__(self, inner: Any, *, remote_dir: str, manifest: T.Manifest,
                 passphrase: Callable[[], str] = _default_passphrase) -> None:
        self._inner = inner
        self.remote_dir = remote_dir.rstrip("/")
        self.tree = tree_dir(remote_dir)
        self.manifest = manifest
        self._passphrase = passphrase
        self._identity = ""

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    sealed = True

    # -- where a path is in the tree ------------------------------------------------------- #
    def _relative(self, path: str | Path) -> str | None:
        text = PurePosixPath(str(path).replace("\\", "/"))
        try:
            relative = text.relative_to(self.remote_dir).as_posix()
        except ValueError:
            return None
        return relative if relative not in ("", ".") else None

    def file(self, path: str | Path) -> tuple[str, str, bool] | None:
        """``(relative, path in the tree, sealed?)`` for a file the tree keeps; ``None`` otherwise."""
        relative = self._relative(path)
        if relative is None or T.is_transient(relative):
            return None
        if relative in T.RAW_FILES:
            return relative, f"{self.tree}/{relative}", False
        try:
            if T.in_scope(relative):
                return relative, f"{self.tree}/{relative}{T.SUFFIX}", True
        except T.SealedTreeError:
            return None
        return None

    def folder(self, path: str | Path) -> str | None:
        """The tree's folder for a folder of the tool root the tree keeps files under."""
        relative = self._relative(path)
        if relative is None:
            return None
        if any(relative == kept.rstrip("/") or relative.startswith(kept) or kept.startswith(f"{relative}/")
               for kept in (*T.SEALED_FOLDERS, *T.SEALED_FILES, *T.RAW_FILES)):
            return f"{self.tree}/{relative}"
        return None

    def use_passphrase(self, passphrase: str) -> None:
        """This worker's store opens with *passphrase* from here on. An identity already read is kept: it does not
        change with the passphrase (``control.passphrase_rotation``)."""
        self._passphrase = lambda: passphrase

    # -- the identity, opened here --------------------------------------------------------- #
    def identity(self) -> str:
        if self._identity:
            return self._identity
        passphrase = self._passphrase()
        if not passphrase:
            raise T.SealedTreeError("the worker keeps its files sealed: the master opens them with the passphrase "
                                    "(--key-base64), and none was given")
        from dbabrain.lib.secret_text import load_secret_text_file

        store = f"{self.tree}/{T.RAW_FILES[0]}"
        with tempfile.TemporaryDirectory(prefix="dbabrain_tree_store_") as tmp:
            local = Path(tmp) / "store.json"
            self._inner.get(store, local)
            identity = load_secret_text_file(local, key=passphrase).get(self.manifest.identity_ref, "")
        if not identity:
            raise T.SealedTreeError(f"the worker's store holds no {self.manifest.identity_ref}: its tree cannot be "
                                    "opened")
        self._identity = identity
        return identity

    # -- reads ----------------------------------------------------------------------------- #
    def exists(self, path: str) -> bool:
        mapped = self.file(path)
        if mapped:
            return self._inner.exists(mapped[1])
        return self._inner.exists(self.folder(path) or path)

    def stat(self, path: str) -> RemoteEntry:
        mapped = self.file(path)
        target = mapped[1] if mapped else (self.folder(path) or path)
        entry = self._inner.stat(target)
        return RemoteEntry(PurePosixPath(str(path)).name, entry.size, entry.mtime, entry.mode)

    def listdir_attr(self, path: str) -> list[RemoteEntry]:
        target = self.folder(path)
        if target is None:
            return self._inner.listdir_attr(path)
        entries = []
        for entry in self._inner.listdir_attr(target):
            name = entry.name
            if name.startswith(".") or name == T.MANIFEST_NAME:
                continue
            if not entry.is_dir and name.endswith(T.SUFFIX):
                name = name[:-len(T.SUFFIX)]
            entries.append(RemoteEntry(name, entry.size, entry.mtime, entry.mode))
        return sorted(entries, key=lambda item: item.name)

    def listdir(self, path: str) -> list[str]:
        return [entry.name for entry in self.listdir_attr(path)]

    def _open_to(self, relative: str, blob_path: Path, local: Path) -> dict[str, Any]:
        data, header = T.open_sealed(blob_path.read_bytes(), self.identity(), relative=relative)
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(data)
        mode = header.get("mode")
        if isinstance(mode, int) and os.name != "nt":
            os.chmod(local, mode & 0o777)
        return {"sha256": header["sha256"], "size_bytes": header["size"]}

    def open_in_place(self, local: str | Path) -> bool:
        """A file fetched as it lies on the worker, opened here when it is sealed in place (a report page,
        an archived log); ``True`` when it was."""
        local = Path(local)
        if not local.is_file() or not T.file_is_sealed(local):
            return False
        data, _header = T.open_in_place(local.read_bytes(), self.identity(), name=str(local))
        local.write_bytes(data)
        return True

    def get(self, remote: str, local: str | Path) -> dict[str, Any]:
        mapped = self.file(remote)
        if mapped is None:
            answer = self._inner.get(remote, local)
            self.open_in_place(local)
            return answer
        relative, in_tree, sealed = mapped
        if not sealed:
            return self._inner.get(in_tree, local)
        with tempfile.TemporaryDirectory(prefix="dbabrain_sealed_get_") as tmp:
            blob = Path(tmp) / "blob.age"
            self._inner.get(in_tree, blob)
            return self._open_to(relative, blob, Path(local))

    def get_files(self, pairs: Iterable[tuple[str, Path]]) -> None:
        plain: list[tuple[str, Path]] = []
        opened: list[tuple[str, str, Path]] = []
        for remote, local in pairs:
            mapped = self.file(remote)
            if mapped is None:
                plain.append((remote, Path(local)))
            elif not mapped[2]:
                plain.append((mapped[1], Path(local)))
            else:
                opened.append((mapped[0], mapped[1], Path(local)))
        self._inner.get_files(plain)
        for _remote, local in plain:
            self.open_in_place(local)
        if not opened:
            return
        with tempfile.TemporaryDirectory(prefix="dbabrain_sealed_get_") as tmp:
            blobs = [(in_tree, Path(tmp) / f"{n}.age") for n, (_r, in_tree, _l) in enumerate(opened)]
            self._inner.get_files(blobs)
            for (relative, _in_tree, local), (_t, blob) in zip(opened, blobs):
                self._open_to(relative, blob, local)

    # -- writes ---------------------------------------------------------------------------- #
    def keep_identity(self, store_bytes: bytes) -> bytes:
        """A secret store bound for this worker, with this worker's tree identity in it.

        The tree's private identity lives only in the worker's own store (``sealed-file init``); the
        master's store does not hold it. A deploy that sent the master's store as it is would leave the
        worker unable to open its own tree at the next start - its configuration readable only with the
        offline recovery key. So the store that goes is the one that comes with the identity added; one
        that already holds a DIFFERENT identity under that name is refused, never sent.
        """
        from dbabrain.lib.secret_text import decrypt_secret_text, encrypt_secret_text

        passphrase = self._passphrase()
        identity = self.identity()
        envelope = json.loads(store_bytes.decode("utf-8"))
        values = decrypt_secret_text(envelope, passphrase)
        ref = self.manifest.identity_ref
        if values.get(ref) == identity:
            return store_bytes
        if values.get(ref):
            raise T.SealedTreeError(f"the secret store being sent holds a {ref} that is not this worker's: sending it "
                                    "would lock the worker out of its own sealed tree - nothing sent")
        values[ref] = identity
        return (json.dumps(encrypt_secret_text(values, passphrase), indent=2) + "\n").encode("utf-8")

    def _sealed_pairs(self, pairs: Iterable[tuple[Path, str]], staging: Path) -> list[tuple[Path, str]]:
        out: list[tuple[Path, str]] = []
        for number, (local, remote) in enumerate(pairs):
            local = Path(local)
            mapped = self.file(remote)
            if mapped is None:
                out.append((local, str(remote)))
                continue
            relative, in_tree, sealed = mapped
            if not sealed:
                kept = self.keep_identity(local.read_bytes())
                if kept != local.read_bytes():
                    local = staging / f"{number}.store.json"
                    local.write_bytes(kept)
                out.append((local, in_tree))
                continue
            blob = staging / f"{number}.age"
            blob.write_bytes(T.seal(local.read_bytes(), relative=relative, recipients=self.manifest.recipients,
                                    mode=os.stat(local).st_mode & 0o777 if os.name != "nt" else None))
            out.append((blob, in_tree))
        return out

    def put(self, local: str | Path, remote: str) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="dbabrain_sealed_put_") as tmp:
            [(source, target)] = self._sealed_pairs([(Path(local), remote)], Path(tmp))
            return self._inner.put(source, target)

    def put_files(self, pairs: Iterable[tuple[Path, str]], *,
                  on_file: Callable[[Path, str], None] | None = None) -> None:
        pairs = [(Path(local), str(remote)) for local, remote in pairs]
        with tempfile.TemporaryDirectory(prefix="dbabrain_sealed_put_") as tmp:
            sealed = self._sealed_pairs(pairs, Path(tmp))
            told = {str(source): original for (source, _t), original in zip(sealed, pairs)}

            def _say(source: Path, _target: str) -> None:
                if on_file is not None:
                    local, remote = told[str(source)]
                    on_file(local, remote)

            self._inner.put_files(sealed, on_file=_say)

    def put_tree(self, local_dir: Path, remote_dir: str, *,
                 on_file: Callable[[Path, str], None] | None = None) -> None:
        base = Path(local_dir)
        self.put_files([(path, f"{remote_dir.rstrip('/')}/{path.relative_to(base).as_posix()}")
                        for path in sorted(base.rglob("*")) if path.is_file()], on_file=on_file)

    def put_bytes(self, content: bytes, remote: str) -> None:
        mapped = self.file(remote)
        if mapped is None:
            return self._inner.put_bytes(content, remote)
        relative, in_tree, sealed = mapped
        if sealed:
            content = T.seal(content, relative=relative, recipients=self.manifest.recipients, mode=None)
        else:
            content = self.keep_identity(content)
        return self._inner.put_bytes(content, in_tree)


def worker_host(client: Any, *, remote_dir: str, passphrase: Callable[[], str] | None = None) -> Any:
    """``client`` itself for a worker that keeps its files clear; a :class:`SealedWorkerHost` for a sealed one."""
    manifest = read_manifest(client, remote_dir)
    if manifest is None:
        return client
    return SealedWorkerHost(client, remote_dir=remote_dir, manifest=manifest,
                            **({"passphrase": passphrase} if passphrase else {}))


def is_sealed(client: Any) -> bool:
    return bool(getattr(client, "sealed", False) is True)
