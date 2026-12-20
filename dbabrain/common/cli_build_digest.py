"""``build-digest`` - which build of dbabrain this is: the files of its package, measured (2.4.0.1, layer 3).

Plumbing only: :mod:`dbabrain.lib.build_digest` measures, :mod:`dbabrain.lib.response` shapes the answer. It reads
nothing but the package's own files - no store, no configuration, no secret - so it answers the same on an empty
root (R09), in a fresh image before it is switched to, or by hand on any tree.
"""

from __future__ import annotations

import sys
import time
from typing import Any

from dbabrain.lib import build_digest, errors, response

USAGE = """\
Usage: python -m dbabrain.common.cli build-digest '<json>'|@file|-

Measure a build of dbabrain: every file of the package (Python's __pycache__ left out), its size and sha256, in the
dbabrain-build/1 text, and the SHA-256 of that text - the digest this node states to dbabrain.dev when it registers
and at each status ask. dbabrain.dev records it as stated, and its operator compares it with the published release
of the stated version; nothing is refused because of it.

  {}                                   // the package this command runs from
  {"package_dir": "/app/tools/dbabrain/dbabrain",  // another tree: an unpacked wheel, an image's copy
   "with_files": true}                 // and every file measured, as [path, size, sha256]

data: {"digest", "version" (the tree's own lib/version.py), "file_count", "package_dir"} - with with_files also
      "files". A symbolic link anywhere in the package is refused by name, never followed.
"""


def run(operation: str, argv: list[str], *, read_request: Any) -> int:
    if not argv or argv[0] in {"-h", "--help"}:
        print(USAGE)
        return 0 if argv else 2
    if len(argv) > 1:
        return response.emit(response.fail(
            operation, f"{operation} takes one JSON payload; got {len(argv)} arguments."))

    request, code = read_request(argv[0], USAGE)
    if request is None:
        return code

    started = time.monotonic()
    package_dir = request.get("package_dir")
    with_files = request.get("with_files", False)
    if package_dir is not None and (not isinstance(package_dir, str) or not package_dir.strip()):
        return response.emit(response.fail(operation, "package_dir, when given, names a folder.",
                                           kind=errors.KIND_REQUEST))
    if not isinstance(with_files, bool):
        return response.emit(response.fail(operation, "with_files is true or false.", kind=errors.KIND_REQUEST))
    try:
        build = build_digest.measure(package_dir) if package_dir else build_digest.running()
    except build_digest.BuildDigestError as exc:
        return response.emit(response.fail(operation, str(exc), kind=errors.kind_of(exc)))

    data: dict[str, Any] = {"digest": build.digest, "version": build.version, "file_count": build.file_count,
                            "package_dir": str(package_dir or build_digest.PACKAGE_DIR)}
    if with_files:
        data["files"] = [list(item) for item in build.files]
    return response.emit(response.ok(
        operation,
        message=f"Build {build.digest[:12]}... (stated version {build.version}): {build.file_count} file(s) measured.",
        data=data,
        metrics={"duration_ms": int((time.monotonic() - started) * 1000)},
    ))
