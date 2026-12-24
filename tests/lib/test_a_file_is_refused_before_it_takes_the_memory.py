"""A file sent to be made a table is held to what it comes to when it is read, before it is read.

A workbook is a zip of XML, and a hundred kilobytes of it unpack to hundreds of megabytes; one of the twenty megabytes Telegram
carries, to as much as the machine has. Whoever may load a table - or whoever gave them the file - could end the processes
beside it. So the caller states the most a file may come to (``max_unpacked_mb``), and three things are taken from it
before they are in memory: each part that is read, the text file itself, and the table - whose short rows are filled out to
the header, so that it can be a thousand times the file.

A limit on the size a file *says* holds nothing unless reading costs about that size. So a part is read without a tree of
it, never unpacked past what its directory entry says, and refused where it does what no workbook does.
"""

import io
import struct
import tracemalloc
import zipfile

import pytest

from dbabrain.lib import delimited_import, xlsx_import
from dbabrain.lib.xlsx_import import XlsxImportError

MB = 1024 * 1024
STRINGS, STYLES, SHEET = "xl/sharedStrings.xml", "xl/styles.xml", "xl/worksheets/sheet1.xml"
ONE_ROW = '<row><c r="A1" t="str"><v>name</v></c></row><row><c r="A2"><v>7</v></c></row>'


def _book(rows: str = ONE_ROW, *, packed: int = zipfile.ZIP_DEFLATED, **parts: str | bytes) -> bytes:
    """A workbook of one sheet; ``strings`` and ``styles`` are its other parts, ``other`` a part nothing reads."""
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w", packed) as archive:
        archive.writestr("xl/workbook.xml", '<workbook xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/'
                                            'relationships"><sheets><sheet name="a" r:id="rId1"/></sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels",
                         '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        archive.writestr(SHEET, f"<worksheet><sheetData>{rows}</sheetData></worksheet>")
        for key, name in (("strings", STRINGS), ("styles", STYLES), ("other", "xl/worksheets/sheet2.xml")):
            if key in parts:
                archive.writestr(name, parts[key])
    return held.getvalue()


def _peak(read) -> int:
    tracemalloc.start()
    try:
        read()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def _refusal(data: bytes, limit: int = 4) -> str:
    with pytest.raises(XlsxImportError) as refused:
        xlsx_import.read_sheet(data, max_unpacked_mb=limit)
    return str(refused.value)


def test_a_part_over_the_limit_is_refused_and_never_opened(monkeypatch):
    data = _book(strings="<sst>" + "<si><t>ab</t></si>" * (5 * MB // 18) + "</sst>")
    assert len(data) < 100 * 1024, "a small file, which is what makes it worth refusing by what it unpacks to"
    opened: list[str] = []
    real = zipfile.ZipFile.open
    monkeypatch.setattr(zipfile.ZipFile, "open",
                        lambda self, name, *a, **k: opened.append(getattr(name, "filename", name)) or real(self, name, *a, **k))

    said = _refusal(data)

    assert "max_unpacked_mb" in said and "4 MB" in said and STRINGS in said, said
    assert STRINGS not in opened


def test_the_parts_share_one_limit():
    """Three parts of two megabytes are six, whichever comes first."""
    two = 2 * MB
    data = _book(ONE_ROW + " " * two, strings="<sst>" + " " * two + "</sst>", styles="<s>" + " " * two + "</s>")

    assert SHEET in _refusal(data, 5), "the two before it fitted"
    assert xlsx_import.read_sheet(data, max_unpacked_mb=7)["rows"] == [["7"]]


def test_a_sheet_that_is_not_read_is_not_counted():
    data = _book(other="<worksheet>" + " " * (6 * MB) + "</worksheet>")

    assert xlsx_import.read_sheet(data, max_unpacked_mb=1)["rows"] == [["7"]]


def test_a_wide_header_over_empty_rows_is_refused_by_the_table_it_makes():
    header = "".join(f'<c r="{letters}1" t="str"><v>{letters}</v></c>' for letters in _letters(1000))
    data = _book(f"<row>{header}</row>" + "<row/>" * 5000)

    said = _refusal(data)

    assert "a table of 1,000 columns" in said, said
    assert xlsx_import.read_sheet(data, max_unpacked_mb=64)["row_count"] == 5000


def test_a_text_file_is_held_to_the_same_limit():
    wide = "\t".join(f"c{number}" for number in range(1000)).encode()

    with pytest.raises(delimited_import.DelimitedImportError, match="a table of 1,000 columns"):
        delimited_import.read_table(wide + b"\n" + b"x\n" * 5000, max_unpacked_mb=4)
    with pytest.raises(delimited_import.DelimitedImportError, match="the file itself"):
        delimited_import.read_table(b"a\tb\n" + b"1\t2\n" * (2 * MB // 4), max_unpacked_mb=1)


def test_a_cell_past_the_last_column_of_a_sheet_is_refused_before_its_row_is_filled():
    data = _book('<row><c r="A1" t="str"><v>a</v></c></row><row><c r="ZZZZZZ2"><v>1</v></c></row>')

    peak = _peak(lambda: _refusal(data))

    assert "XFD" in _refusal(data) and peak < MB
    assert xlsx_import.column_index("XFD7") == 16_383, "the last one there is"


def test_a_part_that_holds_more_than_it_says_is_not_unpacked_past_that():
    raw = bytearray(_book(strings="<sst>" + "<si/>" * (20 * MB // 5) + "</sst>"))
    entry = raw.rindex(STRINGS.encode()) - 46
    assert raw[entry:entry + 4] == b"PK\x01\x02"
    raw[entry + 24:entry + 28] = struct.pack("<I", 100)

    peak = _peak(lambda: _refusal(bytes(raw)))

    assert "damaged" in _refusal(bytes(raw)) and peak < 2 * MB, peak


@pytest.mark.parametrize("strings, said", [
    ('<!DOCTYPE sst [<!ENTITY a "aaaaaaaa">]><sst><si><t>' + "&a;" * 1000 + "</t></si></sst>", "document type"),
    (('<?xml version="1.0" encoding="utf-16"?><!DOCTYPE sst><sst/>').encode("utf-16"), "document type"),
    ("<sst>" + "<a>" * 5000, "deep"),
    ("<sst>" + "".join(f"<a{number}/>" for number in range(30_000)) + "</sst>", "different names"),
    ("<sst><si " + " ".join(f'a{number}="1"' for number in range(150_000)) + "/></sst>", "tag of more than a megabyte"),
], ids=["entities", "in another encoding", "nesting", "names", "one tag"])
def test_what_no_workbook_does_and_costs_the_parser_many_times_its_size_is_refused(strings, said):
    assert said in _refusal(_book(strings=strings), 64)


def test_a_part_packed_so_that_it_cannot_be_unpacked_piece_by_piece_is_refused():
    assert "packed in a way no workbook is" in _refusal(_book(packed=zipfile.ZIP_BZIP2))


@pytest.mark.parametrize("parts", [
    {"strings": "<sst>" + "<si/>" * (2 * MB // 5) + "</sst>"},
    {"styles": "<styleSheet><cellXfs>" + "<xf/>" * (2 * MB // 5) + "</cellXfs></styleSheet>"},
    {"rows": ONE_ROW + '<row><c r="A3"/></row>' * (2 * MB // 23)},
], ids=["strings", "styles", "rows"])
def test_reading_a_part_costs_a_few_times_its_size_and_not_a_tree_of_it(parts):
    data = _book(**parts)

    peak = _peak(lambda: xlsx_import.read_sheet(data, max_unpacked_mb=4))

    assert peak < 6 * 2 * MB, f"{peak / MB:.0f} MB for a part of 2 MB"


def test_a_sheet_that_is_not_xml_is_said_so_and_not_raised_as_an_internal_error():
    assert "not readable" in _refusal(_book("<row><c></row>"))


def _letters(count: int) -> list[str]:
    names = []
    for number in range(1, count + 1):
        name = ""
        while number:
            number, rest = divmod(number - 1, 26)
            name = chr(65 + rest) + name
        names.append(name)
    return names
