"""A collector of an inventory that was changed says whether it lists another way now.

Two reads of an inventory are compared, and what differs is told as a change of the host. On 2026-12-30 a collector began to give some
programs a row of their own: 595 changes on 70 hosts, and no host had changed. The comparison leaves a section out when its name in the
row ``sections`` carries another number than at the read before (``dynamic@2``) - and nobody remembers to raise a number.

So the code of every such collector is on record here, by its print, beside the sections it states. One that was changed fails this test
until somebody has answered: does it add, drop, name or value a row otherwise on a host that did not change? Then the number of that section is raised (a
collector that states no ``sections`` yet starts to). Either way it is put on record again:

    .venv/Scripts/python.exe tests/metrics/test_an_inventory_that_lists_another_way_says_so.py --write
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RECORD = REPO / "tests" / "fixtures" / "inventory_listings.json"
CATALOGUE = REPO / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
COLLECTORS = REPO / "dbabrain" / "metrics" / "collectors"
COMPARES = "store/inventory_change.py"
_COMMENT = {".ps1": "#", ".sh": "#", ".sql": "--", ".vbs": "'"}


def _files(metric: dict) -> list[str]:
    return sorted({one["file"] for one in [metric, *metric.get("variants", [])] if one.get("file")})


def _on_record() -> dict[str, dict[str, str]]:
    metrics = {metric["metric_code"]: metric for metric in json.loads(CATALOGUE.read_text(encoding="utf-8"))["metrics"]}
    sources = {metric["store_reads"]["metric_code"] for metric in metrics.values() if COMPARES in _files(metric)}
    found = {}
    for file in sorted({file for code in sources for file in _files(metrics[code])}):
        text = (COLLECTORS / file).read_text(encoding="utf-8")
        mark = _COMMENT[Path(file).suffix]
        # A remark or a blank line lists nothing.
        code = [" ".join(line.split()) for line in text.splitlines() if line.strip() and not line.strip().startswith(mark)]
        stated = re.search(r"""["']sections["'],? +["']([a-z0-9_@|]+)""", text)
        found[file] = {"sections": stated.group(1) if stated else "none stated",
                       "code": hashlib.sha256("\n".join(code).encode("utf-8")).hexdigest()[:16]}
    return found


def test_a_changed_collector_of_an_inventory_was_asked_whether_it_lists_another_way():
    recorded, now = json.loads(RECORD.read_text(encoding="utf-8")), _on_record()
    assert now, "the catalogue names no inventory that is compared: this test reads it wrongly"
    changed = [file for file in now if recorded.get(file) != now[file]]
    assert not changed and set(recorded) == set(now), (
        f"{', '.join(changed) or 'the list of inventories'} changed: raise the number of each section it lists otherwise (dynamic@2) or leave it, "
        "then put it on record with --write (the head of this file)")


if __name__ == "__main__" and "--write" in sys.argv:
    RECORD.write_text(json.dumps(_on_record(), indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(_on_record())} collectors on record")
