"""What build of dbabrain a process runs - the files of the package it imported, measured (2.4.0.1, layer 3).

dbabrain.dev records which build each registered node runs, and the operator's master compares it with the published
release of the version the node states (the operator, 2026-12-18: *record the build only* - nothing is refused because
of it). So
the node measures what it actually runs, not what an install says it holds: the dist-info ``RECORD`` is a claim -
editing a file and its line in ``RECORD`` costs nothing - and it lists install-dependent scripts besides.

The canonical text, ``dbabrain-build/1`` - built the same way from a published wheel by :func:`wheel_files` (the
master's ``connector/compare_builds.py``), and held to ``tests/fixtures/build_digest_vector.json``::

    dbabrain-build/1\\n
    <path>\\t<size>\\t<sha256>\\n      one line per file

* ``<path>`` is the posix path from the package's parent, so it starts ``dbabrain/`` - the name a wheel stores the
  file under, which is how the comparison names the files that differ;
* lines are sorted by the path's UTF-8 bytes - one order on every platform and in every language;
* exact bytes, no line endings normalised: a CRLF checkout and an LF wheel are two builds, and saying so is the point;
* every regular file counts except one with a ``__pycache__`` component - bytecode Python writes for itself, which
  differs by interpreter; a ``.pyc`` outside ``__pycache__`` is a file someone put there, and counts;
* a symbolic link is refused by name, never followed: what it points at is outside the package and can change under
  it.

The digest is the SHA-256 (hex) of the text in UTF-8. Known limit, said in ``docs/security.md``: a changed ``.pyc``
in ``__pycache__`` beside an intact source file is loaded by Python and not measured here.
"""

from __future__ import annotations

import ast
import hashlib
import io
import os
import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path

from dbabrain.lib.errors import Refused
from dbabrain.lib.paths import PACKAGE_DIR

FORMAT = "dbabrain-build/1"
#: The first component of every path in the text: the package's own name, as a wheel stores it.
PACKAGE = "dbabrain"
#: A path component that is never measured - Python's own bytecode cache.
SKIPPED_DIR = "__pycache__"
#: Where a tree states its version (``lib/version.py``, the one source - ``bump-version`` writes it).
VERSION_FILE = ("lib", "version.py")


class BuildDigestError(Refused):
    """A tree that cannot be measured as a build - a link, a name the text cannot carry, no version - named."""


@dataclass(frozen=True)
class BuildDigest:
    """One build: its digest, the version its tree states, and every file measured as ``(path, size, sha256)``."""

    digest: str
    version: str
    files: tuple[tuple[str, int, str], ...]

    @property
    def file_count(self) -> int:
        return len(self.files)

    def as_dict(self, *, with_files: bool = False) -> dict:
        out = {"digest": self.digest, "version": self.version, "file_count": self.file_count}
        if with_files:
            out["files"] = [list(item) for item in self.files]
        return out


def canonical_text(files: list[tuple[str, int, str]] | tuple[tuple[str, int, str], ...]) -> str:
    """The ``dbabrain-build/1`` text of a set of files, sorted here - a caller's order never changes the digest."""
    ordered = sorted(files, key=lambda item: item[0].encode("utf-8"))
    return FORMAT + "\n" + "".join(f"{path}\t{int(size)}\t{sha}\n" for path, size, sha in ordered)


def digest_of(files: list[tuple[str, int, str]] | tuple[tuple[str, int, str], ...]) -> str:
    return hashlib.sha256(canonical_text(files).encode("utf-8")).hexdigest()


def _files(package_dir: Path) -> list[tuple[str, int, str]]:
    found: list[tuple[str, int, str]] = []
    pending = [(package_dir, PACKAGE)]
    while pending:
        folder, prefix = pending.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                path = f"{prefix}/{entry.name}"
                if entry.is_symlink():
                    raise BuildDigestError(f"{path} is a symbolic link - a build is measured from its own files "
                                           "only, never through a link; no build was measured.")
                if entry.is_dir(follow_symlinks=False):
                    if entry.name != SKIPPED_DIR:
                        pending.append((Path(entry.path), path))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    raise BuildDigestError(f"{path} is neither a file nor a folder - no build was measured.")
                if any(ch in entry.name for ch in "\t\n\r"):
                    raise BuildDigestError(f"{path!r} holds a tab or a line break, which the {FORMAT} text "
                                           "cannot carry - no build was measured.")
                data = Path(entry.path).read_bytes()
                found.append((path, len(data), hashlib.sha256(data).hexdigest()))
    return found


def _version(package_dir: Path) -> str:
    """The version the tree itself states - read from its ``lib/version.py``, not imported (it may be another tree)."""
    source = package_dir.joinpath(*VERSION_FILE)
    if not source.is_file():
        raise BuildDigestError(f"{source} is not there - a tree with no lib/version.py is not a dbabrain build.")
    for node in ast.parse(source.read_text(encoding="utf-8")).body:
        if (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets)
                and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            return node.value.value
    raise BuildDigestError(f"{source} states no __version__ = \"...\" - a build without a version is not measured.")


def measure(package_dir: str | Path) -> BuildDigest:
    """The build a ``dbabrain/`` folder holds. Refused by name when it is not a folder or cannot be measured whole."""
    root = Path(package_dir)
    if root.is_symlink():
        raise BuildDigestError(f"{root} is a symbolic link - a build is measured from its own files only.")
    if not root.is_dir():
        raise BuildDigestError(f"{root} is not a folder - there is no package there to measure.")
    files = _files(root)
    ordered = tuple(sorted(files, key=lambda item: item[0].encode("utf-8")))
    return BuildDigest(digest=digest_of(ordered), version=_version(root), files=ordered)


_RUNNING: BuildDigest | None = None


def running() -> BuildDigest:
    """The build this process runs, measured once: the code a process has loaded does not change under it."""
    global _RUNNING
    if _RUNNING is None:
        _RUNNING = measure(PACKAGE_DIR)
    return _RUNNING


def wheel_files(wheel: bytes) -> tuple[tuple[str, int, str], ...]:
    """The ``dbabrain/`` files of a wheel's bytes, measured as :func:`measure` measures a tree - so a node running the
    published wheel states exactly its digest. The wheel's dist-info, its folder entries and any ``__pycache__`` are
    not the package and are left out; a link or a name the text cannot carry is refused by name, never read past."""
    found: list[tuple[str, int, str]] = []
    try:
        archive = zipfile.ZipFile(io.BytesIO(wheel))
    except zipfile.BadZipFile as exc:
        raise BuildDigestError(f"the wheel is not a ZIP file ({exc}) - no build was measured.") from None
    with archive:
        for info in archive.infolist():
            parts = info.filename.split("/")
            if info.is_dir() or parts[0] != PACKAGE or len(parts) < 2 or SKIPPED_DIR in parts:
                continue
            if "" in parts or any(ch in info.filename for ch in "\t\n\r"):
                raise BuildDigestError(f"the wheel holds {info.filename!r}, a name the {FORMAT} text cannot carry - no "
                                       "build was measured.")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise BuildDigestError(f"the wheel holds {info.filename} as a symbolic link - a build is measured "
                                       "from its own files only; no build was measured.")
            data = archive.read(info)
            found.append((info.filename, len(data), hashlib.sha256(data).hexdigest()))
    return tuple(sorted(found, key=lambda item: item[0].encode("utf-8")))


def differing_files(stated, published) -> list[str]:
    """The paths whose size or SHA-256 differ, or that one side holds and the other does not - in the text's order."""
    theirs = {path: (int(size), sha) for path, size, sha in stated}
    ours = {path: (int(size), sha) for path, size, sha in published}
    return sorted((path for path in theirs.keys() | ours.keys() if theirs.get(path) != ours.get(path)),
                  key=lambda path: path.encode("utf-8"))
