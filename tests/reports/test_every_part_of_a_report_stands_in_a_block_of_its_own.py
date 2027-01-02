"""All that a report says stands in a first-level block: one under another, each as wide as the page, each a row of the store.

The operator, 2026-12-31: every content of the body is in a block of the first level, cards too, without exception; no two of
them stand side by side; each takes the whole width; each has a number that is a float, so that one can be put between two;
and each is declared in full in the store, with its primary key and its foreign keys. What is not a report's own is the frame
all of them share (``lib.page_banner``): the header, the menu, the footer, and the banner of a lockdown.

A page is refused when its builder hands over something outside a block (``lib.report_blocks.arrange``). What a page's own
script draws later, and where a stylesheet puts a block, is known in a browser: the pages of a node's folder are opened, and
what is seen there is held to the rows that the same pass wrote into the node's store.
"""

from __future__ import annotations

import sqlite3

import pytest
from browser_case import Answers, Look, needs_browser
from published_case import CODES, PAGES, PG, Node, published

from dbabrain.db.report_declaration import ReportPagesStore
from dbabrain.lib import report_blocks
from dbabrain.reports import server_report

pytestmark = pytest.mark.slow
each_page = pytest.mark.parametrize("name", PAGES)
each_kind = pytest.mark.parametrize("page", list(report_blocks.BLOCKS))
FRESH = [name for name in PAGES if not name.startswith("index-usage")]
WIDTHS = (390, 768, 1366, 1920)

#: What is seen in the body and is in no block: words, a picture, a table, a control. The frame's own two parts are left out.
OUTSIDE = """all("main, main *").filter(el => seen(el) && !el.closest("[data-block], .dbo-foot, .dbo-alert:not(.dbo-restarts)") && (
  [...el.childNodes].some(node => node.nodeType === 3 && node.textContent.trim()) || el.matches("img, svg, canvas, table, button, input, select"))).map(el => words(el).slice(0, 120))"""
BODY_ASK = f"""await still();
const column = () => {{ const main = box(one("main")); return [main.left, main.right]; }}, drawn = () => all("[data-block]").filter(seen);
const said = {{outside: {OUTSIDE}, inside_another: all("[data-block] [data-block]").map(el => el.dataset.block), codes: drawn().map(el => el.dataset.block), widths: {{}}}};
for (const width of {list(WIDTHS)}){{
  frameElement.style.width = width + "px"; await still();
  said.widths[width] = {{column: column(), blocks: drawn().map(el => [el.dataset.block, box(el)])}};
}}
frameElement.style.width = "1366px"; all("main details").forEach(fold => {{ fold.open = true; }}); await still();
const tables = all("main table").filter(seen), level = (a, b) => Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 2;
said.tables = tables.length;
said.beside = tables.flatMap((one_, i) => tables.slice(i + 1).filter(other => !one_.contains(other) && level(box(one_), box(other)))
  .map(other => [words(one_).slice(0, 60), words(other).slice(0, 60)]));
said.put = drawn().map(after => {{
  const added = document.createElement("div"); added.dataset.block = "one_more"; added.textContent = "one more"; after.after(added);
  const at = box(added), above = box(after), next = added.nextElementSibling, below = next && next.dataset.block ? box(next).top : Infinity;
  added.remove();
  return [after.dataset.block, Math.abs(at.left - above.left) < 1 && Math.abs(at.right - above.right) < 1 && at.top >= above.bottom - 1 && at.bottom <= below + 1];
}});
return said;"""
GONE = '<script>window.fetch = async () => new Response("", {status: 404});</script>'

ANSWERS = Answers([*(Look(f"open {name}", name, BODY_ASK) for name in PAGES),
                   *(Look(f"fresh {name}", name, f"await still(); return {{outside: {OUTSIDE}}};", of="fresh") for name in FRESH),
                   Look("gone", server_report.page_href(PG), f"await still(); return {{outside: {OUTSIDE}}};", before=GONE)])


@pytest.fixture
def folders(tmp_path_factory, monkeypatch):
    return published(tmp_path_factory, monkeypatch)


@pytest.fixture
def seen(folders, tmp_path_factory):
    return ANSWERS.ask(folders.root, tmp_path_factory.mktemp("browser"))


def _rows(path, sql: str) -> list[dict]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute(sql)]
    finally:
        conn.close()


@pytest.fixture
def stored(folders):
    """The rows the pass that published the pages wrote into its node's store: each block with its page, by their keys."""
    return _rows(folders.root / "node" / "store.sqlite",
                 "SELECT p.code AS page, b.*, typeof(b.number) AS number_is FROM report_blocks b "
                 "JOIN report_pages p ON p.report_page_id = b.report_page_id WHERE b.deleted_at IS NULL AND p.deleted_at IS NULL")


# ------------------------------------------------------------------------------- in a block
@needs_browser
@pytest.mark.parametrize(("which", "name"), [*(("open", name) for name in PAGES), *(("fresh", name) for name in FRESH)])
def test_nothing_of_a_reports_body_stands_outside_a_block(seen, which, name):
    assert seen(f"{which} {name}")["outside"] == []


@needs_browser
def test_what_the_server_page_says_when_it_has_no_data_stands_in_a_block(seen):
    assert seen("gone")["outside"] == []


@needs_browser
@each_page
def test_no_block_stands_in_another(seen, name):
    assert seen(f"open {name}")["inside_another"] == []


# ------------------------------------------------------------------------------- one under another, each as wide as the page
@needs_browser
@each_page
@pytest.mark.parametrize("width", WIDTHS)
def test_every_block_takes_the_whole_width_of_the_page(seen, name, width):
    """From the menu to the window's edge, but for one margin, the same on both sides and for every block."""
    look = seen(f"open {name}")["widths"][str(width)]
    left, right = look["column"]
    margins = {(round(at["left"] - left), round(right - at["right"])) for _code, at in look["blocks"]}
    assert len(margins) == 1, {code: (at["left"], at["right"]) for code, at in look["blocks"]}
    [(before, after)] = margins
    assert before == after <= 48


@needs_browser
@each_page
@pytest.mark.parametrize("width", WIDTHS)
def test_no_two_blocks_stand_side_by_side(seen, name, width):
    blocks = seen(f"open {name}")["widths"][str(width)]["blocks"]
    assert [(one, other) for (one, above), (other, below) in zip(blocks, blocks[1:]) if below["top"] < above["bottom"] - 1] == []


@needs_browser
@each_page
def test_no_two_tables_stand_side_by_side(seen, name):
    """Inside a block either, every fold of the page open."""
    assert seen(f"open {name}")["beside"] == []


@needs_browser
@each_page
def test_a_block_put_after_any_other_has_a_line_of_its_own(seen, name):
    put = seen(f"open {name}")["put"]
    assert put and [code for code, whole in put if not whole] == []


# ------------------------------------------------------------------------------- its number
@each_kind
def test_there_is_a_number_free_between_any_two_blocks(monkeypatch, page):
    blocks = report_blocks.BLOCKS[page]
    for place, (above, below) in enumerate(zip(blocks, blocks[1:]), 1):
        between = report_blocks.Block((above.number + below.number) / 2, "one_more", "table", "One more")
        with monkeypatch.context() as patch:
            patch.setitem(report_blocks.BLOCKS, page, (*blocks[:place], between, *blocks[place:]))
            report_blocks.held_to_their_numbers(page, report_blocks.BLOCKS[page])
            assert report_blocks.codes(page)[place - 1:place + 2] == (above.code, "one_more", below.code)


@needs_browser
@each_page
def test_what_a_reader_sees_is_in_the_order_of_the_numbers_the_store_holds(seen, stored, name):
    numbers = {row["code"]: row["number"] for row in stored if row["page"] == CODES[name]}
    drawn = seen(f"open {name}")["codes"]
    assert [code for code in drawn if code not in numbers] == [], "a block on the page that is no row of the store"
    assert [numbers[code] for code in drawn] == sorted({numbers[code] for code in drawn})


@needs_browser
def test_the_script_of_the_server_page_draws_by_the_numbers_and_names_set_in_the_store(tmp_path, monkeypatch):
    """The other pages are put together by the builder (``tests/db``); this one's blocks are drawn in the browser."""
    node = Node(tmp_path / "open", monkeypatch)
    store, page = ReportPagesStore(node.path), "server_metrics"
    store.set_block(page=page, block="checks", number=4.5, by="dba")
    store.set_block(page=page, block="problems", number=99, title="To do <b> & soon", by="dba")
    store.set_block(page=page, block="verdict", title="How it is", by="dba")
    node.publish()
    ask = """await still(); const at = code => one(`[data-block="${code}"]`);
return {codes: all("[data-block]").filter(seen).map(el => el.dataset.block), problems: words(at("problems").querySelector("h2, summary")), verdict: words(at("verdict"))};"""
    said = Answers([Look("server", server_report.page_href(PG), ask)]).ask(tmp_path, tmp_path / "browser")("server")

    numbers = {block["code"]: block["number"] for one in store.declared() if one["code"] == page for block in one["blocks"]}
    assert said["codes"] == sorted(said["codes"], key=numbers.get) and said["codes"][-1] == "problems"
    assert said["codes"][said["codes"].index("verdict") + 1] == "checks"
    assert said["problems"].startswith("To do <b> & soon") and "what needs doing" not in said["problems"]
    assert "How it is" not in said["verdict"]


# ------------------------------------------------------------------------------- its row
def test_every_block_is_a_row_that_says_all_of_itself(stored):
    declared = {(page, block.code): (float(block.number), block.kind, block.title, block.when, block.repeats)
                for page, blocks in report_blocks.BLOCKS.items() for block in blocks}
    assert {(row["page"], row["code"]): (row["number"], row["kind"], row["title"], row["shown_when"], row["repeats"]) for row in stored} == declared
    for row in stored:
        assert row["number_is"] == "real", (row["page"], row["code"])
        assert all(str(row[name] or "").strip() for name in ("code", "kind", "shown_when", "written_by", "created_at", "updated_at"))


def test_every_block_has_a_name_in_the_store(stored):
    """The operator, 2026-12-31: all of them are named, a picker, a filter and a legend too."""
    assert [f"{row['page']}.{row['code']}" for row in stored if not row["title"].strip()] == []


@pytest.mark.parametrize(("table", "primary", "foreign"), [
    ("report_pages", "report_page_id", {("parent_page_id", "report_pages", "report_page_id")}),
    ("report_blocks", "report_block_id", {("report_page_id", "report_pages", "report_page_id")}),
    ("report_block_settings", "report_block_setting_id", {("report_block_id", "report_blocks", "report_block_id")})])
def test_each_table_of_the_declaration_has_its_primary_and_its_foreign_key(folders, table, primary, foreign):
    path = folders.root / "node" / "store.sqlite"
    assert [row["name"] for row in _rows(path, f"PRAGMA table_info({table})") if row["pk"]] == [primary]
    assert {(row["from"], row["table"], row["to"]) for row in _rows(path, f"PRAGMA foreign_key_list({table})")} == foreign
    assert _rows(path, f"PRAGMA foreign_key_check({table})") == [], "a row whose parent is not there"


@pytest.mark.parametrize(("change", "refused"), [
    ("report_page_id = 9999", "FOREIGN KEY"), ("report_page_id = NULL", "NOT NULL"), ("number = NULL", "NOT NULL"),
    ("code = 'drills'", "UNIQUE"), ("kind = 'a kind nobody knows'", "CHECK")])
def test_the_store_takes_no_block_without_its_page_its_number_or_a_name_of_its_own(tmp_path, change, refused):
    store = ReportPagesStore(tmp_path / "store.sqlite")
    store.sync()
    with pytest.raises(sqlite3.IntegrityError, match=refused), store.connect() as conn:
        conn.execute(f"UPDATE report_blocks SET {change} WHERE code = 'restore_points'")
