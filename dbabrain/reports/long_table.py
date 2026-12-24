"""A table of tens of thousands of rows that a browser lays out only where its reader looks.

The index page lists every index of an instance, because "is THIS index used?" has to be answerable there. On the
largest instance that is 71,000 rows of sixteen cells: 1.3 million nodes, and a browser that lays out every one before
it lets go of the page - half a minute in which nothing on it answers.

**Every row stays in the page.** Drawing rows from data as the reader scrolls is the usual answer and the wrong one
here: the browser's own search finds only what is in the document, and a name copied from one table is looked up in
another by exactly that. So the rows are cut into parts, each a table in a box with ``content-visibility: auto``: the
browser reads the part, finds text in it, prints it - and works out its layout only when it nears the window.

**The parts must read as one table.** A table sizes its columns from what is in them, so two parts would put the same
column in two places. Each part therefore carries the same hidden row: the table's own headings and, for every column
but the first, the widest values the whole table holds there. A row with ``visibility: collapse`` takes no height,
is not read, searched or copied, and still counts towards the width of its columns - so every part comes to the widths
the one table had. The first column is a name that may break anywhere, and takes a share of the table instead
(``index_report._INDEX_PAGE_CSS``): what it holds decides nothing.

Pure text, like :mod:`dbabrain.lib.page_style`.
"""

from __future__ import annotations

import heapq
import html
import re

#: The rows of one part; a table of no more stays one table. Fewer rows are more boxes to keep, more rows more work each
#: time one nears the window: from 100 to 500 the largest page took the same time.
PART_ROWS = 250

#: What a row is taken to be high before its part was ever laid out - two lines, a long name's height on a wide window.
#: Only the scroll bar's first guess: a part laid out once is remembered at its own height.
_ROW_PX = 44

#: How many values a column's width is taken from: the widest, and those holding the widest word (a cell may break at a
#: space). They are ranked by :data:`_ADVANCE`; the few after the first cover what a ranking leaves out - kerning, a
#: bold cell.
_WIDEST = 4

#: How far each printable ASCII character moves the line in the kit's face, in hundredths of its size (measured in the
#: browser): in a proportional face a 1 takes two thirds of a 9, so the longest value is not always the widest. Used to
#: rank a column's values and for nothing else; any other character counts as a letter.
_ADVANCE = dict(zip(range(32, 127), map(int, (
    "20 31 39 92 59 90 65 21 43 43 44 58 27 42 25 39 61 39 57 55 59 58 62 50 58 62 30 30 62 75 62 52 "
    "90 63 61 72 67 57 50 70 68 23 46 59 51 84 68 72 60 72 63 62 60 70 60 94 61 56 61 41 39 41 67 66 "
    "49 56 59 55 59 58 35 59 59 23 25 50 23 85 59 59 59 59 36 52 40 59 51 77 53 53 53 42 25 42 66"
).split())))

_TAG = re.compile(r"<[^>]*>")

CSS = (
    # As wide as the box, and wider only where the columns cannot be narrower: a part that is skipped has no width.
    ".tbl-parts{width:min-content;min-width:100%}"
    ".tbl-part{content-visibility:auto;contain-intrinsic-width:auto 0px}"
    ".tbl-part>table{margin:0}"
    # Only the last part ends the table: the others' last row keeps the line under every row (Tabler takes it off).
    ".tbl-part:not(:last-child)>table>tbody>tr:last-child>td{border-bottom:var(--tblr-border-width) solid;"
    "border-color:inherit}"
    ".tbl-part tr.widths{visibility:collapse}"
    ".tbl-part tr.widths>*{padding-block:0!important;border-width:0!important;line-height:0}"
    ".tbl-part tr.widths>td{white-space:pre-line}"
    "@media print{.tbl-part{content-visibility:visible}}"
)


def _wide(text: str) -> int:
    return sum(_ADVANCE.get(ord(char), 60) for char in text)


def _widest(values: set[str]) -> str:
    """The values that decide a column's width, one a line."""
    said = {value: html.unescape(_TAG.sub("", value)) for value in values if value}
    by_line = heapq.nlargest(_WIDEST, said, key=lambda value: (_wide(said[value]), value))
    by_word = heapq.nlargest(_WIDEST, said, key=lambda value: (max(map(_wide, said[value].split()), default=0), value))
    return "\n".join(dict.fromkeys(by_line + by_word))


def render(head: list[str], rows: list[list[str]]) -> str:
    """A report table (``.tbl-scroll``), its cells already HTML: one ``<table>``, or parts of :data:`PART_ROWS` rows."""
    heading = "<thead><tr>" + "".join(f"<th>{cell}</th>" for cell in head) + "</tr></thead>"
    lines = ["<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows]
    if len(rows) <= PART_ROWS:
        return "\n".join([f'<div class="tbl-scroll"><table>{heading}<tbody>', *lines, "</tbody></table></div>"])
    values: list[set[str]] = [set() for _ in head]
    for row in rows:
        for held, cell in zip(values, row):
            held.add(cell)
    widths = ("<tr class='widths' aria-hidden='true'><td></td>"
              + "".join(f"<td>{_widest(held)}</td>" for held in values[1:]) + "</tr>")
    hidden_heading = heading.replace("<tr>", "<tr class='widths' aria-hidden='true'>")
    out = ['<div class="tbl-scroll"><div class="tbl-parts">']
    for at in range(0, len(lines), PART_ROWS):
        part = lines[at:at + PART_ROWS]
        out.append(f'<div class="tbl-part" style="contain-intrinsic-height:auto {len(part) * _ROW_PX}px"><table>'
                   + (heading if not at else hidden_heading) + "<tbody>" + widths)
        out += part
        out.append("</tbody></table></div>")
    out.append("</div></div>")
    return "\n".join(out)
