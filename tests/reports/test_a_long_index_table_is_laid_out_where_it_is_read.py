"""An index page of 71,000 rows answers its reader while it loads, and still holds every row.

The largest instance's page is 22 MB and 1.3 million nodes. Laid out whole, it held the browser for 28 seconds before
one click was answered. Its long tables are cut into parts the browser lays out only when they near the window - and
because the browser's own search, a copy and a printout must find what they always found, every row stays in the page.

What can go wrong is in these tests: a row lost or moved at a cut, a column that stands in another place in the next
part, and the line under a row missing where one part ends.
"""

from __future__ import annotations

import re

from dbabrain.reports import index_report as ir
from dbabrain.reports import long_table

HEAD = ["Index", "id", "updates", "last_read", "State"]


def _rows(count: int) -> list[list[str]]:
    return [[f"APP.dbo.Orders.IX_{n:06d}", str(n % 9), str(n * 7), "2026-12-23 01:02:49" if n % 3 else "never", "USED"]
            for n in range(count)]


def _shown(html: str) -> list[list[str]]:
    """Every row a reader sees, headings too: not the parts' own hidden ones."""
    return [re.findall(r"<t[hd]>(.*?)</t[hd]>", row, re.S)
            for row in re.findall(r"<tr>(.*?)</tr>", html, re.S)]


def _hidden(html: str) -> list[str]:
    return re.findall(r"<tr class='widths' aria-hidden='true'>(<td>.*?)</tr>", html, re.S)


def test_every_row_is_in_the_page_once_and_in_its_order():
    rows = _rows(3 * long_table.PART_ROWS + 17)
    html = long_table.render(HEAD, rows)
    assert html.count('<div class="tbl-part"') == 4
    assert _shown(html) == [HEAD, *rows], "the headings once, then every row"


def test_a_table_of_one_part_stays_one_table():
    rows = _rows(long_table.PART_ROWS)
    html = long_table.render(HEAD, rows)
    assert "tbl-part" not in html and html.count("<table>") == 1 and _shown(html) == [HEAD, *rows]
    assert long_table.render(HEAD, _rows(long_table.PART_ROWS + 1)).count("<table>") == 2


def test_each_part_carries_the_same_widths_so_a_column_stands_in_one_place():
    """Two parts size their columns apart: one that holds only ``never`` would be a third as wide as its neighbour."""
    rows = _rows(2 * long_table.PART_ROWS)
    for row in rows[long_table.PART_ROWS:]:
        row[3] = "never"
    html = long_table.render(HEAD, rows)
    widths = _hidden(html)
    assert len(widths) == 2 and widths[0] == widths[1]
    assert "2026-12-23 01:02:49" in widths[1], "the part of nothing but 'never' is as wide as the one with the times"
    # The headings size a column too, and are read once.
    assert html.count("<th>last_read</th>") == 2 and html.count("<thead><tr>") == 1


def test_the_widest_value_is_not_the_longest_one():
    """The page's face is proportional: nine 9s are wider than eleven 1s."""
    values = {"1" * 11, "9" * 9, *(str(n) for n in range(1, 2000))}
    assert long_table._widest(values).splitlines()[0] == "9" * 9


def test_a_cell_that_breaks_at_a_space_counts_by_its_widest_word_too():
    values = {"a b c d e f g h i j k l m n o p", "INACCESSIBLE", *(f"a b c {n} d e f g h i j k" for n in range(20))}
    assert "INACCESSIBLE" in long_table._widest(values).splitlines()


def test_what_a_hidden_row_holds_is_neither_seen_read_nor_taking_room():
    css = long_table.CSS
    assert ".tbl-part tr.widths{visibility:collapse}" in css, "collapse: no height, not searched, still a column's width"
    assert "aria-hidden='true'" in long_table.render(HEAD, _rows(long_table.PART_ROWS + 1))


def test_the_line_under_a_row_is_there_where_a_part_ends():
    """Tabler takes the line off a table's last row: without this rule one row in 250 ran into the next."""
    rule = re.search(r"\.tbl-part:not\(:last-child\)>table>tbody>tr:last-child>td\{([^}]*)\}", long_table.CSS)
    assert rule and "border-bottom:var(--tblr-border-width) solid" in rule[1] and "border-color:inherit" in rule[1]


def test_a_part_is_laid_out_near_the_window_and_always_on_paper():
    assert ".tbl-part{content-visibility:auto" in long_table.CSS
    assert "@media print{.tbl-part{content-visibility:visible}}" in long_table.CSS


def test_the_index_page_draws_its_long_table_in_parts_with_the_look_of_every_table(tmp_path):
    count = 2 * long_table.PART_ROWS + 5
    entry = {"server_id": "ACME-1", "ip": "", "collected_at": "", "totals": {"indexes_total": count}, "databases": [],
             "disabled": [], "droppable": [], "fragmented": [],
             "indexes": [{"item": f"APP.dbo.Orders.IX_{n:06d}", "index_id": 2, "type": "NONCLUSTERED", "is_unique": False,
                          "is_primary": False, "is_uq_constr": False, "has_filter": False, "is_disabled": False,
                          "seeks": n, "scans": 0, "lookups": 0, "writes": n, "last_read": "never", "last_stats": "never",
                          "kind": "USED"} for n in range(count)]}
    page = ir.write_index_report_html(entry, ir.format_index_report(entry, limit=None), tmp_path).read_text(encoding="utf-8")
    assert page.count('<div class="tbl-part"') == 3
    assert re.findall(r"<td>(APP\.dbo\.Orders\.IX_\d+)</td>", page) == [f"APP.dbo.Orders.IX_{n:06d}" for n in range(count)]
    # Tabler's table rules are carried to a part's table as to any other: without them the part is a bare table.
    assert ".tbl-part>table>:not(caption)>*>*{padding:.25rem .25rem}" in page.replace(".tbl-scroll>table>:not(caption)>*>*,", "")
