"""dbabrain has six reports. One more is declared as they are, or these tests are red.

The menu, the cards, the shared head and the tests of the pages all read one list, ``lib.report_pages``. A report written into
the folder beside that list has none of them: no menu leads to it, no lockdown is said on it, no test opens it - and nothing
says so. So the six are written here by name; whatever else the code or a pass writes is a page of the list, or is told.

**To add a report**: declare it in ``lib.report_pages`` and its blocks in ``lib.report_blocks``, name it in
``docs/06_reports_app.md``, publish it in ``published_case``, and then add it to :data:`SIX`. The tests of the pages take it up
by themselves.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from published_case import DETAIL, PG, published

from dbabrain.lib import page_frame, report_blocks, report_pages
from dbabrain.reports import index_report

PACKAGE = Path(report_pages.__file__).resolve().parents[1]
DOC = PACKAGE.parent / "docs" / "06_reports_app.md"
SIX = {"inventory": "database-inventory.html", "server_metrics": "server-metrics.html", "sla": "sla.html", "backup": "backup.html",
       "restore": "restore.html", "index_usage_list": "index-usage.html"}
#: The names of ``.html`` in the code that are no report of dbabrain, and what each is.
NO_REPORT = {
    "backup-restore.html": "the address of two of the six until 2.0.0: it leads to them",
    "backup_report.html": "a template", "inventory_report.html": "a template", "restore_report.html": "a template",
    "server_report.html": "a template",
    "sql-commands.html": "a page of PostgreSQL's manual", "sql-statements.html": "a page of MySQL's manual",
}


def _named_in_the_code() -> dict[str, str]:
    """``{name: module}`` of every ``something.html`` in a string of the package; a day before it or a server in it left out."""
    found = {}
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        told = {id(node.body[0].value) for node in ast.walk(tree) if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef))
                and node.body and isinstance(node.body[0], ast.Expr)}     # a docstring names pages and writes none
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in told:
                for name in re.findall(r"(?<![\w{}*<>-])[A-Za-z][\w-]*\.html\b", node.value):
                    found.setdefault(name, path.relative_to(PACKAGE).as_posix())
    return found


def lacks(page: report_pages.ReportPage, folder: Path) -> list[str]:
    """What a report is without, of all that each of the six has."""
    missing = [name for name in ("code", "label", "file", "icon", "mark", "answers", "made_by") if not getattr(page, name).strip()]
    if not re.fullmatch(r"[a-z]+(-[a-z]+)*\.html", page.file):
        missing.append("a stable file name")
    if not page_frame.symbol(page.icon):
        missing.append("an icon the kit carries")
    blocks = report_blocks.BLOCKS.get(page.code, ())
    if not blocks or blocks[0].code != report_blocks.TITLE or not any(block.when == report_blocks.ALWAYS for block in blocks[1:]):
        missing.append("its blocks in lib.report_blocks")
    if f"`{page.file}`" not in DOC.read_text(encoding="utf-8"):
        missing.append("its name in docs/06_reports_app.md")
    if not (folder / page.file).is_file():
        missing.append("a page in the folder after a pass")
    return missing


@pytest.fixture
def folder(tmp_path_factory, monkeypatch):
    return published(tmp_path_factory, monkeypatch).open


def test_the_reports_of_dbabrain_are_these_six():
    declared = {page.code: page.file for page in report_pages.reports()}
    assert declared == SIX, "a report was added or taken away: this file's docstring says what goes with it"


def test_no_module_names_a_page_that_is_not_declared():
    declared = {page.file for page in report_pages.PAGES}
    unknown = {name: module for name, module in _named_in_the_code().items() if name not in declared and name not in NO_REPORT}
    assert unknown == {}, "a report is declared in lib.report_pages before it is written"


def test_a_pass_writes_no_page_that_is_not_declared(folder):
    """Whatever name the code made up as it ran."""
    written = {re.sub(r"^\d{8}(_\d{6})?_", "", path.name) for path in folder.glob("*.html")}
    servers = {DETAIL, index_report.html_file_name(PG)}
    assert written - {"database-inventory-report.html"} == {*SIX.values(), "index.html", "backup-restore.html", *servers}


@pytest.mark.parametrize("page", report_pages.reports(), ids=lambda page: page.code)
def test_a_report_is_declared_in_full(page, folder):
    assert lacks(page, folder) == []


def test_a_report_declared_by_half_is_told_all_that_it_lacks(folder):
    seventh = report_pages.ReportPage("made_up", report_pages.REPORT, "Made up", "Made up.html", "coins", "", "", "a run")
    assert lacks(seventh, folder) == ["mark", "answers", "a stable file name", "an icon the kit carries", "its blocks in lib.report_blocks",
                                      "its name in docs/06_reports_app.md", "a page in the folder after a pass"]
