"""A finished report page carries none of the comments of its source, and is otherwise the page it was.

Who decided a rule and when, the number of a piece of work, a mistake of a past version: every page was sent with the comments of its
template, its script and the site kit's. They are for whoever edits the source.

The danger is the other half: ``/*`` in a string, ``//`` in an address inside a template literal, ``/[/*]/`` that is a regular
expression, a statement of the estate's that reads ``/* ... */``. So a script is read by its own rules, data is put in after, and each page
is built here and looked at whole.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.lib import corner_box, page_frame, page_kit, page_source
from dbabrain.reports import backup_restore_report, index_report, inventory_report, server_report
from dbabrain.sla import publish

NODE = shutil.which("node")
TEMPLATES = Path(server_report.__file__).resolve().parent / "templates"


@pytest.mark.parametrize(("source", "left"), [
    # A whole line, a block of lines, the end of a line, inside a line.
    ("// the operator, 2026-12-08\nlet a = 1;\n", "let a = 1;\n"),
    ("let a = 1;\n   /* why\n   it is */\nlet b = 2;\n", "let a = 1;\nlet b = 2;\n"),
    ("let a = 1;   // why\nlet b = 2;", "let a = 1;   \nlet b = 2;"),
    ("f(a /* first */, b)", "f(a  , b)"),
    # Two tokens stay two, and a line break the language reads stays one.
    ("return/* the value */x", "return x"),
    ("let a = b/* one\ntwo */(c)", "let a = b\n(c)"),
    # What is no comment.
    ('let a = "/* not one */", b = \'// nor this\';', 'let a = "/* not one */", b = \'// nor this\';'),
    ("let a = `\n// text ${ f({k: `/* ${x} */`}) /* gone */ } \n/* text */`;", "let a = `\n// text ${ f({k: `/* ${x} */`})   } \n/* text */`;"),
    ("s.replace(/[/*]\"/g, '').replace(/\\/\\*/, '`');", "s.replace(/[/*]\"/g, '').replace(/\\/\\*/, '`');"),
    ("let a = b / c; // d / e\nlet r = (b) / 2, q = x[1] / y;", "let a = b / c; \nlet r = (b) / 2, q = x[1] / y;"),
    ("return /'/.test(s) // a quote's\n", "return /'/.test(s) \n"),
    ("let a = 'it\\'s // here'; // gone", "let a = 'it\\'s // here'; "),
    # The licence stays.
    ("/*! Kit 1 - MIT */\nlet a;", "/*! Kit 1 - MIT */\nlet a;"),
])
def test_a_script_loses_its_comments_and_nothing_else(source, left):
    assert page_source.script(source) == left


@pytest.mark.parametrize("source", ["let a = `never closed", "function f() { return 1", "s.match(/open"])
def test_a_script_it_cannot_follow_is_refused_and_not_guessed_at(source):
    with pytest.raises(page_source.SourceUnreadable):
        page_source.script(source)


@pytest.mark.parametrize(("source", "left"), [
    ("/* why */\n.a{color:red}\n  /* and\n why */\n.b{top:0} /* x */\n", ".a{color:red}\n.b{top:0}\n"),
    (".a::before{content:'/* kept */'} .b{background:url(\"a/*b*/c.png\")}", ".a::before{content:'/* kept */'} .b{background:url(\"a/*b*/c.png\")}"),
    (".a/* x */.b{left:0/* y */1px}", ".a .b{left:0 1px}"),
    ("/*! Tabler - MIT */.a{top:0}", "/*! Tabler - MIT */.a{top:0}"),
])
def test_a_stylesheet_loses_its_comments_and_nothing_else(source, left):
    assert page_source.style(source) == left


def test_a_page_loses_the_comments_of_its_markup_its_styles_and_its_scripts():
    page = ("<head><style>/* a */.x{top:0}</style></head>\n  <!-- a heading\n over two lines -->\n<body><p>one <!-- in a line -->two</p>"
            "<!-- kit:header --><!--dbo:side--><nav></nav><!--/dbo:side-->"
            '<script type="application/json" id="d">{"sql": "/* a hint */ SELECT 1 -- <!-- x -->"}</script>'
            "<script>/* b */let a = '<!-- drawn -->';</script></body>")
    assert page_source.page(page) == (
        "<head><style>.x{top:0}</style></head>\n<body><p>one two</p>"
        "<!-- kit:header --><!--dbo:side--><nav></nav><!--/dbo:side-->"
        '<script type="application/json" id="d">{"sql": "/* a hint */ SELECT 1 -- <!-- x -->"}</script>'
        "<script> let a = '<!-- drawn -->';</script></body>")


# --------------------------------------------------------------------------- #
# The pages themselves
# --------------------------------------------------------------------------- #
#: Everything of the pages that is source: their templates, the script two of them share, and the kit's own files.
SOURCES = {path.name: path for path in [*TEMPLATES.iterdir(), page_frame.SITE_KIT_DIR / "kit.js"]}

#: The statement a server's data carries: the one place a page may read ``/* ... */``.
STATEMENT = "SELECT /* the operator, 2026-01-01 */ 1 // 2"


def _pages(tmp_path) -> dict[str, str]:
    entry = {"server_id": "ACME-1", "ip": "", "collected_at": "", "totals": {"indexes_total": 1}, "databases": [], "disabled": [],
             "droppable": [], "fragmented": []}
    from dbabrain.sla.models import SlaValidationSummary

    summary = SlaValidationSummary(status="PASSED", policy_count=0, result_count=0, passed_count=0, at_risk_count=0, failed_count=0,
                                   no_data_count=0, window_end="2026-10-02T00:00:00Z", results=())
    pages = {
        "server-metrics.html": server_report.render_page(servers=[{"name": STATEMENT}], snapshot_date="2026-12-23", stamp="1", days=7,
                                                         inventory_href="database-inventory.html"),
        "backup.html": backup_restore_report.render_page(files={"files": [], "note": STATEMENT}, snapshot_date="2026-12-23"),
        "database-inventory.html": inventory_report.render_html({"servers": 1, "note": STATEMENT}, [], [], "2026-12-23"),
        "restore.html": backup_restore_report.render_restore_page(snapshot_date="2026-12-23"),
        "index-usage.html": index_report.write_index_report_html(entry, "", tmp_path).read_text(encoding="utf-8"),
        "sla.html": publish.render_html(summary, recent_runs=[]),
        "index.html": publish.render_index_html(summary, directory=tmp_path),
    }
    # And one as the web host serves it, with the assistant's box and its rules.
    return {**pages, "backup.html, boxed": corner_box.with_corner_box(pages["backup.html"], api="/dbabrain/api/assist/", name="Phanes")}


#: What a program reads, and the licence.
KEPT = re.compile(r"/\*!.*?\*/|/\* Tabler [\d.]+ \(MIT\) - the rules this page uses \*/|/\* dbabrain\.dev site kit[^*]*\*/"
                  r"|<!-- kit:header -->", re.DOTALL)


def test_no_page_carries_a_comment_of_its_source(tmp_path):
    for name, page in _pages(tmp_path).items():
        rest = KEPT.sub("", page.replace(STATEMENT, ""))
        assert not re.findall(r"<!--.*?-->", rest, re.DOTALL), name
        assert not re.findall(r"(?m)^\s*//.*$", rest), name
        assert not re.findall(r"/\*.*?\*/", rest, re.DOTALL), name
        assert not re.search(r"\b(?:operator|owner), 20\d\d", rest), name


def test_what_the_data_says_is_never_read_as_a_comment(tmp_path):
    pages = _pages(tmp_path)
    for name in ("server-metrics.html", "backup.html", "database-inventory.html"):
        assert STATEMENT in pages[name], name


def test_the_marks_a_program_reads_stay(tmp_path):
    """The console's box is added where kit.js is marked, the showcase leaves out the block the kit's rules are marked with, and
    dbabrain.dev puts its header where the frame says."""
    for name, page in _pages(tmp_path).items():
        for mark in (page_kit.MARKER, page_frame.SCRIPT_MARK, page_frame.KIT_HEADER, "/*!\n * Tabler"):
            assert page.count(mark) == 1, (name, mark)


@pytest.mark.skipif(not NODE, reason="a JavaScript engine parses the script")
@pytest.mark.parametrize("name", sorted(SOURCES))
def test_each_script_still_parses_and_keeps_every_string_it_had(name, tmp_path):
    def scripts(text: str) -> str:
        body = text if name.endswith(".js") else "\n;\n".join(re.findall(r"<script>(.*?)</script>", text, re.DOTALL))
        return re.sub(r"__[A-Z][A-Z0-9_]*__", "0", body)

    before, after = scripts(SOURCES[name].read_text(encoding="utf-8")), scripts(page_source.read(SOURCES[name]))
    path = tmp_path / "page.js"
    path.write_text(after, encoding="utf-8")
    done = subprocess.run([NODE, "--check", str(path)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-1500:]
    assert len(after) < len(before)
    # The functions as the engine reads them: the same names, in the same order.
    declared = re.compile(r"(?m)^\s*(?:async\s+)?(?:function|const|let|var)\s+([A-Za-z_$][\w$]*)")
    assert declared.findall(after) == declared.findall(before)
