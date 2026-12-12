"""Switch metric definitions on or off in one call - every copy that is in step (2.1, G-16).

Switching INSTANCE_CLOCK back on meant the same hand edit in three files: the node's
``data/metric_definitions.json``, ``data/metric_definitions.example.json`` beside it, and the catalogue the
package ships (``dbabrain/metrics/catalogue/``). Miss one and the next install, or the next ``init``, brings the
old flag back.

The node's own file is always the one written - it is what this node collects by. The other two are written
only where they belong to this tree and agree with it: the example when it sits in the same data folder, the
shipped catalogue only in a source checkout (never inside an installed package - see
:func:`dbabrain.lib.paths.is_installed_package_root`), and each only when it held, for every metric asked, the
same flag the node held before. A copy that already differed was left different on purpose, or by a mistake
worth seeing: it is named under ``left``, never overwritten.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dbabrain.lib.errors import RequestError
from dbabrain.lib.json_io import atomic_write_text
from dbabrain.lib.paths import is_installed_package_root, resolve_data_dir

DEFINITIONS_FILE = "metric_definitions.json"
EXAMPLE_FILE = "metric_definitions.example.json"
#: The catalogue the package ships - the copy ``init`` lays down on a new node.
SHIPPED_CATALOGUE = Path(__file__).resolve().parent / "catalogue" / DEFINITIONS_FILE
FIELDS = frozenset({"metric_codes", "active"})

USAGE = """\
definition-active '<json>' - switch metric definitions on or off, in every copy that is in step (2.1, G-16).

  {"metric_codes": ["INSTANCE_CLOCK"], "active": true}

Writes this node's data/metric_definitions.json. Also writes data/metric_definitions.example.json and, in a
source checkout, the catalogue the package ships - each only when it held the same flag as the node before
the call; a copy that differed is named under `left`, not overwritten.
"""


class DefinitionActiveError(RequestError):
    """The request cannot be carried out; nothing was written."""


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _flags(document: dict[str, Any], codes: list[str]) -> dict[str, list[bool]]:
    found: dict[str, list[bool]] = {code: [] for code in codes}
    for metric in document.get("metrics") or []:
        if isinstance(metric, dict) and metric.get("metric_code") in found:
            found[metric["metric_code"]].append(bool(metric.get("active")))
    return found


def _switched(document: dict[str, Any], codes: list[str], active: bool) -> dict[str, Any]:
    for metric in document.get("metrics") or []:
        if isinstance(metric, dict) and metric.get("metric_code") in codes:
            metric["active"] = active
    return document


def _write(path: Path, document: dict[str, Any]) -> None:
    # The files are kept as json.dumps(indent=2, ensure_ascii=False) writes them: one rewrite is one
    # changed line per flag, not a reformatted catalogue.
    atomic_write_text(path, json.dumps(document, indent=2, ensure_ascii=False) + "\n")


def set_definitions_active(request: dict[str, Any] | None, *, data_dir: str | Path | None = None,
                           catalogue: Path | None = None) -> dict[str, Any]:
    payload = dict(request or {})
    unknown = sorted(set(payload) - FIELDS)
    if unknown:
        raise DefinitionActiveError(f"unknown field(s) {unknown}; definition-active takes {sorted(FIELDS)}. "
                                    "Nothing was written.")
    active = payload.get("active")
    if not isinstance(active, bool):
        raise DefinitionActiveError("active is required: true or false. Nothing was written.")
    codes = payload.get("metric_codes")
    if (not isinstance(codes, list) or not codes
            or not all(isinstance(code, str) and code.strip() for code in codes)):
        raise DefinitionActiveError("metric_codes is required: a list of metric codes. Nothing was written.")
    codes = list(dict.fromkeys(code.strip() for code in codes))

    folder = Path(data_dir) if data_dir is not None else resolve_data_dir()
    node_path = folder / DEFINITIONS_FILE
    if not node_path.is_file():
        raise DefinitionActiveError(f"{node_path} is not there: this node has no metric definitions to switch.")
    node = _read(node_path)
    before = _flags(node, codes)
    missing = sorted(code for code, flags in before.items() if not flags)
    if missing:
        raise DefinitionActiveError(f"no definition named {missing} in {node_path}. Nothing was written.")

    copies: list[tuple[str, Path]] = []
    example = folder / EXAMPLE_FILE
    if example.is_file():
        copies.append(("example", example))
    shipped = Path(catalogue) if catalogue is not None else SHIPPED_CATALOGUE
    if shipped.is_file() and not is_installed_package_root(shipped.parent):
        copies.append(("catalogue", shipped))

    planned: list[tuple[str, Path, dict[str, Any]]] = [("node", node_path, node)]
    left: list[dict[str, str]] = []
    for role, path in copies:
        document = _read(path)
        theirs = _flags(document, codes)
        if theirs == before:
            planned.append((role, path, document))
        else:
            differ = sorted(code for code in codes if theirs.get(code) != before[code])
            left.append({"copy": role, "file": str(path),
                         "why": f"it did not hold the node's flag for {differ} before this call"})

    changed = sorted(code for code, flags in before.items() if any(flag != active for flag in flags))
    written: list[dict[str, str]] = []
    for role, path, document in planned:
        if changed:
            _write(path, _switched(document, codes, active))
        written.append({"copy": role, "file": str(path)})
    return {"active": active, "metric_codes": codes, "changed": changed,
            "files_written": written if changed else [], "in_step": [w["copy"] for w in written], "left": left}
