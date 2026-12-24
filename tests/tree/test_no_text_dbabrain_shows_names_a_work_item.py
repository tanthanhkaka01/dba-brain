"""No text of the shipped package names a work item of the people who build it, a plan or audit of theirs, or who asked.

Why it matters: the sweep of ended runs wrote *Closed by the sweep of ended runs (1.506, 2.7.0.4)* into the error of the
run it closed, and the restore page printed it. A DBA who reads the page has no list where 1.506 is written; the number
reads as a version, an error code or a server's build, and says nothing of what happened. The same numbers stood in
errors, in the help of commands, in the files `upgrade-config` reports - and in thousands of comments, where a reader of
the public package met *(the operator, 2026-12-17)* and an audit that does not ship in the place of a reason.

So every file of the package is read whole, as text: code and comments, the SQL, the scripts, the page templates, the
configuration it ships and the two modules rendered from its reference. Nothing here tells a comment from a string,
because neither may hold one. A release a user knows (`since 2.4`) is not an item.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import dbabrain

PACKAGE = Path(dbabrain.__file__).resolve().parent
#: Another project's files, copied here as they are.
VENDORED = "lib/vendor/"
#: What looks like an item and is a program's own version, quoted as it was met.
KEPT = ("AXService.exe; version: 2.53.1.0",)

#: The majors an item of a version may begin with: dbabrain's own, never an Oracle 8.1.7.4 or 9.2.0.8.
_MAJORS = "|".join(str(major) for major in range(2, int(dbabrain.__version__.split(".")[0]) + 1))
ITEM = re.compile(
    r"(?<![\w.])1\.[1-9]\d{2}(?![\w%]|\.\d)"                             # the counter that closed at 1.6NN
    rf"|(?<![\w.])(?:{_MAJORS})\.\d{{1,2}}\.\d\.\d{{1,3}}(?![\w]|\.\d)"  # an item of a version: X.Y.Z.N
    r"|\bORD \d+\b|\bD-\d+(?:\.\d+)?\b|\bG-\d{2}\b|\bUC-\d{3}\b"
    r"|(?<![\w/])audits/\d{8}_\w+"                                       # a record that does not ship
    r"|\b[Tt]he (?:operator|owner),? (?:on )?20\d\d-\d\d-\d\d")          # who asked, and when


def _items(text: str) -> list[str]:
    for kept in KEPT:
        text = text.replace(kept, "")
    return ITEM.findall(text)


def _shipped_texts():
    """Every file of the package that is text: its name and what it says."""
    for path in sorted(PACKAGE.rglob("*")):
        name = path.relative_to(PACKAGE).as_posix()
        if not path.is_file() or "__pycache__" in path.parts or name.startswith(VENDORED):
            continue
        try:
            yield name, path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            continue                    # a picture, a font, an archive


def test_no_string_of_the_package_names_a_work_item():
    found = [f"{name}:{number}: {item}" for name, text in _shipped_texts()
             for number, line in enumerate(text.split("\n"), 1) for item in _items(line)]

    assert not found, "say what happened, and since which release if that matters:\n" + "\n".join(found)


def test_every_kind_of_file_the_package_ships_is_read():
    """A reader that skipped a kind would pass by reading nothing of it."""
    kinds = {name.rsplit(".", 1)[-1] for name, _ in _shipped_texts()}

    assert {"py", "pyi", "json", "sql", "sh", "ps1", "vbs", "html", "js", "j2", "yml", "md"} <= kinds
    names = {name for name, _ in _shipped_texts()}
    assert {"lib/models.py", "lib/cli_types.py", "common/catalogue/shared_config_objects.json",
            "metrics/catalogue/metric_definitions.json"} <= names


@pytest.mark.parametrize("text", [
    "Closed by the sweep of ended runs (1.506, 2.7.0.4)", "one place since 1.518.", "scan is not built yet (1.242)",
    "the step lists (2.2.0.5)", "retired (ORD 552)", "G-02 is not met", "see D-36.1", "UC-270 holds it",
    "A plan unless --apply (1.411).", "SELECT 1 -- 1.506: the claim\nFROM t", ".card { margin: 0 } /* 1.279 */",
    "the plan of audits/20261211_plan_metrics.md", "off by default (the operator, 2026-12-17)",
    "The operator 2026-12-17: every field is stated"])
def test_an_item_is_recognised(text):
    assert _items(text)


@pytest.mark.parametrize("text", [
    "since 2.7.0", "dbabrain 2.90.30", "Oracle 8.1.7.4", "Oracle 11.2.0.4", "Oracle 12.2.0.1", "SQL Server 15.0.4430.1",
    "0.0.0.0", "192.0.2.248", "line-height: 1.55", "took 1.250s", "1.3 GB", "OID 2.5.29.37",
    "AXService.exe; version: 2.53.1.0", "`data/`, `audits/` and `tools/` never ship",
    "stopped by the operator at 2026-12-17 08:00"])
def test_a_version_a_build_or_an_address_is_not_one(text):
    assert not _items(text)
