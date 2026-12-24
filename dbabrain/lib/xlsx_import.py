"""Read one sheet out of an XLSX, and build a table from it on any engine dbabrain knows.

The mirror of :mod:`dbabrain.lib.xlsx_export`, and written the same way and for the same
reason: **standard library only**. openpyxl would be a new image dependency, so every operator
who wanted to load a spreadsheet would first need a rebuild and a redeploy. An XLSX is a zip of
XML parts; reading the handful that matter is less code than the dependency is trouble.

What a caller gets is deliberately narrow — *one* sheet, a header row, then data rows, every
value as text:

    columns, rows = read_sheet(xlsx_bytes)

Everything lands as ``NVARCHAR(4000)`` (or the engine's equivalent) because the source is a
spreadsheet: a column of order numbers is text in one row and a number in the next, and Excel
itself does not know which the author meant. Guessing a type per column and being wrong once
costs more than one CAST at read time. The caller who knows better can ALTER afterwards.

Dates are the one place this module *does* interpret. Excel stores a date as a number plus a
style, so a date column read literally arrives as ``45678`` — not wrong, but useless, and the
most common column in an operational spreadsheet. So ``xl/styles.xml`` is parsed far enough to
know which cells are date-formatted, and those are rendered ISO. Nothing else is converted.
"""

from __future__ import annotations

from dbabrain.lib import errors
import base64
import datetime as _datetime
import io
import re
import secrets as _secrets
import struct
import zipfile
import zlib
from typing import Any, Callable, Iterator
from xml.parsers import expat


class XlsxImportError(errors.DbaBrainError, RuntimeError):
    """A user-facing failure: not a workbook, no sheet, an unreadable part, an empty header."""

    kind = errors.KIND_REQUEST


# Every part names its elements in the SpreadsheetML namespace, and every reader here strips it rather
# than matching on the full name — a workbook written by LibreOffice or by Google Sheets carries
# the same local names under prefixes that are not worth enumerating.
_RELS_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

#: Excel's built-in number formats that mean "this is a date/time". Anything else numeric is a
#: number. 14-22 are the date and time formats; 45-47 are the elapsed-time ones.
_BUILTIN_DATE_FORMATS = frozenset(range(14, 23)) | {45, 46, 47}

#: A custom format code (numFmtId >= 164) is a date when it contains a date/time token outside
#: quoted literal text. `[Red]`-style colour blocks and quoted strings are stripped first so a
#: format like `"Delivered"0.00` is not read as a date because of the `d` in the word.
_DATE_TOKEN = re.compile(r"[ymdhs]", re.IGNORECASE)
_FORMAT_NOISE = re.compile(r'"[^"]*"|\[[^\]]*\]|\\.')

#: Excel's epoch. Serial 1 is 1900-01-01, but Excel also believes 1900 was a leap year, so every
#: serial from 61 up is one day ahead of reality against a 1899-12-31 base. Anchoring at
#: 1899-12-30 makes serial >= 61 correct, which is every date anyone actually stores.
_EXCEL_EPOCH = _datetime.datetime(1899, 12, 30)

#: What one cell may carry into a column typed NVARCHAR(4000). Longer is refused rather than
#: silently clipped: a truncated value that looks complete is worse than a rejected load.
MAX_TEXT_LENGTH = 4000

#: Upper bound on rows read from one file, so a runaway upload cannot exhaust memory on the
#: worker. The caller is told when it bites rather than getting a short table it believes is whole,
#: and any caller who needs more passes ``max_rows``. Raised from 100k on 2026-08-15: the cap was
#: sized for a Telegram attachment when Telegram attachments were capped at 1 MB, and a normal
#: operational extract — a year of leave records, a stock file — goes past 100k rows.
DEFAULT_MAX_ROWS = 1_000_000

#: A sheet's columns, A to XFD. A cell that names one past it is refused: its row is filled with empty cells up to it, and
#: a workbook of 1 KB with one cell far out took a gigabyte.
MAX_COLUMNS = 16_384

#: What an empty cell takes: its place in the row's list. A short row is filled up to the header's width, so a wide header
#: over a million empty rows is a table of a hundred gigabytes out of a file of a few hundred KB.
CELL_BYTES = struct.calcsize("P")

#: What no workbook reaches and a file made to take the memory does: elements inside one another, different names in one part,
#: and bytes that belong to one tag. The parser keeps each of the three, at twenty times its size in the file and more.
_MAX_DEPTH, _MAX_NAMES, _MAX_TAG_BYTES = 256, 20_000, 1024 * 1024

#: How much of a part is unpacked at a time. Small, because the rows in one piece are filled out before the first is looked at.
_PIECE_BYTES = 8192


class ReadBudget:
    """The megabytes a file may still come to while it is read: a part is taken from them before it is unpacked, a row of
    the table before it is kept.

    A workbook of 100 KB can unpack to gigabytes, and sending one to the bot takes no more than the right to load a table.
    The limit is the caller's (``max_unpacked_mb``) and has no default here: how much memory a node can spare is known
    where its configuration is written.
    """

    def __init__(self, max_unpacked_mb: int) -> None:
        self.stated = max_unpacked_mb
        self._left = max_unpacked_mb * 1024 * 1024

    def take(self, size: int, what: str) -> None:
        self._left -= size
        if self._left < 0:
            raise XlsxImportError(
                f"The file comes to more than {self.stated} MB when it is read, the most max_unpacked_mb allows: it was passed "
                f"at {what}. Nothing was loaded. Send the one sheet in a file of its own, or in parts, or state a higher "
                "max_unpacked_mb.")


def _local(tag: str) -> str:
    """The local name of a namespaced XML tag."""
    return tag.rsplit("}", 1)[-1]


def decode_payload(data: Any, *, field: str = "xlsx_base64") -> bytes:
    """Accept the workbook as base64 text (what a JSON request can carry) or as raw bytes."""
    if isinstance(data, (bytes, bytearray)):
        return bytes(data)
    text = str(data or "").strip()
    if not text:
        raise XlsxImportError(f"{field} is empty.")
    # A data: URI or a stray newline-wrapped paste is the normal way this arrives from a form.
    if text.startswith("data:"):
        text = text.split(",", 1)[-1]
    text = "".join(text.split())
    try:
        return base64.b64decode(text, validate=True)
    except Exception as exc:  # noqa: BLE001 - a bad paste is a message, not a trace.
        raise XlsxImportError(f"{field} is not valid base64: {exc}") from exc


def column_index(reference: str) -> int:
    """``A1`` -> 0, ``B2`` -> 1, ``AA7`` -> 26. Zero-based, ignoring the row part.

    Cells are placed by this rather than by arrival order, because Excel omits empty cells
    entirely: a row whose second column is blank writes A and C, and reading positionally
    shifts every later value one column left for that row only.
    """
    index = 0
    for char in reference:
        if not char.isalpha():
            break
        index = index * 26 + (ord(char.upper()) - ord("A") + 1)
        if index > MAX_COLUMNS:
            raise XlsxImportError(f"The sheet names a cell past its last column, XFD: {reference[:20]!r}.")
    return index - 1 if index else 0


def _walk(archive: zipfile.ZipFile, name: str, budget: ReadBudget, *,
          start: Callable[[str, dict[str, str], int], None], end: Callable[[str, int], None] | None = None,
          text: Callable[[str], None] | None = None) -> Iterator[None]:
    """Read one part and tell the caller of each element as it comes; control is given back after each piece.

    ``start(name, attributes, depth)``, ``end(name, depth)`` and ``text(characters)``; names are local, the root's depth is
    1. ``KeyError`` when the workbook has no such part. No tree is built: as one, a part takes twenty times its size, and
    the budget would hold a twentieth of what it says.

    The part's size is what the archive's directory says, which the file's maker wrote. One that holds more is cut there and
    fails its checksum - because it is read a piece at a time: ``archive.read`` unpacks up to 2 GB and cuts afterwards.
    """
    info = archive.getinfo(name)
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        # The two an office file uses, and the two that unpack no more than they are asked for.
        raise XlsxImportError(f"{name} is packed in a way no workbook is. Re-save the file as .xlsx.")
    budget.take(info.file_size, f"its part {name}, {info.file_size / (1024 * 1024):,.1f} MB unpacked")
    names: dict[str, str] = {}
    depth = unseen = 0

    def refuse(what: str) -> None:
        raise XlsxImportError(f"{name} {what}, as no workbook does. Nothing was loaded.")

    def on_start(tag: str, attributes: dict[str, str]) -> None:
        nonlocal depth, unseen
        depth += 1
        unseen = 0
        if depth > _MAX_DEPTH:
            refuse(f"holds elements more than {_MAX_DEPTH} deep")
        start(_local(tag), attributes, depth)

    def on_end(tag: str) -> None:
        nonlocal depth, unseen
        unseen = 0
        if end is not None:
            end(_local(tag), depth)
        depth -= 1

    def on_text(characters: str) -> None:
        nonlocal unseen
        unseen = 0
        if text is not None:
            text(characters)

    parser = expat.ParserCreate(None, "}", names)
    parser.buffer_text = True
    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = on_start, on_end, on_text
    # The entities a document type declares come to a hundred times the part before the parser itself objects.
    parser.StartDoctypeDeclHandler = lambda *_declared: refuse("declares a document type")
    with archive.open(info) as stream:
        while piece := stream.read(_PIECE_BYTES):
            unseen += len(piece)
            parser.Parse(piece, False)
            if unseen > _MAX_TAG_BYTES:
                refuse("has a tag of more than a megabyte")
            if len(names) > _MAX_NAMES:
                refuse(f"uses more than {_MAX_NAMES:,} different names")
            yield
        parser.Parse(b"", True)
    yield


def _read_whole(walk: Iterator[None]) -> None:
    for _piece in walk:
        pass


def _date_style_ids(archive: zipfile.ZipFile, budget: ReadBudget) -> set[int]:
    """Which style indexes format their cell as a date.

    Two hops: ``cellXfs`` maps a cell's ``s`` attribute to a ``numFmtId``, and the id is either
    one of Excel's built-ins or defined in ``numFmts``. A workbook with no styles part (rare, but
    a machine-generated one can omit it) simply has no date columns.
    """
    custom: dict[int, str] = {}
    formats: list[int | None] = []
    container = 0  # The depth of the open cellXfs; 0 outside it.

    def start(name: str, attributes: dict[str, str], depth: int) -> None:
        nonlocal container
        if name == "cellXfs":
            container = depth
        elif name == "numFmt":
            try:
                custom[int(attributes.get("numFmtId", "-1"))] = attributes.get("formatCode", "")
            except ValueError:
                pass
        elif name == "xf" and container and depth == container + 1:
            try:
                formats.append(int(attributes.get("numFmtId", "0")))
            except ValueError:
                formats.append(None)

    def end(_name: str, depth: int) -> None:
        nonlocal container
        if depth == container:
            container = 0

    try:
        _read_whole(_walk(archive, "xl/styles.xml", budget, start=start, end=end))
    except (KeyError, expat.ExpatError):
        return set()

    def is_date_format(fmt_id: int | None) -> bool:
        if fmt_id in _BUILTIN_DATE_FORMATS:
            return True
        code = custom.get(fmt_id) if fmt_id is not None else None
        if not code:
            return False
        return bool(_DATE_TOKEN.search(_FORMAT_NOISE.sub("", code)))

    dates = {fmt_id for fmt_id in set(formats) if is_date_format(fmt_id)}
    return {position for position, fmt_id in enumerate(formats) if fmt_id in dates}


def _shared_strings(archive: zipfile.ZipFile, budget: ReadBudget) -> list[str]:
    """The workbook's string pool. Most text cells are a pointer into this rather than a value."""
    pool: list[str] = []
    said: list[str] = []
    in_text = False

    def start(name: str, _attributes: dict[str, str], _depth: int) -> None:
        nonlocal in_text
        in_text = name == "t"

    def text(characters: str) -> None:
        if in_text:
            said.append(characters)

    def end(name: str, depth: int) -> None:
        nonlocal in_text
        in_text = False
        if name == "si" and depth == 2:
            # A rich-text cell splits its text across <r><t> runs; concatenating them is what Excel
            # displays. Ignoring the runs would read a formatted header as empty.
            pool.append("".join(said))
            said.clear()

    try:
        _read_whole(_walk(archive, "xl/sharedStrings.xml", budget, start=start, end=end, text=text))
    except KeyError:
        return []
    except expat.ExpatError as exc:
        raise XlsxImportError(f"sharedStrings.xml is not readable: {exc}") from exc
    return pool


def _first_sheet_path(archive: zipfile.ZipFile, budget: ReadBudget) -> str:
    """The part path of the first sheet in the workbook's own order.

    Zip order is not sheet order, and ``sheet1.xml`` is not reliably the first tab — a workbook
    whose sheets were reordered keeps its original file names. So the answer comes from
    ``workbook.xml`` plus the relationship table, exactly as Excel resolves it.
    """
    sheets: list[str] = []
    targets: dict[str, str] = {}

    def a_sheet(name: str, attributes: dict[str, str], _depth: int) -> None:
        if name == "sheet":
            sheets.append(attributes.get(f"{_RELS_NS}}}id", ""))

    def a_relationship(_name: str, attributes: dict[str, str], depth: int) -> None:
        if depth == 2:
            targets.setdefault(attributes.get("Id", ""), attributes.get("Target", ""))

    try:
        _read_whole(_walk(archive, "xl/workbook.xml", budget, start=a_sheet))
    except KeyError as exc:
        raise XlsxImportError("Not an XLSX workbook: xl/workbook.xml is missing.") from exc
    except expat.ExpatError as exc:
        raise XlsxImportError(f"xl/workbook.xml is not readable: {exc}") from exc
    relationship_id = sheets[0] if sheets else ""
    if not relationship_id:
        raise XlsxImportError("The workbook declares no sheets.")

    try:
        _read_whole(_walk(archive, "xl/_rels/workbook.xml.rels", budget, start=a_relationship))
    except (KeyError, expat.ExpatError) as exc:
        raise XlsxImportError(f"The workbook's relationship table is unreadable: {exc}") from exc
    if relationship_id in targets:
        target = targets[relationship_id]
        return target[1:] if target.startswith("/") else f"xl/{target.lstrip('./')}"
    raise XlsxImportError(f"The workbook names sheet {relationship_id} but no part matches it.")


def _cell_text(value: str, cell_type: str, style: str, pool: list[str],
               date_styles: set[int]) -> str:
    """One cell as the text that will be stored."""
    if cell_type == "s":
        try:
            return pool[int(value)]
        except (ValueError, IndexError):
            return ""
    if cell_type == "b":
        return "TRUE" if value == "1" else "FALSE"
    if cell_type in ("str", "inlineStr", "e"):
        return value
    if value == "":
        return ""
    # Numeric. Only a date-styled cell is reinterpreted; see the module docstring.
    try:
        style_index = int(style) if style else 0
    except ValueError:
        style_index = 0
    if style_index in date_styles:
        try:
            moment = _EXCEL_EPOCH + _datetime.timedelta(days=float(value))
        except (ValueError, OverflowError):
            return value
        if moment.time() == _datetime.time(0, 0):
            return moment.date().isoformat()
        return moment.isoformat(sep=" ")
    # An integer-valued float reads as `12` rather than `12.0`: the spreadsheet showed `12`, and
    # a loaded table that says otherwise is a difference the operator has to explain.
    try:
        number = float(value)
    except ValueError:
        return value
    if number.is_integer() and abs(number) < 1e15:
        return str(int(number))
    return value


def _iter_rows(archive: zipfile.ZipFile, sheet_path: str, pool: list[str],
               date_styles: set[int], budget: ReadBudget) -> Iterator[list[str]]:
    """Stream the sheet's rows, each padded to its own last populated column."""
    ready: list[list[str]] = []
    row: list[str] = []
    cell: dict[str, str] = {}
    cell_depth = 0  # 0 outside a cell.
    inline = False
    value = ""
    said: list[str] | None = None  # What the open <v>, or an inline string's <t>s, say so far.
    listening = False

    def start(name: str, attributes: dict[str, str], depth: int) -> None:
        nonlocal row, cell, cell_depth, inline, value, said, listening
        listening = False
        if name == "row":
            row = []
        elif name == "c":
            cell, cell_depth, inline, value, said = attributes, depth, False, "", None
        elif cell_depth and depth == cell_depth + 1 and name in ("v", "is"):
            said, inline = [], inline or name == "is"
            listening = name == "v"
        elif said is not None and name == "t":
            listening = True

    def text(characters: str) -> None:
        if listening:
            said.append(characters)

    def end(name: str, depth: int) -> None:
        nonlocal cell_depth, value, said, listening
        listening = False
        if said is not None and depth == cell_depth + 1 and name in ("v", "is"):
            value, said = "".join(said), None
        elif name == "c" and depth == cell_depth:
            index = column_index(cell.get("r", ""))
            while len(row) <= index:
                row.append("")
            row[index] = _cell_text(value, "inlineStr" if inline else cell.get("t", ""), cell.get("s", ""),
                                    pool, date_styles)
            cell_depth = 0
        elif name == "row":
            ready.append(row)

    try:
        for _piece in _walk(archive, sheet_path, budget, start=start, end=end, text=text):
            yield from ready
            ready.clear()
    except KeyError as exc:
        raise XlsxImportError(f"The workbook names {sheet_path} as its first sheet and does not hold it.") from exc
    except expat.ExpatError as exc:
        raise XlsxImportError(f"{sheet_path} is not readable: {exc}") from exc


def header_names(raw: list[str]) -> list[str]:
    """Column names from the header row: never blank, never duplicated.

    A spreadsheet's header row is written for a human. Blank and repeated cells are normal in
    one and illegal as column names, so both are resolved here rather than at CREATE TABLE time
    where the engine's error would name a column the operator cannot find in their file.

    Public because :mod:`dbabrain.lib.delimited_import` reads the same header row out of a text
    file: two implementations of "what are this file's column names" would disagree about blanks
    and duplicates, and the operator would get different tables from the same data depending on
    which format they happened to attach.
    """
    names: list[str] = []
    seen: dict[str, int] = {}
    for position, cell in enumerate(raw, start=1):
        name = " ".join(str(cell or "").split()).strip()
        if not name:
            name = f"column_{position}"
        if len(name) > 128:
            name = name[:128]
        key = name.lower()
        if key in seen:
            seen[key] += 1
            name = f"{name}_{seen[key]}"
        else:
            seen[key] = 1
        names.append(name)
    return names


def read_sheet(payload: Any, *, max_unpacked_mb: int, max_rows: int = DEFAULT_MAX_ROWS) -> dict[str, Any]:
    """Read the first sheet of a workbook.

    ``payload`` is raw bytes or base64 text; ``max_unpacked_mb`` is what the parts that are read, unpacked, and the table
    read from them may come to (:class:`ReadBudget`). Returns::

        {"columns": ["Order No", "Ship Date", ...],
         "rows": [["AA2608/01902", "2026-08-12", ...], ...],
         "row_count": 1234, "truncated": false, "sheet": "xl/worksheets/sheet1.xml",
         "format": "xlsx"}

    Every value is a string; see the module docstring for why.
    """
    data = decode_payload(payload)
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise XlsxImportError(
            "Not an XLSX file (it is not a zip). A .xls saved by an old Excel is a different "
            "format entirely — re-save it as .xlsx."
        ) from exc

    header: list[str] | None = None
    rows: list[list[str]] = []
    truncated = False
    budget = ReadBudget(max_unpacked_mb)
    try:
        with archive:
            sheet_path = _first_sheet_path(archive, budget)
            pool = _shared_strings(archive, budget)
            date_styles = _date_style_ids(archive, budget)
            for row in _iter_rows(archive, sheet_path, pool, date_styles, budget):
                if header is None:
                    # Leading blank rows are common in exported reports; the header is the first row
                    # that says anything at all.
                    if not any(cell.strip() for cell in row):
                        continue
                    header = header_names(row)
                    continue
                if len(rows) >= max_rows:
                    truncated = True
                    break
                budget.take(CELL_BYTES * len(header), f"row {len(rows) + 1:,} of a table of {len(header):,} columns")
                while len(row) < len(header):
                    row.append("")
                rows.append(row[:len(header)])
    except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise XlsxImportError(f"The workbook is damaged: {exc}. Nothing was loaded.") from exc

    if header is None:
        raise XlsxImportError("The sheet is empty: no header row to take column names from.")
    return {
        "columns": header,
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
        "sheet": sheet_path,
        # The last three exist so a caller that took either this or `delimited_import.read_table`
        # can describe what it read without first knowing which one answered.
        "format": "xlsx",
        "delimiter": "",
        "encoding": "",
    }


def generate_table_name(prefix: str = "temp") -> str:
    """``temp_3f9a1c4e`` — the default when the caller names no table.

    Random rather than sequential or timestamped: two uploads in the same second must not
    collide, and nothing here can see the target's existing tables before it connects.
    """
    return f"{prefix}_{_secrets.token_hex(4)}"
