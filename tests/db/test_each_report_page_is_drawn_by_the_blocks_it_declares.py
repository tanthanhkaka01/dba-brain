"""A page is drawn by its declared first-level blocks, and the store has them as rows with their keys (2.11.0.8).

The operator, 2026-12-29: the children of a page are to be declared in full, those deeper are not. A declaration beside
the page would be a second list, right on the day it was written. So a page is built from it: a block nobody declared, a
declared one nobody hands over, a line that stands between two blocks - and there is no page.

The same day: a block's number is a float, *so that one can stand between 1 and 2*. It was the block's place in the list,
and one put in or taken out moved every block after it, in the declaration and in the store. And the page of one server
says what the server is before what it does: its own facts stood twelve screens down.

2026-12-31: *the name should be in the store and not in the code*. A name or a number changed in the store was written back by
the next build, and a page was drawn by the code's whatever the store held. What a version ships and what was set on the node
are two columns now, and the pages are drawn by the second where there is one.
"""

import html
import json
import re
import sqlite3
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from dbabrain.db import cli as db_cli
from dbabrain.db import lockdown_store, report_declaration
from dbabrain.db.backend import StoreTarget
from dbabrain.lib import data_sources, report_blocks, report_pages, report_settings
from dbabrain.reports import backup_restore_report, index_report, inventory_report, server_report
from dbabrain.sla import publish

SERVER_PAGE = Path(server_report.__file__).parent / "templates" / "server_report.html"


# --------------------------------------------------------------------------- the pages, by their builders
def _index_entry(**more):
    index = {"item": "db.dbo.t.ix", "type": "NONCLUSTERED", "is_unique": False, "is_primary": False, "is_uq_constr": False,
             "has_filter": False, "is_disabled": False, "seeks": 0, "scans": 0, "lookups": 0, "writes": 5, "last_read": "never",
             "last_stats": "never", "kind": "", "index_id": 2, "table": "t", "size_mb": 1, "extents": 1}
    return {"server_id": "ACME-1", "ip": "", "collected_at": "", "uptime_days": "40", "totals": {"indexes_total": 1, "uptime_days": "40"},
            "indexes": [index], "disabled": [{**index, "clustered": True}, {**index, "clustered": False}],
            "databases": [{"database": "db", "droppable": 1}], "droppable": [index],
            "fragmented": [{"item": "db.dbo.t.ix", "fragmentation": "90%", "percent": "90", "action": "REBUILD"}], **more}


def _summary():
    from dbabrain.sla.models import SlaValidationSummary

    return SlaValidationSummary(status="PASSED", policy_count=0, result_count=0, passed_count=0, at_risk_count=0,
                                failed_count=0, no_data_count=0, window_end="2026-10-02T00:00:00Z", results=())


def _built(page: str, tmp_path) -> str:
    return {
        "overview": lambda: publish.render_index_html(directory=tmp_path),
        "inventory": lambda: inventory_report.render_html({"servers": 1}, [], [], "2026-12-29"),
        "server_metrics": lambda: server_report.render_page(servers=[], snapshot_date="2026-12-29", stamp="1", days=7),
        "sla": lambda: publish.render_html(_summary(), recent_runs=[]),
        "backup": lambda: backup_restore_report.render_page(files={"files": []}, snapshot_date="2026-12-29", backups="<p>b</p>",
                                                            repositories="<p>r</p>"),
        "restore": lambda: backup_restore_report.render_restore_page(snapshot_date="2026-12-29", calendars="<p>c</p>",
                                                                     drills="<p>d</p>", restores="<p>r</p>"),
        "index_usage_list": lambda: index_report.write_index_list({"ACME-1": _index_entry()}, tmp_path).read_text("utf-8"),
        "index_usage": lambda: index_report.write_index_report_html(
            _index_entry(), index_report.format_index_report(_index_entry(), limit=None), tmp_path).read_text("utf-8"),
    }[page]()


@pytest.mark.parametrize("page", list(report_blocks.BLOCKS))
def test_a_built_page_holds_declared_blocks_alone_in_the_declared_order(page, tmp_path):
    drawn = re.findall(r'<div data-block="([a-z_]+)">', _built(page, tmp_path))
    declared = report_blocks.codes(page)

    assert drawn[0] == "title" and drawn == [code for code in declared if code in drawn] and len(drawn) > 1
    always = [block.code for block in report_blocks.of(page) if block.when == report_blocks.ALWAYS]
    if page == "server_metrics":
        always = [code for code in always if code in report_blocks.IN_THE_SERVER_PAGE]     # its script draws the others
    elif page in ("restore", "index_usage"):
        always = [code for code in always if code not in ("repositories", "picker")]       # handed over empty in this test
    assert set(always) <= set(drawn)


def test_the_script_of_the_server_page_draws_each_declared_block_and_no_other():
    text = SERVER_PAGE.read_text(encoding="utf-8")
    listed = text[text.index("  const drawn = {"):text.index("  };\n  document.getElementById(\"body\").innerHTML = BLOCKS.map")]
    drawn = re.findall(r"^    (\w+): \(\) => ", listed, re.MULTILINE)
    declared = report_blocks.codes("server_metrics", without=report_blocks.IN_THE_SERVER_PAGE)

    assert sorted(drawn) == sorted(declared) and len(set(drawn)) == len(drawn)
    page = server_report.render_page(servers=[], snapshot_date="2026-12-29", stamp="1", days=7)
    assert f"const BLOCKS = {json.dumps(list(declared), separators=(',', ':'))};" in page, "in the declaration's order"


#: The blocks a page prints no heading over: their names are the store's alone (the operator, 2026-12-31).
NOT_PRINTED = {"overview": {"reports"}, "server_metrics": {"picker", "collection", "verdict", "tables", "not_charted"},
               "sla": {"reading", "filter", "legend", "systems"}, "index_usage_list": {"servers"}, "index_usage": {"picker", "summary"}}


@pytest.mark.parametrize("page, sources", [
    ("inventory", [SERVER_PAGE.with_name("inventory_report.html"), Path(inventory_report.__file__).parents[1] / "lib" / "restart_block.py"]),
    ("server_metrics", [SERVER_PAGE, Path(inventory_report.__file__).parents[1] / "lib" / "restart_block.py"]),
    ("sla", [Path(publish.__file__), Path(publish.__file__).with_name("months.py")]), ("overview", [Path(publish.__file__)]),
    ("backup", [SERVER_PAGE.with_name("backup_report.html"), Path(backup_restore_report.__file__)]),
    ("restore", [SERVER_PAGE.with_name("restore_report.html"), Path(backup_restore_report.__file__)]),
    ("index_usage_list", [Path(index_report.__file__)])])
def test_a_declared_title_is_the_one_the_reader_sees(page, sources):
    text = html.unescape(" ".join(path.read_text(encoding="utf-8") for path in sources))

    assert [block.title for block in report_blocks.of(page) if block.title not in text and block.code not in NOT_PRINTED.get(page, ())] == []


# --------------------------------------------------------------------------- what is no page
PAGE = "<header>{title}</header><div><!--dbo:blocks-->{blocks}<!--/dbo:blocks--></div>"


def _restore_page(**changes):
    blocks = {code: f"<p>{code}</p>" for code in report_blocks.codes("restore", without=("title",))} | changes
    return PAGE.format(title=report_blocks.mark("title", "<h1>Restores</h1>"),
                       blocks="\n  ".join(report_blocks.mark(code, text) for code, text in blocks.items() if text is not None))


def test_the_order_is_the_declarations_and_not_the_builders():
    codes = report_blocks.codes("restore", without=("title",))
    turned = PAGE.format(title=report_blocks.mark("title", "<h1>R</h1>"),
                         blocks="".join(report_blocks.mark(code, f"<p>{code}</p>") for code in reversed(codes)))

    assert re.findall(r'data-block="(\w+)"', report_blocks.arrange("restore", turned)) == ["title", *codes]


def test_a_block_with_nothing_to_show_leaves_nothing_behind():
    assert 'data-block="drills"' not in report_blocks.arrange("restore", _restore_page(drills="  "))


@pytest.mark.parametrize("html_text, why", [
    (_restore_page(costs="<p>x</p>"), "draws costs, which it does not declare"),
    (_restore_page(drills=None), "declares drills, and its builder hands nothing over"),
    (_restore_page().replace("<!--/dbo:blocks-->", "<p>one more thing</p><!--/dbo:blocks-->"), "outside its blocks: <p>one more"),
    (_restore_page().replace("dbo:block:title", "dbo:block:other"), "hands no title over"),
    ("<p>x</p>", "marks no place for its blocks"),
    (_restore_page().replace("<!--/dbo:blocks-->", report_blocks.mark("drills", "2") + "<!--/dbo:blocks-->"), "drills over twice")])
def test_a_page_that_differs_from_its_declaration_is_not_built(html_text, why):
    with pytest.raises(report_blocks.BlockError, match=re.escape(why)):
        report_blocks.arrange("restore", html_text)


def test_a_part_of_the_index_report_nobody_declared_is_said():
    with pytest.raises(report_blocks.BlockError, match="no block is declared for: Heaps"):
        index_report._parts("Host: x\n### Heaps (3)\n| a |")


# --------------------------------------------------------------------------- the store
@pytest.fixture
def store(tmp_path):
    return report_declaration.ReportPagesStore(tmp_path / "store.sqlite")


def _rows(store, sql, *values):
    conn = sqlite3.connect(store.target.sqlite_path)
    try:
        return conn.execute(sql, values).fetchall()
    finally:
        conn.close()


def test_every_page_and_every_block_is_a_row_with_its_keys(store):
    written = store.sync()

    blocks = sum(len(of) for of in report_blocks.BLOCKS.values())
    settings = sum(len(block.settings) for of in report_blocks.BLOCKS.values() for block in of)
    assert written == {"report_pages": len(report_pages.PAGES), "report_blocks": blocks, "report_block_settings": settings} and settings > 5
    assert _rows(store, "SELECT count(*) FROM report_blocks b JOIN report_pages p ON p.report_page_id = b.report_page_id") == [(blocks,)]
    assert _rows(store, "SELECT r.code FROM report_pages p JOIN report_pages r ON r.report_page_id = p.parent_page_id") == [("index_usage_list",)]
    keys = {table: {(row[3], row[2]) for row in _rows(store, f"PRAGMA foreign_key_list({table})")} for table in written}
    assert keys == {"report_pages": {("parent_page_id", "report_pages")}, "report_blocks": {("report_page_id", "report_pages")},
                    "report_block_settings": {("report_block_id", "report_blocks")}}


def test_what_the_store_answers_is_the_declaration(store):
    store.sync()
    pages = store.declared()

    assert [page["code"] for page in pages] == [page.code for page in report_pages.PAGES]
    assert {page["code"]: [block["code"] for block in page["blocks"]] for page in pages} == {
        page: list(report_blocks.codes(page)) for page in report_blocks.BLOCKS}


def test_a_second_build_writes_nothing(store):
    store.sync()

    assert not any(store.sync().values())


def test_a_block_declared_no_more_is_marked_and_comes_back_as_the_same_row(store, monkeypatch):
    store.sync()
    (kept,), = _rows(store, "SELECT report_block_id FROM report_blocks WHERE code = 'drills'")
    whole = dict(report_blocks.BLOCKS)
    monkeypatch.setitem(report_blocks.BLOCKS, "restore", tuple(b for b in whole["restore"] if b.code != "drills"))

    assert store.sync()["report_blocks"] == 1, "the one that went: no other block's number moves"
    assert "drills" not in [b["code"] for page in store.declared() for b in page["blocks"]]
    assert _rows(store, "SELECT count(*) FROM report_blocks WHERE code = 'drills' AND deleted_at IS NOT NULL") == [(1,)]

    monkeypatch.setitem(report_blocks.BLOCKS, "restore", whole["restore"])
    store.sync()
    assert _rows(store, "SELECT report_block_id, deleted_at FROM report_blocks WHERE code = 'drills'") == [(kept, None)]


def test_a_block_put_between_two_stands_between_them_and_no_other_row_is_written(store, monkeypatch):
    store.sync()
    before = dict(_rows(store, "SELECT code, updated_at FROM report_blocks"))
    whole = report_blocks.BLOCKS["restore"]
    between = report_blocks.Block(2.5, "notes", "notice", "")
    monkeypatch.setitem(report_blocks.BLOCKS, "restore", (*whole[:3], between, *whole[3:]))

    assert store.sync() == {"report_pages": 0, "report_blocks": 1, "report_block_settings": 0}
    restore = next(page for page in store.declared() if page["code"] == "restore")
    assert [(block["number"], block["code"]) for block in restore["blocks"]] == [
        (0.0, "title"), (1.0, "repositories"), (2.0, "restore_points"), (2.5, "notes"), (3.0, "drills"), (4.0, "restores")]
    assert report_blocks.codes("restore")[3] == "notes", "and the page is drawn by it"
    after = dict(_rows(store, "SELECT code, updated_at FROM report_blocks WHERE code <> 'notes'"))
    assert after == before


@pytest.mark.parametrize("blocks, why", [
    ((report_blocks.Block(0, "title", "heading", "T"), report_blocks.Block(1, "a", "table", "A"), report_blocks.Block(1, "b", "table", "B")),
     "not written by their numbers: b (1) stands under a (1)"),
    ((report_blocks.Block(0, "title", "heading", "T"), report_blocks.Block(2, "a", "table", "A"), report_blocks.Block(1.5, "b", "table", "B")),
     "not written by their numbers: b (1.5) stands under a (2)"),
    ((report_blocks.Block(0, "title", "heading", "T"), report_blocks.Block("2", "a", "table", "A")), "states no number")])
def test_a_page_is_written_by_its_numbers_and_states_none_twice(blocks, why):
    with pytest.raises(report_blocks.BlockError, match=re.escape(why)):
        report_blocks.held_to_their_numbers("x", blocks)


def _made_before(path, version, number="NUMERIC(10,4)"):
    """A store whose blocks have no columns for the operator's number and name yet (before schema 4), with a page and a block."""
    store = report_declaration.ReportPagesStore(path)
    before = "\n".join(line for line in report_declaration._BLOCKS_SQL.splitlines() if not line.strip().startswith("set_"))
    with store.connect() as conn:
        conn.executescript(report_declaration._PAGES_SQL)
        conn.executescript(before.replace("number NUMERIC(10,4)", f"number {number}"))
        report_declaration.backend_mod.record_schema_version(conn, "ReportPagesStore", version)
        conn.execute("INSERT INTO report_pages (report_page_id, code, kind, number, label, heading, file_name, icon, answers, made_by, "
                     "written_by, created_at, updated_at) VALUES (40, 'restore', 'report', 5, 'Restores', 'Restores', 'restore.html', 'i', "
                     "'a', 'm', '2.90.48', '2026-12-29T04:22:51Z', '2026-12-29T04:22:51Z')")
        conn.execute("INSERT INTO report_blocks (report_block_id, report_page_id, code, number, kind, title, shown_when, repeats, written_by, "
                     "created_at, updated_at) VALUES (7, 40, 'drills', 3, 'table', 'Restore drills', 'always', '', '2.90.48', "
                     "'2026-12-29T04:22:51Z', '2026-12-29T04:22:51Z')")
    return store


def _made_with_whole_numbers(path):
    store = _made_before(path, 1, "INTEGER")
    assert _rows(store, "SELECT type FROM pragma_table_info('report_blocks') WHERE name = 'number'") == [("INTEGER",)]
    return store


def test_a_store_made_with_whole_numbers_is_brought_over_and_keeps_its_rows(tmp_path):
    store = _made_with_whole_numbers(tmp_path / "older.sqlite")

    store.sync()

    assert _rows(store, "SELECT type FROM pragma_table_info('report_blocks') WHERE name = 'number'") == [("REAL",)]
    assert _rows(store, "SELECT report_block_id, report_page_id, number, typeof(number), created_at FROM report_blocks WHERE code = 'drills'") == [
        (7, 40, 3.0, "real", "2026-12-29T04:22:51Z")]
    assert _rows(store, "SELECT schema_version FROM schema_meta WHERE schema_name = 'ReportPagesStore'") == [
        (report_declaration.REPORT_PAGES_SCHEMA_VERSION,)]
    assert {(row[3], row[2]) for row in _rows(store, "PRAGMA foreign_key_list(report_blocks)")} == {("report_page_id", "report_pages")}
    assert _rows(store, "SELECT name FROM sqlite_master WHERE name LIKE 'report_blocks_%'") == []
    assert {row[2] for row in _rows(store, "PRAGMA foreign_key_list(report_block_settings)")} == {"report_blocks"}, "not the table that was dropped"
    assert not any(store.sync().values())


def test_a_bringing_over_that_is_cut_off_leaves_the_table_as_it_was(tmp_path, monkeypatch):
    store = _made_with_whole_numbers(tmp_path / "older.sqlite")
    monkeypatch.setattr(report_declaration, "_BLOCK_ROW", (*report_declaration._BLOCK_ROW, "a_column_it_has_not"))

    with pytest.raises(sqlite3.OperationalError):
        store.sync()

    assert _rows(store, "SELECT type FROM pragma_table_info('report_blocks') WHERE name = 'number'") == [("INTEGER",)]
    assert _rows(store, "SELECT report_block_id, code, number FROM report_blocks") == [(7, "drills", 3)]
    assert _rows(store, "SELECT name FROM sqlite_master WHERE name LIKE 'report_blocks_%'") == []
    monkeypatch.undo()
    store.sync()
    assert _rows(store, "SELECT report_block_id, typeof(number) FROM report_blocks WHERE code = 'drills'") == [(7, "real")]


@pytest.mark.parametrize(("version", "number"), [(1, "INTEGER"), (3, "NUMERIC(10,4)")])
def test_a_store_made_before_gets_the_operators_columns_and_keeps_its_rows(tmp_path, store, version, number):
    older = _made_before(tmp_path / "older.sqlite", version, number)
    older.sync()
    store.sync()

    columns = "SELECT name, type, \"notnull\" FROM pragma_table_info('report_blocks') ORDER BY name"
    assert _rows(older, columns) == _rows(store, columns), "as a store made today has them"
    assert _rows(older, "SELECT report_block_id, created_at, set_number, set_title FROM report_blocks WHERE code = 'drills'") == [
        (7, "2026-12-29T04:22:51Z", None, None)]
    older.set_block(page="restore", block="drills", number=0.5, by="dba")
    assert older.own_blocks() == {("restore", "drills"): {"number": 0.5}}


def test_the_page_of_a_server_says_what_it_is_before_what_it_does():
    codes = report_blocks.codes("server_metrics")
    at = codes.index

    assert codes[:6] == ("title", "restarts", "picker", "collection", "verdict", "server")
    assert at("server") < at("status") < at("problems") < at("workload") < at("databases") < at("backup") < at("access") < at("incidents")
    assert at("redo") < at("backup"), "on a NOARCHIVELOG instance no point in time is reached, whatever the backup ages say"
    assert codes[-5:] == ("indicators", "database_sizes", "performance", "raw", "not_charted")


def test_a_store_that_takes_no_rows_is_said_and_the_pages_stay(monkeypatch, capsys):
    monkeypatch.setattr(report_declaration.ReportPagesStore, "sync", lambda _self: (_ for _ in ()).throw(ConnectionError("gone")))

    inventory_report._declare_the_pages("x.sqlite")

    assert "was not written to the store: ConnectionError: gone" in capsys.readouterr().err


def test_the_command_lists_them(store, monkeypatch, capsys):
    monkeypatch.setattr(db_cli, "_active_target", lambda _args: (SimpleNamespace(), StoreTarget.for_sqlite(store.target.sqlite_path)))
    assert db_cli.main(["report-pages"]) == 0
    assert json.loads(capsys.readouterr().out)["message"].startswith("none yet")

    store.sync()
    db_cli.main(["report-pages"])
    answer = json.loads(capsys.readouterr().out)
    assert answer["message"] == "8 page(s), 85 block(s)" and answer["data"]["pages"][0]["code"] == "overview"


# --------------------------------------------------------------------------- the number and the name set on a node
@pytest.fixture
def watched(store, monkeypatch):
    """The store the pages of this process are drawn from, as a run that publishes names it."""
    monkeypatch.setattr(data_sources, "restart_notice_hours", lambda data_dir=None: 0.0)
    lockdown_store.watch_for_pages(store.target.sqlite_path)
    return store


def _in_force(store, page):
    return {block["code"]: (block["number"], block["title"]) for one in store.declared() if one["code"] == page for block in one["blocks"]}


def test_a_number_and_a_name_set_in_the_store_are_there_after_the_next_build(store):
    """A build wrote back whatever differed from the code: *Filters* at 2.5 was nameless at 2 again after the next one."""
    done = store.set_block(page="sla", block="filter", number=3.5, title="What to show", by="dba")

    assert (done["before"], done["now"]) == ({"number": 2.0, "title": "Filters"}, {"number": 3.5, "title": "What to show"})
    assert not any(store.sync().values()), "it differs from the shipped one, and is no difference to a build"
    assert _in_force(store, "sla")["filter"] == (3.5, "What to show")
    assert list(_in_force(store, "sla"))[:5] == ["title", "reading", "by_system", "filter", "by_engine"]
    assert _rows(store, "SELECT number, title, set_by FROM report_blocks WHERE set_number IS NOT NULL") == [(2.0, "Filters", "dba")]


def test_a_version_that_ships_another_number_and_name_leaves_the_operators(store, monkeypatch):
    store.set_block(page="restore", block="drills", number=9, title="Our drills", by="dba")
    monkeypatch.setitem(report_blocks.BLOCKS, "restore", tuple(
        replace(block, number=3.5, title="Drills") if block.code == "drills" else block for block in report_blocks.BLOCKS["restore"]))

    assert store.sync()["report_blocks"] == 1
    assert _in_force(store, "restore")["drills"] == (9.0, "Our drills")
    store.set_block(page="restore", block="drills", by="dba")
    assert _in_force(store, "restore")["drills"] == (3.5, "Drills"), "taken back, the shipped ones are in force"


def test_a_block_shipped_on_a_number_the_node_gave_another_has_a_place_of_its_own(store, monkeypatch):
    store.set_block(page="restore", block="restores", number=2.5, by="dba")
    whole = report_blocks.BLOCKS["restore"]
    monkeypatch.setitem(report_blocks.BLOCKS, "restore", (*whole[:3], report_blocks.Block(2.5, "notes", "notice", "Notes"), *whole[3:]))
    store.sync()

    drawn = ["title", "repositories", "restore_points", "notes", "restores", "drills"]
    assert list(report_blocks.codes("restore", own=store.own_blocks())) == drawn == list(_in_force(store, "restore"))


@pytest.mark.parametrize(("page", "moved", "headed"), [
    ("overview", None, "title"), ("inventory", "fleet", "fleet"), ("server_metrics", None, "title"), ("sla", "recent_runs", "by_system"),
    ("backup", "files", "files"), ("restore", "restores", "title"), ("index_usage_list", None, "title"), ("index_usage", "all_indexes", "all_indexes")])
def test_each_page_is_drawn_by_the_number_and_the_name_the_store_holds(watched, tmp_path, page, moved, headed):
    shipped = html.escape(next(block.title for block in report_blocks.of(page) if block.code == headed), quote=False)
    if moved:
        watched.set_block(page=page, block=moved, number=0.5, by="dba")
    watched.set_block(page=page, block=headed, title="Ours <b> & theirs", by="dba")
    parts = re.split(r'<div data-block="([a-z_]+)">', _built(page, tmp_path))
    drawn = dict(zip(parts[1::2], parts[2::2]))

    assert [code for code in report_blocks.codes(page, own=watched.own_blocks()) if code in drawn] == list(drawn)
    assert moved is None or list(drawn)[1] == moved
    headings = re.findall(r"<(h\d|summary)\b[^>]*>(.*?)</\1>", drawn[headed], re.DOTALL)
    assert "Ours &lt;b&gt; &amp; theirs" in headings[0][1] and shipped not in headings[0][1]


def test_a_block_without_a_heading_is_named_in_the_store_alone(watched, tmp_path):
    watched.set_block(page="sla", block="legend", title="What the colours say", by="dba")

    assert _in_force(watched, "sla")["legend"] == (5.0, "What the colours say")
    assert "What the colours say" not in _built("sla", tmp_path)


def test_a_page_is_not_drawn_as_shipped_when_the_store_cannot_be_read(watched, tmp_path, monkeypatch):
    monkeypatch.setattr(report_declaration.ReportPagesStore, "own_blocks", lambda _self: (_ for _ in ()).throw(ConnectionError("gone")))
    with pytest.raises(ConnectionError, match="gone"):
        _built("overview", tmp_path)


@pytest.mark.parametrize(("asked", "why"), [
    ({"page": "fleet"}, "there is no page 'fleet'"), ({"block": "costs"}, "the page restore has no block 'costs' (it has: title, repositories"),
    ({"number": 0}, "is over 0 and under 1000000"), ({"number": -1}, "is over 0"), ({"number": float("nan")}, "is over 0"),
    ({"number": 1_000_000}, "under 1000000"), ({"number": 2.00001}, "with 4 decimals at most"), ({"number": True}, "is over 0"),
    ({"number": 2}, "2 is the number of restore_points on the page restore"), ({"number": 7}, "7 is the number of restores"),
    ({"block": "title", "number": 5}, "the title stands above every other block"),
    ({"title": "  "}, "a block's name is 1 to 200 characters"), ({"title": "x" * 201}, "a block's name is 1 to 200 characters"),
    ({"page": "server_metrics", "block": "server", "number": 0.5}, "these stay the first"),
    ({"page": "server_metrics", "block": "picker", "number": 99}, "these stay the first"), ({}, "nothing is set to take back")])
def test_a_number_or_a_name_that_may_not_be_is_refused_and_nothing_is_set(store, asked, why):
    store.set_block(page="restore", block="restores", number=7, by="dba")
    with pytest.raises(ValueError, match=re.escape(why)):
        store.set_block(**{"page": "restore", "block": "drills", "by": "dba", **asked})
    assert store.own_blocks() == {("restore", "restores"): {"number": 7.0}}


def test_the_command_places_and_names_a_block_and_takes_it_back(store, monkeypatch, capsys):
    monkeypatch.setattr(db_cli, "_active_target", lambda _args: (SimpleNamespace(), StoreTarget.for_sqlite(store.target.sqlite_path)))
    asked = ["report-block", "--page", "sla", "--block", "filter"]

    assert db_cli.main([*asked, "--number", "2.5"]) == 0
    capsys.readouterr()
    assert db_cli.main([*asked, "--title", "What to show"]) == 0
    assert json.loads(capsys.readouterr().out)["message"].startswith('sla filter: 2.5 "Filters" -> 2.5 "What to show"')
    assert _in_force(store, "sla")["filter"] == (2.5, "What to show"), "the one set after the other leaves it"
    assert db_cli.main([*asked, "--shipped"]) == 0 and store.own_blocks() == {}
    assert [db_cli.main([*asked, *more]) for more in ([], ["--shipped", "--number", "3.5"], ["--number", "3"], ["--shipped"])] == [1, 1, 1, 1]
    assert store.own_blocks() == {}


# --------------------------------------------------------------------------- the settings of a block
DAY = 86400


def _set(store, value, *, page="server_metrics", block="refused", name="period_seconds", subject="", metrics=("LOCK_DEADLOCK_RECENT",)):
    return store.set_value(page=page, block=block, name=name, subject=subject, value=value, by="dba", metrics=metrics)


def test_a_value_the_operator_set_is_in_force_and_no_build_takes_it_back(store):
    """A build writes back whatever differs from the code: with one column a period changed in the store was gone at the next one."""
    store.sync()
    assert store.settings().period("server_metrics", "refused") == 30 * DAY

    done = _set(store, 14 * DAY)

    assert (done["before"], done["value"]) == (30 * DAY, 14 * DAY)
    assert not any(store.sync().values()), "it differs from the shipped one, and is no difference to a build"
    assert store.settings().period("server_metrics", "refused") == 14 * DAY
    assert _rows(store, "SELECT shipped_value, set_value, set_by FROM report_block_settings WHERE set_value IS NOT NULL") == [(30 * DAY, 14 * DAY, "dba")]


def test_a_shipped_value_that_changes_reaches_the_store_and_leaves_the_operators(store, monkeypatch):
    _set(store, 14 * DAY)
    changed = tuple(replace(block, settings=(report_blocks.Setting("period_seconds", 60 * DAY),)) if block.code == "refused" else block
                    for block in report_blocks.BLOCKS["server_metrics"])
    monkeypatch.setitem(report_blocks.BLOCKS, "server_metrics", changed)

    assert store.sync()["report_block_settings"] == 1
    assert store.settings().period("server_metrics", "refused") == 14 * DAY
    _set(store, None)
    assert store.settings().period("server_metrics", "refused") == 60 * DAY, "taken back, the shipped one is in force"


def test_a_metric_gets_a_period_of_its_own_and_loses_it_again(store):
    place = {"page": "inventory", "block": "came_and_went", "subject": "LOCK_DEADLOCK_RECENT"}
    _set(store, 7 * DAY, **place)
    store.sync()

    settings = store.settings()
    assert settings.period("inventory", "came_and_went", "LOCK_DEADLOCK_RECENT", "event") == 7 * DAY, "before the kind's three days"
    assert settings.period("inventory", "came_and_went", "JOB_FAILED", "event") == 3 * DAY
    assert settings.period("inventory", "came_and_went", "JOB_FAILED", "state") == DAY and settings.widest("inventory", "came_and_went") == 7 * DAY

    _set(store, None, **place)
    assert store.settings().period("inventory", "came_and_went", "LOCK_DEADLOCK_RECENT", "event") == 3 * DAY
    with pytest.raises(ValueError, match="no such setting to take back"):
        _set(store, None, **{**place, "subject": "JOB_FAILED"})


@pytest.mark.parametrize("asked, why", [
    ({"page": "fleet"}, "there is no page 'fleet'"),
    ({"page": "inventory", "block": "fleet"}, "has no setting 'period_seconds' for a block 'fleet' (it has: came_and_went"),
    ({"subject": "LOCK_DEADLOK"}, "'LOCK_DEADLOK' is no metric of this node"),
    ({"page": "inventory", "name": "least_servers", "subject": "state"}, "is the block's as a whole"),
    ({"value": 0}, "must be a whole number, 60 or more"), ({"value": 90.5}, "must be a whole number"),
    ({"page": "inventory", "name": "least_servers", "value": 0}, "must be a whole number, 1 or more")])
def test_a_value_that_may_not_be_is_refused_by_name(store, asked, why):
    with pytest.raises(ValueError, match=re.escape(why)):
        _set(store, **{"value": DAY, **asked})
    assert store.settings() == report_settings.declared()


def test_the_command_sets_a_value_and_takes_it_back(store, monkeypatch, capsys):
    monkeypatch.setattr(db_cli, "_active_target", lambda _args: (SimpleNamespace(), StoreTarget.for_sqlite(store.target.sqlite_path)))
    asked = ["report-setting", "--page", "server_metrics", "--block", "refused"]

    assert db_cli.main([*asked, "--value", "1209600"]) == 0
    assert "period_seconds for the block: 2592000 -> 1209600" in json.loads(capsys.readouterr().out)["message"]
    assert store.settings().period("server_metrics", "refused") == 14 * DAY
    assert db_cli.main([*asked, "--shipped"]) == 0 and store.settings().period("server_metrics", "refused") == 30 * DAY
    capsys.readouterr()
    assert db_cli.main(["report-setting", "--page", "server_metrics", "--block", "access", "--value", "60"]) == 1
    said = capsys.readouterr()
    assert "has no setting" in said.out + said.err


def test_every_period_is_said_in_the_head_of_its_block_and_nowhere_else():
    """No template writes how far back a block looks: the page puts what the store says into the head of each block that has a period."""
    for name, by in (("server_report.html", "PERIODS[code]"), ("inventory_report.html", "Object.entries(PERIODS)")):
        text = (Path(report_blocks.__file__).parents[1] / "reports" / "templates" / name).read_text(encoding="utf-8")
        assert text.count("__PERIODS__") == 1 and by in text, name
        assert not re.search(r"(?i)last (\d+|seven|thirty) (hours?|days?)", re.sub(r"/\*.*?\*/|<!--.*?-->", "", text, flags=re.DOTALL)), name


def test_a_period_longer_than_the_page_has_read_is_told():
    settings = report_settings.declared({("server_metrics", "incidents", "period_seconds", ""): 14 * DAY})
    assert settings.said("server_metrics", "incidents") == "last 14 days"
    assert settings.said("server_metrics", "incidents", most=7 * DAY) == "last 7 days, all this page reads (14 days is set)"
    assert settings.said("inventory", "came_and_went") == "last 24 h; event: 3 days" and settings.said("inventory", "fleet") == ""


@pytest.mark.parametrize("settings", [
    (report_blocks.Setting("period_seconds", 60), report_blocks.Setting("period_seconds", 90)),
    (report_blocks.Setting("period_seconds", 60, "JOB_FAILED"),)])
def test_a_block_states_no_setting_twice_and_none_for_a_metric_alone(settings):
    with pytest.raises(report_blocks.BlockError, match="states a setting twice, or for one metric and not for itself"):
        report_blocks.held_to_their_numbers("x", (report_blocks.Block(0, "title", "heading", "T"),
                                                  report_blocks.Block(1, "a", "table", "A", settings=settings)))
