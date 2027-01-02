"""``metrics own-files``: the metric files a node keeps of its own, what each does to the package's, and the way to take one out (2.11).

A file under ``assets/metrics/`` is read in the place of the package's of the same path (``lib.paths.resolve_tool_path``). That is what it is
for, and it goes on after its reason has gone: twenty files stood on this estate on 2026-12-26 that said what the package said, and each would
have hidden the next mend of it. On a sealed node no command took one out: the clear file is in memory, and its sealed twin brings it back.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Sequence

from dbabrain.lib import errors, sealed_tree
from dbabrain.lib.paths import TOOL_ROOT, builtin_asset_root

#: What a file of the node is to the package's of the same path.
OWN, SAME, COMMENTS, HIDES = "own", "same", "comments", "hides"
_SAID = {OWN: "the package has none by this name", SAME: "says what the package's says", COMMENTS: "differs from the package's in comments alone",
         HIDES: "stands in front of the package's, which says something else"}
#: How a line that is only a comment begins, by the file's kind.
_COMMENT = {".sql": "--", ".sh": "#", ".ps1": "#", ".py": "#", ".vbs": "'"}


def _code(path: Path) -> list[str]:
    """The lines of a file that are more than a comment, each without the blanks around it."""
    text = path.read_bytes().decode("utf-8-sig", "replace")
    if path.suffix == ".sql" and "'" not in "".join(re.findall(r"/\*.*?\*/", text, re.S)):
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    marker = _COMMENT.get(path.suffix)
    lines = (line.strip() for line in text.splitlines())
    return [line for number, line in enumerate(lines) if line and not (marker and line.startswith(marker) and not (number == 0 and line.startswith("#!")))]


def survey(tool_root: Path | None = None) -> list[dict[str, str]]:
    """Each file under ``assets/metrics/`` with what it is to the package's: ``{path, state}``, in the order of their paths."""
    folder, package = (tool_root or TOOL_ROOT) / "assets" / "metrics", builtin_asset_root("metrics")
    found = []
    for path in sorted(folder.rglob("*")) if folder.is_dir() else []:
        if not path.is_file() or path.name.startswith(".") or path.suffix == ".lock":
            continue
        relative = path.relative_to(folder).as_posix()
        shipped = package / relative
        if not shipped.is_file():
            state = OWN
        elif path.read_bytes().replace(b"\r\n", b"\n") == shipped.read_bytes().replace(b"\r\n", b"\n"):
            state = SAME
        else:
            state = COMMENTS if _code(path) == _code(shipped) else HIDES
        found.append({"path": relative, "state": state})
    return found


def hiding(found: Sequence[dict[str, str]]) -> str:
    """One line for a deploy, or nothing: the files that keep what the new package says from being run."""
    names = [item["path"] for item in found if item["state"] == HIDES]
    return (f"{len(names)} metric file(s) of this node stand in front of the package's, which say something else: {', '.join(names)} - "
            "`dbabrain metrics own-files` lists them, and takes one out" if names else "")


def remove(paths: Sequence[str], *, apply: bool, also_different: bool = False, tool_root: Path | None = None) -> list[dict[str, Any]]:
    """Take files out of ``assets/metrics/``, so that the package's are read: every one of them, or none.

    One that says something else goes only by ``also_different``, and one the package does not have never: a metric that names it would have
    nothing to run. On a sealed node its sealed twin goes with it.
    """
    root = tool_root or TOOL_ROOT
    states = {item["path"]: item["state"] for item in survey(root)}
    asked = [str(path).replace("\\", "/").removeprefix("assets/metrics/") for path in paths]
    problems = []
    for path in asked:
        state = states.get(path)
        if state is None:
            problems.append(f"{path} is not under assets/metrics/")
        elif state == OWN:
            problems.append(f"{path}: {_SAID[OWN]}, so a metric that names it would have nothing to run")
        elif state == HIDES and not also_different:
            problems.append(f"{path} {_SAID[HIDES]}: keep it, or say --also-different")
    if problems:
        raise errors.Refused("; ".join(problems) + ". Nothing was taken out.")
    done = []
    for path in dict.fromkeys(asked):
        if apply:
            file = root / "assets" / "metrics" / path
            file.unlink()
            sealed_tree.forget(file)
        done.append({"path": path, "state": states[path], "removed": apply})
    return done


def said(state: str) -> str:
    return _SAID[state]
