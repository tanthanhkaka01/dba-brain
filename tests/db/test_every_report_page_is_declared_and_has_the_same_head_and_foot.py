"""One list names the published pages, and every page of it gets the same menu, notices and footer (2.11.0.8).

The operator, over a picture of the menu: Overview is no report and stands among the six; header, footer and banner are
to be one for every report, a new one included. There were four lists of the pages in the code, and one page of seven
had a footer - because each page called the shared head with what its author had thought of.
"""

import ast
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.db import lockdown_store, report_head
from dbabrain.lib import page_banner, page_frame, report_pages, webhost_endpoints
from dbabrain.webhost import pages as console_pages

PACKAGE = Path(report_pages.__file__).resolve().parents[1]
FILES = [page.file for page in report_pages.in_the_menu()]
SHELL = "<!doctype html><html><head></head><body><h1>x</h1>{head}<p>the page</p></body></html>"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(lockdown_store, "page_notice", lambda: "")


def _framed(file, **how):
    return page_frame.wrap(SHELL.format(head=report_head.head(file, snapshot_at="2026-12-29 10:00:00 +07", **how)))


def test_the_menu_the_cards_and_the_console_read_the_one_list():
    reports = [(page.label, page.file) for page in report_pages.reports()]

    assert page_banner.SIBLING_PAGES == (("Overview", "index.html"), *reports)
    assert list(console_pages.REPORT_PAGES) == reports and len(reports) == 6
    assert webhost_endpoints.STABLE_PAGES == {
        "inventory": "database-inventory.html", "server_metrics": "server-metrics.html", "sla": "sla.html",
        "backup": "backup.html", "restore": "restore.html", "index_usage_list": "index-usage.html"}, "as it always answered"
    assert len(set(FILES)) == len(FILES) == 7 and len({page.code for page in report_pages.PAGES}) == len(report_pages.PAGES)
    assert [(page.code, page.of) for page in report_pages.PAGES if page.kind == report_pages.DETAIL] == [("index_usage", "index_usage_list")]


def test_no_other_list_of_the_pages_is_in_the_code():
    """A page added to a second list by hand is what this ended: no other module names three of them in one literal."""
    for path in PACKAGE.rglob("*.py"):
        if path.name == "report_pages.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.Tuple, ast.List, ast.Dict, ast.Set)):
                named = {item.value for item in ast.walk(node) if isinstance(item, ast.Constant) and item.value in FILES}
                assert len(named) < 3, f"{path.relative_to(PACKAGE)}:{node.lineno} lists {sorted(named)}"


def test_the_overview_stands_by_itself_and_the_reports_have_their_heading():
    side = re.search(r"<nav.*?</nav>", page_banner.render(title="x"), re.S).group(0)

    assert re.findall(r'k-side__link" href="([^"]+)"|k-side__label">([^<]+)', side) == [
        ("index.html", ""), ("", "Reports"), *((page.file, "") for page in report_pages.reports())]
    alone = re.search(r"<nav.*?</nav>", page_banner.render(title="x", links=[("Overview", "index.html")]), re.S).group(0)
    assert "Reports" not in alone, "a heading over nothing"


@pytest.mark.parametrize("file", FILES)
def test_every_page_has_the_menu_the_top_bar_and_the_footer(file):
    page = _framed(file)
    foot = re.search(r'<footer class="dbo-foot">(.*?)</footer>', page, re.S)

    assert page.count('class="k-app"') == 1 and "<!--dbo:" not in page
    assert f'<a class="k-side__link is-active" href="{file}" aria-current="page">' in page and page.count("k-side__link is-active") == 1
    assert foot and report_pages.page(file).heading in foot.group(1) and "as of 2026-12-29 10:00:00 +07" in foot.group(1)
    assert page.index("the page") < page.index("dbo-foot") < page.index("</main>"), "at the end of the page's own column"


def test_the_head_is_the_same_for_every_page_but_for_its_name():
    """No exceptions (the operator, 2026-12-29): the head, the banner, the menu and the footer hold nothing of one page's own."""
    def bare(page):
        return (page_banner.render(title=page.heading, here=page.file).replace(' aria-current="page"', "").replace(" is-active", "")
                .replace(page_banner._escape(page.heading), "*").replace(page_banner._escape(page.label), "*"))

    first, *others = [page.replace("*", "") for page in map(bare, report_pages.in_the_menu())]
    words = re.compile(r">([^<>]+)<")
    assert all(set(words.findall(other)) <= set(words.findall(first)) | {page.label for page in report_pages.PAGES} for other in others)
    assert all(re.sub(r">[^<>]*<", "><", other) == re.sub(r">[^<>]*<", "><", first) for other in others), "the same markup"


def test_a_lockdown_leads_every_page(monkeypatch):
    monkeypatch.setattr(lockdown_store, "page_notice", lambda: "LOCKDOWN ON since x")

    assert all("LOCKDOWN ON since x" in _framed(file) for file in FILES)


def test_a_page_nobody_declared_gets_no_head():
    with pytest.raises(report_pages.UnknownPage, match="new-report.html is no page of lib.report_pages"):
        report_head.head("new-report.html")


def test_no_report_builds_a_head_of_its_own():
    for path in [*PACKAGE.joinpath("reports").rglob("*.py"), *PACKAGE.joinpath("sla").rglob("*.py")]:
        assert "page_banner.render(" not in path.read_text(encoding="utf-8"), path.name


def test_the_menu_offers_what_the_folder_holds_and_the_page_itself():
    markup = report_head.head("sla.html", held=lambda name: name == "index.html")

    assert re.findall(r'class="k-side__link(?: is-active)?" href="([^"]+)"', markup) == ["index.html", "sla.html"]


def test_what_every_report_can_do_is_a_button_of_the_shared_head_and_of_no_page():
    """Print, save as a picture, the theme. The inventory page had a print button of its own under the shared one."""
    for name in ("data-k-print", "data-k-capture", "data-theme-toggle"):
        assert page_banner.render(title="x").count(name) == 1
    for path in [*PACKAGE.joinpath("reports").rglob("*"), *PACKAGE.joinpath("sla").rglob("*.py")]:
        if path.suffix in (".py", ".html"):
            text = path.read_text(encoding="utf-8")
            assert not re.search(r"window\.print\(|data-k-print|data-k-capture|data-theme-toggle", text), path.name


def test_no_report_has_a_link_of_its_own_to_another_report():
    """The menu stands on every page (the operator, 2026-12-29). What a page may still open is one server of another
    report - a row of the fleet, the menu cannot - and the landing page is nothing but its cards."""
    to_a_page = re.compile(r"""href=\\?["'](?:""" + "|".join(re.escape(file) for file in FILES) + r""")\\?["']""")
    for path in [*PACKAGE.joinpath("reports").rglob("*.html"), *PACKAGE.joinpath("reports").rglob("*.py"),
                 *PACKAGE.joinpath("sla").rglob("*.py")]:
        assert not to_a_page.search(path.read_text(encoding="utf-8")), path.name


def test_the_menu_keeps_the_day_the_reader_is_on():
    """The page of a past day (``?date=``) had one link that kept it, back to the fleet; the menu led to today."""
    node = shutil.which("node")
    if not node:
        pytest.skip("the menu's day is kept by JavaScript")
    script = re.search(r"<script>(.*?)</script>", page_banner.KEEP_THE_DAY, re.S).group(1)
    assert page_banner.KEEP_THE_DAY in page_banner.render(title="x")
    ask = """
const links = ["sla.html", "backup.html"].map(file => ({href: file, getAttribute: () => file}));
const document = {querySelectorAll: () => links}, location = {search: %s};
%s
process.stdout.write(links.map(link => link.href).join(" "));
"""
    said = [subprocess.run([node, "-"], input=ask % (json.dumps(search), script), capture_output=True, text=True, timeout=60).stdout
            for search in ("?server=a&date=2026-12-01", "?server=a")]
    assert said == ["sla.html?date=2026-12-01 backup.html?date=2026-12-01", "sla.html backup.html"]
