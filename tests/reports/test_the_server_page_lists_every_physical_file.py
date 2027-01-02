"""Every physical file of an instance on its server page: where it lies, its size, its step and how far it may grow.

The page said how full a database, a tablespace and a volume are, and a person asked to move a file off a full disk had to log
in to learn which files are on it. ``DATABASE_FILE_INVENTORY`` lists them on every engine in one form, and the page makes one
table of it.

What must hold: no fact of a file is lost on the way - a path with a comma or an equals sign least of all; "not known" is
never printed as zero; a database the login may not enter keeps its files; and a sort puts what has no figure last.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.lib import page_rules  # noqa: F401 - the page's rules are read when server_report is
from dbabrain.reports import server_report
from dbabrain.reports.server_files import build_files, file_fields

TEMPLATE = Path(server_report.__file__).resolve().parent / "templates" / "server_report.html"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="the table is drawn by JavaScript")
AT = "2026-12-24T06:00:00Z"


def _row(item, message, **over):
    return {"metric_code": "DATABASE_FILE_INVENTORY", "metric_item": item, "metric_value": "1", "metric_unit": "MB",
            "status": "LOGGING", "message": message, "collected_at": AT, **over}


DATA = _row("SALES:sales", "kind=data | database=SALES | file=sales | group=PRIMARY | size_mb=2048.00 | used_mb=512.00 | growth=64.00 MB"
                           " | max_mb=4096.00 | state=online | read_only=no | path=D:\\Data, new\\a=b | c\\sales.mdf")
LOG = _row("SALES:sales_log", "kind=log | database=SALES | file=sales_log | size_mb=100.00 | used_mb=1.00 | growth=10%"
                              " | max_mb=unlimited | state=online | read_only=no | path=L:\\sales_log.ldf")
CLOSED = _row("HR:hr", "kind=data | database=HR | file=hr | size_mb=10.00 | growth=none | max_mb=none | state=online"
                       " | read_only=yes | used_unread=the login may not enter the database | path=D:\\hr.mdf")
CONTROL = _row("control:1", "kind=control | growth=none | max_mb=none | path=/u01/control01.ctl", metric_value=None)
FOLDER = _row("wal", "kind=wal | size_mb=352.00 | files=23 | growth=16MB a file | max_mb=4096 (max_wal_size, a target) | path=/pg/pg_wal")


def _files(*rows):
    return {one["path"].replace("\\", "/").rsplit("/", 1)[-1]: one for one in build_files(list(rows))["physicalFiles"]}


# -- what is read ------------------------------------------------------------------------------- #
def test_every_fact_of_a_file_reaches_the_page():
    assert _files(DATA)["sales.mdf"] == {
        "kind": "data", "database": "SALES", "group": "PRIMARY", "thread": "", "name": "sales", "path": "D:\\Data, new\\a=b | c\\sales.mdf",
        "sizeMB": 2048.0, "usedMB": 512.0, "freeMB": 1536.0, "usedPct": 25.0, "growth": "64.00 MB", "maxMB": 4096.0, "max": "",
        "maxPct": 50.0, "files": "", "state": "online", "readOnly": False, "unread": ""}


def test_a_path_is_taken_whole_whatever_stands_in_it():
    """The separator of the facts, a comma and an equals sign are all allowed in a file's name."""
    assert file_fields(DATA["message"])["path"] == "D:\\Data, new\\a=b | c\\sales.mdf"
    assert file_fields("kind=data | database=a, b=c | path=/x")["database"] == "a, b=c"


def test_a_file_that_may_not_grow_or_grows_without_end_says_so_and_has_no_share_of_a_limit():
    files = _files(LOG, CLOSED)
    assert (files["sales_log.ldf"]["max"], files["sales_log.ldf"]["maxMB"], files["sales_log.ldf"]["maxPct"]) == ("unlimited", None, None)
    assert (files["hr.mdf"]["max"], files["hr.mdf"]["growth"], files["hr.mdf"]["readOnly"]) == ("none", "none", True)


def test_what_was_not_read_is_no_zero():
    files = _files(CLOSED, CONTROL)
    assert files["hr.mdf"]["usedMB"] is None and files["hr.mdf"]["freeMB"] is None and files["hr.mdf"]["usedPct"] is None
    assert files["control01.ctl"]["sizeMB"] is None


def test_a_database_the_login_may_not_enter_keeps_its_files_and_is_named():
    built = build_files([DATA, CLOSED])
    assert [one["database"] for one in built["physicalFiles"]] == ["HR", "SALES"] and built["unread"] == ["HR"]


def test_an_oracle_container_stands_where_a_database_does():
    row = _row("PDB1:7", "kind=data | container=PDB1 | group=USERS | file=7 | size_mb=5 | growth=10 MB | max_mb=32768 | path=+DATA/a.1")
    assert build_files([row])["physicalFiles"][0]["database"] == "PDB1"


def test_a_file_with_no_size_costs_its_kind_nothing_and_no_sum_is_made_of_the_kinds():
    built = build_files([DATA, LOG, CONTROL])
    assert built["kinds"] == [{"kind": "data", "files": 1, "sizeMB": 2048.0}, {"kind": "log", "files": 1, "sizeMB": 100.0},
                              {"kind": "control", "files": 1, "sizeMB": 0.0}]
    assert built["collectedAt"] == AT


def test_a_collection_that_failed_is_no_file():
    built = build_files([_row("", "Login failed", status="ERROR"), _row("collector", "ORA-00942", status="WARNING")])
    assert built["physicalFiles"] == [] and built["collectedAt"] == ""


# -- the page ------------------------------------------------------------------------------------ #
def test_the_payload_carries_the_files_and_an_empty_one_is_an_empty_list():
    assert server_report.build_payload([], [], file_rows=[DATA])["files"]["physicalFiles"][0]["name"] == "sales"
    assert server_report.build_payload([], [])["files"]["physicalFiles"] == []


PAGE = """
const esc = s => String(s ?? "");
%(source)s
const heads = [], cells = {};
const html = filesBlock(%(files)s);
const names = [...html.matchAll(/<th class="pf-sort"[^>]*>([^<]*)</g)].map(m => m[1]);
const act = () => { const on = {}; return {on, addEventListener: (kind, does) => { on[kind] = does; }, setAttribute(k, v) { this[k] = v; }}; };
names.forEach(() => heads.push(act()));
const picks = ["database", "kind", "group"].map(key => ({...act(), value: "", dataset: {pf: key}}));
const root = {querySelectorAll: what => what.startsWith("select") ? picks : heads};
const document = {getElementById: id => id === "physicalFiles" ? (html ? root : null) : (cells[id] ??= {})};
bindPhysicalFiles();
const click = name => heads[names.indexOf(name)].on.click();
const pick = (key, value) => { const s = picks.find(p => p.dataset.pf === key); s.value = value; s.on.change(); };
const shown = () => [...(cells["pf-rows"] || {innerHTML: ""}).innerHTML.matchAll(/pf-path">([^<]*)/g)].map(m => m[1].split(/[\\\\/]/).pop());
const out = [];
%(steps)s
process.stdout.write(JSON.stringify({html, out, count: (cells["pf-count"] || {}).textContent, sorted: heads.map(h => h["aria-sort"])}));
"""


def _page(*rows, steps="") -> dict:
    text = TEMPLATE.read_text(encoding="utf-8")
    ora = re.search(r"\n(?:const|function) oraMB\b.*?\n(?=\n|/\*|const |function )", text, re.DOTALL).group(0)
    block = text[text.index("const FILE_COLUMNS = ["):text.index("/* ---------- Capacity forecast")]
    program = PAGE % {"source": ora + block, "files": json.dumps(build_files(list(rows))), "steps": steps}
    done = subprocess.run([NODE, "-"], input=program, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_the_table_says_where_a_file_is_how_large_how_it_grows_and_how_far():
    html = _page(DATA, LOG, CLOSED)["html"]
    for said in ("D:\\Data, new\\a=b | c\\sales.mdf", "64.00 MB", "10%", "unlimited", "does not grow", "50.0%", "25.0%", "read only"):
        assert said in html, said
    assert "3 file(s) · 2 data" in html and "1 log" in html and f">{AT}<" in html


@needs_node
def test_a_used_size_that_was_not_read_says_why_and_names_the_database():
    html = _page(DATA, CLOSED)["html"]
    assert 'title="the login may not enter the database">not read' in html
    assert re.search(r"Not entered, so its used size is not known: <span class=\"mono\">HR</span>", html)


@needs_node
def test_a_server_with_no_list_has_no_section():
    assert _page()["html"] == ""


@needs_node
def test_the_first_click_on_a_size_puts_the_largest_on_top_and_what_has_none_stays_last():
    seen = _page(CONTROL, CLOSED, LOG, DATA, steps='click("Size"); out.push(shown()); click("Size"); out.push(shown());')
    assert seen["out"] == [["sales.mdf", "sales_log.ldf", "hr.mdf", "control01.ctl"], ["hr.mdf", "sales_log.ldf", "sales.mdf", "control01.ctl"]]
    assert seen["sorted"].count("ascending") == 1 and seen["sorted"].count("none") == len(seen["sorted"]) - 1


@needs_node
def test_a_file_without_a_limit_is_beyond_every_limit_and_one_that_cannot_grow_has_none():
    assert _page(CLOSED, DATA, LOG, steps='click("Max size"); out.push(shown());')["out"] == [["sales_log.ldf", "sales.mdf", "hr.mdf"]]


@needs_node
def test_a_filter_keeps_the_order_and_counts_what_it_left():
    seen = _page(DATA, LOG, CLOSED, steps='click("Size"); pick("kind", "data"); out.push(shown()); pick("database", "HR"); out.push(shown());')
    assert seen["out"] == [["sales.mdf", "hr.mdf"], ["hr.mdf"]] and seen["count"] == 1


@needs_node
def test_postgresql_is_told_as_folders():
    html = _page(_row("ts", "kind=tablespace | group=pg_default | size_mb=1 | growth=as needed | max_mb=unlimited | path=/pg/base"), FOLDER)["html"]
    assert "2 folder(s)" in html and "PostgreSQL keeps each table in files of its own" in html
    assert "23 files" in html and "4096 (max_wal_size, a target)" in html


def test_the_page_draws_the_section_and_wakes_its_headings():
    text = TEMPLATE.read_text(encoding="utf-8")
    assert "files: () => filesBlock(d.files)" in text and re.search(r"^\s*bindPhysicalFiles\(\);", text, re.MULTILINE)
