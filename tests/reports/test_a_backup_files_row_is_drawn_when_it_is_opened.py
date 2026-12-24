"""An opened row of the backup files table is drawn when its reader opens it, not for every file before the page answers.

The fleet's page drew 356,000 elements, four fifths of them inside rows that were closed: a second of the browser's time and
half a gigabyte before a click was answered. A closed row is ``hidden`` - no eye, no search and no printer reads it - so it
is drawn from the page's own data when it is opened.

What must hold: a closed row holds nothing, an opened one says what it always said - from the row it stands under, in its own
table - it is drawn once, and both pages hand over the list they drew.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.reports import server_report

TEMPLATES = Path(server_report.__file__).resolve().parent / "templates"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="the table is drawn by JavaScript")


def _file(name: str, **over) -> dict:
    return {"kind": "backup", "at": "2026-12-23T00:00:00Z", "host": "SRV-A", "server": "SRV-A", "database": "APP", "type": "FULL",
            "name": name, "path": f"/b/{name}", "sizeBytes": 1, "sha256": "8e" * 32, "verdict": "ok", "engineVerify": "passed",
            "engineVerifyText": "", "usedCount": 0, "restoredOk": 0, "repo": None, "mark": None, "lastRestore": None,
            "virus": None, "checksumMatches": True, "onDisk": True, **over}


TABLE = {"files": [_file("one.bak"), _file("two.bak"), _file("three.bak")], "shown": 3, "types": ["FULL"], "servers": ["SRV-A"],
         "notOk": 0, "changed": 0, "missing": 0, "used": 0, "restoredOk": 0, "notProven": 0, "infected": 0}

#: Just enough of a browser for one click: the table's rows by id, and what each was given to draw.
BROWSER = """
const esc = s => String(s ?? "");
const when = v => v ? String(v) : "";
%(shared)s
const drawn = [];
const cell = {innerHTML: ""};
const byId = {}, rows = {};
const table = %(table)s;
table.files.forEach((f, i) => { byId["%(idp)s-more-" + i] = {hidden: true, firstChild: null,
  set innerHTML(html) { drawn.push([i, html]); this.firstChild = {}; }}; });
let click = null;
byId["%(idp)s-rows"] = {addEventListener: (kind, act) => { if (kind === "click") click = act; }};
const document = {querySelector: () => null, querySelectorAll: () => [], getElementById: id => byId[id] || null};
bindFileFilters(table.files, "%(idp)s");
const open = i => click({target: {closest: what => what === "tr.bf-main" ? {dataset: {i: String(i)}, cells: {length: %(cells)d},
  classList: {toggle() {}}, querySelector: () => cell} : null}});
%(steps)s
process.stdout.write(JSON.stringify({drawn, hidden: table.files.map((f, i) => byId["%(idp)s-more-" + i].hidden),
  whole: table.files.map(f => bfDetailCell(f, %(cells)d)), page: backupFilesBlock(table, {fleet: true})}));
"""


def _click(steps: str, *, idp: str = "bf", cells: int = 11) -> dict:
    program = BROWSER % {"shared": (TEMPLATES / "backup_files.js").read_text(encoding="utf-8"), "table": json.dumps(TABLE),
                         "idp": idp, "cells": cells, "steps": steps}
    done = subprocess.run([NODE, "-"], input=program, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_a_closed_row_holds_nothing_and_every_file_keeps_its_row():
    page = _click("")["page"]
    assert [int(i) for i in re.findall(r'<tr class="more" id="bf-more-(\d+)" hidden></tr>', page)] == [0, 1, 2]
    assert "one.bak" in page and "SHA-256 when written" not in page and "Timeline" not in page


@needs_node
def test_an_opened_row_says_what_its_own_file_is():
    seen = _click("open(1);")
    assert seen["hidden"] == [True, False, True]
    assert seen["drawn"] == [[1, seen["whole"][1]]], "the second file's facts under the second row, and no other drawn"
    said = seen["whole"][1]
    assert said.startswith('<td colspan="11">') and "/b/two.bak" in said and "Timeline" in said and "Restores" in said


@needs_node
def test_a_row_closed_and_opened_again_is_drawn_once():
    seen = _click("open(0); open(0); open(0);")
    assert len(seen["drawn"]) == 1 and seen["hidden"][0] is False
    assert _click("open(0); open(0);")["hidden"][0] is True


@needs_node
def test_a_second_table_opens_its_own_rows_across_its_own_columns():
    seen = _click("open(2);", idp="lg", cells=10)
    assert seen["drawn"] == [[2, seen["whole"][2]]] and seen["whole"][2].startswith('<td colspan="10">')


def test_both_pages_hand_over_the_list_their_table_was_drawn_from():
    """The server page handed over none: nothing it drew then needed it, and an opened row does."""
    assert "bindFileFilters((d.backupFiles || {}).files);" in (TEMPLATES / "server_report.html").read_text(encoding="utf-8")
    fleet = (TEMPLATES / "backup_report.html").read_text(encoding="utf-8")
    assert "bindFileFilters(FILES.files);" in fleet and 'bindFileFilters(data.files, "lg");' in fleet


def test_a_table_in_a_closed_fold_is_not_laid_out_for_the_filters_above_it():
    """A browser fills forms: it asks for the place of every select on the page, and the filters stand in the same closed fold
    as the table - so the fold's 2,300 rows were laid out at each opening of the page. ``auto``, never ``hidden``: the
    browser's own search has to find a file inside a closed fold, as it did."""
    from dbabrain.reports import backup_restore_report

    rule = "details:not([open]) .tbl-wrap{content-visibility:auto}"
    assert rule in (TEMPLATES / "server_report.html").read_text(encoding="utf-8")
    assert rule in backup_restore_report.report_css(), "the fleet's page takes the server page's rules"
    assert '<div class="tbl-wrap"><table class="rpt">' in (TEMPLATES / "backup_files.js").read_text(encoding="utf-8")
