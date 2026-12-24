"""A sealed worker's daemon: its files open into memory at unlock, and stay sealed on disk (2.0.0).

The rule: *on the worker the json files, the data, the secrets, even the sql, py, metric sql files
must all be encrypted*; and *the key in RAM so the worker can run is fine - once dbabrain is stopped
nothing shows*. A node whose environment names ``DBABRAIN_SEALED_TREE`` keeps its files only in the
sealed tree (``lib.sealed_tree``) on disk; ``data/``, ``assets/`` and ``runtime/`` are ``tmpfs``
mounts, empty until the daemon is unlocked. So:

1. **Before anything**, :func:`prepare` refuses a clear folder that is not in memory - a clear file
   would land on a disk, the one thing this exists to prevent - and puts the secret store (already
   sealed by the passphrase) where the unlock looks for it.
2. **At unlock**, :func:`open_into_memory` takes the tree's identity from the store and opens every
   sealed file to its place: every reader - ``data/*.json``, an ``assets/tasks/*.py`` run by path - is
   unchanged, the files only live in RAM. ``config.json`` is read after this, not before.
3. **Every write goes through** to the tree in the writer's own call (``lib.json_io``); each pass
   :class:`Backstop` compares the clear files with what it last saw and seals a change a writer made
   around that function - said as a warning, never silently.

A restart or a reboot empties the memory: the daemon is locked again, and no clear byte is anywhere.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from dbabrain.lib import sealed_tree as T
from dbabrain.lib.secret_text import load_secret_text

#: How often the backstop walks the clear tree: a write around the shared writer is sealed within this.
BACKSTOP_SECONDS = 10.0


class SealedNodeError(T.SealedTreeError):
    """A sealed node that cannot start safely: nothing was opened."""


def _mounts() -> str:
    try:
        return Path("/proc/mounts").read_text(encoding="utf-8")
    except OSError:
        return ""


def prepare(tree: Path, *, mounts_text: str | None = None, platform: str | None = None) -> list[str]:
    """Refuse a clear tree on a disk; put the raw files (the secret store) in place. Their names."""
    if not tree.is_dir():
        raise SealedNodeError(f"{T.SEALED_TREE_ENV_VAR} names {tree}, which is not a folder")
    T.load_manifest(tree)
    if (platform or sys.platform).startswith("linux"):
        on_disk = T.not_in_memory(tree.parent, _mounts() if mounts_text is None else mounts_text)
        if on_disk:
            raise SealedNodeError(
                f"{', '.join(on_disk)} under {tree.parent} {'is' if len(on_disk) == 1 else 'are'} not a tmpfs: a "
                "sealed node opens its files into memory only - mount them as tmpfs in the compose file")
    return T.copy_raw_files(tree)


def identity_of(tree: Path, *, data_dir: Path, passphrase: str | None) -> str:
    """The tree's private identity, from the store - held in this process's memory only."""
    manifest = T.load_manifest(tree)
    identity = load_secret_text(data_dir, key=passphrase).get(manifest.identity_ref, "")
    if not identity:
        raise SealedNodeError(f"the store holds no {manifest.identity_ref}: this node's tree cannot be opened here")
    return identity


def open_into_memory(tree: Path, *, data_dir: Path, passphrase: str | None) -> dict[str, str]:
    """Every sealed file opened to its place; ``{relative: sha256}``."""
    return T.open_tree(tree, identity_of(tree, data_dir=data_dir, passphrase=passphrase))


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sig(path: Path | str) -> tuple[int, int, int] | None:
    """What says a file changed: inode, mtime in ns, size. Not the mtime alone - it moves in ticks of a few
    milliseconds (ext4, NTFS), and two writes inside one tick look the same; an atomic replace (every
    writer here, and every tree file) always brings a new inode."""
    try:
        found = os.stat(path)
    except OSError:
        return None
    return (found.st_ino, found.st_mtime_ns, found.st_size)


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return -1.0


#: The most a pass seals in place, so the daemon's loop is never held for long: what a node held before
#: 2.0 (93 GB on one) is the migration's (``sealed-file seal-in-place``), not one pass's.
IN_PLACE_BUDGET_BYTES = 256 * 1024 * 1024


@dataclass
class InPlaceSealer:
    """Seals, each pass, what the report writers and the log rotation left clear: every file of
    :data:`lib.sealed_tree.IN_PLACE_FOLDERS` and every archived day under ``logs/``, once still for
    :attr:`settle_seconds`. A file known sealed is skipped by its signature - a ``stat`` each, 22,000 pages.
    Sealing needs only the public keys; nothing here can open what it seals."""

    tool_root: Path
    recipients: tuple[str, ...]
    settle_seconds: float = 2.0
    budget_bytes: int = IN_PLACE_BUDGET_BYTES
    wall: Callable[[], float] = time.time
    #: ``{relative: signature}`` of files seen sealed.
    known: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    every_seconds: float = BACKSTOP_SECONDS
    _last: float = -1e18

    def run(self, *, now: Callable[[], float] = time.monotonic, force: bool = False) -> dict[str, list[str] | int]:
        if not force and now() - self._last < self.every_seconds:
            return {"sealed": [], "failed": [], "left": 0}
        self._last = now()
        sealed: list[str] = []
        failed: list[str] = []
        left = 0
        spent = 0
        wall_now = self.wall()
        for name, relative in T.in_place_names(self.tool_root):
            signature = _sig(name)
            if signature is None or self.known.get(relative) == signature:
                continue
            path = Path(name)
            try:
                if path.stat().st_mtime > wall_now - self.settle_seconds:
                    continue
                if T.file_is_sealed(path):
                    self.known[relative] = signature
                    continue
                if spent >= self.budget_bytes:
                    left += 1
                    continue
                if T.seal_in_place(path, relative=relative, recipients=self.recipients):
                    spent += signature[2]
                    sealed.append(relative)
                    after = _sig(path)
                    if after is not None:
                        self.known[relative] = after
            except OSError as exc:
                failed.append(f"{relative}: {exc}")
            except T.SealedTreeError as exc:
                failed.append(f"{relative}: {exc}")
        return {"sealed": sealed, "failed": failed, "left": left}


@dataclass
class Backstop:
    """Keeps memory and the tree the same while the daemon runs.

    - **A file that arrived in the tree** - pushed by the master (``deploy --type config``), sealed for
      this node - is opened into memory, as a deploy without ``--merge`` does - unless memory changed
      since the last pass: a write here then wins, is sealed, and is said (``kept``).
    - **A clear file changed around the shared writer** is sealed, and said.
    - **A clear file gone from memory** is said; it stays sealed.

    Content decides, not times: a tree file and a clear file are the same when their SHA-256 are (the
    identity opens the tree file). A file touched in the last :attr:`settle_seconds` - an upload or a
    write still under way - waits for the next pass.
    """

    tree: Path
    #: The tree's identity, to open what arrives and to compare; empty: arrivals wait for the next unlock.
    identity: str = ""
    #: ``{relative: (sha256, clear file's signature)}`` as last seen in memory (:func:`_sig`).
    seen: dict[str, tuple[str, tuple[int, int, int] | None]] = field(default_factory=dict)
    #: ``{relative: tree file's signature}`` as last seen in the tree.
    tree_seen: dict[str, tuple[int, int, int] | None] = field(default_factory=dict)
    every_seconds: float = BACKSTOP_SECONDS
    #: A file younger than this is still being written: left to the next pass. 0 for a last pass after
    #: everything stopped (the one-off runner).
    settle_seconds: float = 2.0
    wall: Callable[[], float] = time.time
    _last: float = 0.0

    def _tree_file(self, relative: str) -> Path:
        return self.tree / (relative if relative in T.RAW_FILES else f"{relative}{T.SUFFIX}")

    def _stable(self, path: Path) -> tuple[int, int, int] | None:
        """``path``'s signature when it has been still for a second - a later write then lands in a later
        tick, so an equal signature means equal bytes; ``None`` (compare the bytes next time) otherwise."""
        signature = _sig(path)
        if signature is None or self.wall() - signature[1] / 1e9 <= 1.0:
            return None
        return signature

    def _settling(self, mtime: float) -> bool:
        return self.settle_seconds > 0 and self.wall() - mtime < self.settle_seconds

    def _tree_sha(self, relative: str) -> str | None:
        """The SHA-256 of what the tree holds for ``relative``; ``None`` when there is none or it does not open."""
        if not self._tree_file(relative).is_file():
            return None
        if relative in T.RAW_FILES:
            return _sha(self._tree_file(relative))
        if not self.identity:
            return None
        try:
            return hashlib.sha256(T.open_one(self.tree, relative, self.identity)[0]).hexdigest()
        except Exception:  # noqa: BLE001 - a file that does not open is not the same as memory.
            return None

    def remember(self, opened: dict[str, str]) -> None:
        root = self.tree.parent
        for relative, sha in opened.items():
            clear = T.clear_path(root, relative)
            if clear.is_file():
                self.seen[relative] = (sha, self._stable(clear))
            self.tree_seen[relative] = _sig(self._tree_file(relative))

    def _changed_here(self, relative: str, clear: Path) -> bool:
        """Whether memory holds a write made since the last pass saw this file."""
        if not clear.is_file():
            return False
        known = self.seen.get(relative)      # the bytes, always: memory is about to be replaced
        return not known or _sha(clear) != known[0]

    def _arrivals(self, found: dict[str, list[str]]) -> None:
        root = self.tree.parent
        for relative, path in T.tree_files(self.tree):
            mtime = _sig(path)
            if self.tree_seen.get(relative) == mtime or self._settling(_mtime(path)):
                continue
            try:
                data, mode = T.open_one(self.tree, relative, self.identity)
                if relative in T.RAW_FILES:
                    json.loads(data.decode("utf-8"))     # a store still being uploaded is not taken
            except Exception as exc:  # noqa: BLE001 - one file that does not open stops nothing else.
                found["refused"].append(f"{relative}: {str(exc)[:200]}")
                self.tree_seen[relative] = mtime
                continue
            sha = hashlib.sha256(data).hexdigest()
            clear = T.clear_path(root, relative)
            if clear.is_file() and _sha(clear) == sha:
                # Written through by a writer here: memory already holds it.
                self.tree_seen[relative] = mtime
                self.seen[relative] = (sha, self._stable(clear))
                continue
            if self._changed_here(relative, clear):
                # A write here since the last pass: it wins; the pass below seals it (or waits for it).
                self.tree_seen[relative] = mtime
                known = self.seen.get(relative)
                self.seen[relative] = (known[0] if known else "", None)     # the pass below compares the bytes
                found["kept"].append(relative)
                continue
            self.tree_seen[relative] = mtime
            T.put_clear(root, relative, data, mode=mode)
            self.seen[relative] = (sha, self._stable(clear))
            found["arrived"].append(relative)

    def run(self, *, now: Callable[[], float] = time.monotonic, force: bool = False) -> dict[str, list[str]]:
        """``{"arrived", "kept", "sealed", "gone", "refused"}``: what it opened from the tree, an arrival a
        write here won over, what it had to seal, what is gone from memory (still sealed - a file leaves
        the tree only from the master), and a tree file that does not open."""
        found: dict[str, list[str]] = {"arrived": [], "kept": [], "sealed": [], "gone": [], "refused": []}
        if not force and now() - self._last < self.every_seconds:
            return found
        self._last = now()
        if self.identity:
            self._arrivals(found)
        root = self.tree.parent
        present = set(T.clear_files(root))
        for relative in sorted(present):
            clear = T.clear_path(root, relative)
            signature = _sig(clear)
            mtime = _mtime(clear)
            known = self.seen.get(relative)
            if known and known[1] is not None and known[1] == signature:
                continue
            signature = self._stable(clear)
            sha = _sha(clear)
            if known and known[0] == sha:
                self.seen[relative] = (sha, signature)
                continue
            in_tree = self._tree_file(relative)
            if self.identity or relative in T.RAW_FILES:
                same = self._tree_sha(relative) == sha
            else:
                same = in_tree.is_file() and _mtime(in_tree) >= mtime
            if same:
                # The writer sealed it in its own call (lib.json_io): nothing to say.
                self.seen[relative] = (sha, signature)
                self.tree_seen[relative] = _sig(in_tree)
                continue
            if self._settling(mtime):
                continue                         # its writer may be sealing it right now
            T.seal_into(self.tree, relative, clear.read_bytes(), mode=os.stat(clear).st_mode & 0o7777)
            self.seen[relative] = (sha, signature)
            self.tree_seen[relative] = _sig(in_tree)
            found["sealed"].append(relative)
        gone = sorted(set(self.seen) - present)
        for relative in gone:
            self.seen.pop(relative, None)
        found["gone"] = gone
        return found


def main(argv: list[str] | None = None) -> int:
    """``python -m dbabrain.jobs.sealed_node <command...>``: one command run on the sealed tree.

    For a container that is not the daemon's - ``deploy-code``'s ``upgrade-config`` and ``sync-config``
    in the new image, before its daemon starts. Its ``tmpfs`` folders are empty: this opens the tree
    into them with the passphrase the run was handed, runs the command (whose writes go through), seals
    anything changed around the shared writer, and answers the command's exit code. On a node with no
    tree it only runs the command.
    """
    import subprocess

    from dbabrain.lib.secret_text import resolve_key

    command = list(sys.argv[1:] if argv is None else argv)
    if not command:
        print("usage: python -m dbabrain.jobs.sealed_node <command...>", file=sys.stderr)
        return 2
    tree = T.tree_from_env()
    if tree is None:
        return subprocess.run(command, check=False).returncode
    try:
        prepare(tree)
        data_dir = tree.parent / "data"     # the tool root is the tree's parent
        identity = identity_of(tree, data_dir=data_dir, passphrase=resolve_key() or None)
        backstop = Backstop(tree, identity=identity, settle_seconds=0)   # the last pass: nothing else writes
        backstop.remember(T.open_tree(tree, identity))
    except Exception as exc:  # noqa: BLE001 - said and refused: nothing ran on a tree half open.
        print(f"ERROR: the sealed tree could not be opened: {exc}", file=sys.stderr)
        return 3
    code = subprocess.run(command, check=False).returncode
    late = backstop.run(force=True)["sealed"]
    if late:
        print(f"WARNING: sealed after the command, written around lib.json_io: {', '.join(late)}", file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
