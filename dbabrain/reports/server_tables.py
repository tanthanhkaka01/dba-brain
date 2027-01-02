"""``server-metrics.html``: the lists of what a server has, each whole in a table of its own.

Which metric is listed, in which columns and with which advice is ``reports_config.json`` ``server_tables``
(``lib/server_tables.py`` says what each field means); nothing here knows a metric by its name. A table grades nothing: a
service, a port or a right is not wrong by being there. What a row's metric says of it stands as it is, a section that was not
read is said to be not read, and a collection that failed says why instead of leaving an empty table.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from dbabrain.lib import server_tables as table_rules
from dbabrain.lib.coerce import as_float
from dbabrain.lib.json_io import load_json_file
from dbabrain.lib.store_reads import CHANGE_UNIT, SECTIONS_ITEM, SUMMARY_UNIT, UNREADABLE_UNIT
from dbabrain.reports import page_texts
from dbabrain.reports.server_series import metric_summary_items

_TABLES: dict[str, list[dict[str, Any]]] = {}

#: Where a fact of a message begins: at its start, or after what parts two of them.
_FACT = re.compile(r"(?:^|, | \| )([a-z][a-z0-9_]*)=")
#: The columns that are the row's own and not a fact of its message.
_OWN = {"item": "metric_item", "value": "metric_value", "unit": "metric_unit", "status": "status", "message": "message"}


def server_tables(path=None) -> list[dict[str, Any]]:
    """The tables this node's ``reports_config.json`` states, cached per file."""
    source = str(path or page_texts.REPORTS_CONFIG)
    if source not in _TABLES:
        _TABLES[source] = table_rules.stated_server_tables(load_json_file(Path(source)))
    return _TABLES[source]


def facts(message: Any) -> dict[str, str]:
    """The ``key=value`` facts of a message; a value runs to the next fact, so it may hold a comma or an equals sign."""
    text = str(message or "")
    found = list(_FACT.finditer(text))
    return {one.group(1): text[one.end():(found[place + 1].start() if place + 1 < len(found) else len(text))].strip()
            for place, one in enumerate(found)}


def _section(item: Any) -> str:
    return str(item or "").partition(":")[0]


def _holds(when: dict[str, list[str]], said: Any) -> bool:
    """Every field has one of its values: as the whole of it, or as a word of it (several ports, several programs)."""
    for field, values in when.items():
        text = str(said(field) or "").casefold()
        words = {text, *text.split()}
        if not words & {value.casefold() for value in values}:
            return False
    return True


def _in_order(cells: dict[str, Any]) -> list[tuple]:
    """A row's place among the others: by its columns from the left, a number by its size, digits inside a name too."""
    return [(0, float(cell), ()) if isinstance(cell, (int, float))
            else (1, 0.0, tuple((0, int(part), "") if part.isdecimal() else (1, 0, part) for part in re.split(r"(\d+)", str(cell).casefold()) if part))
            for cell in cells.values()]


def _row(row: dict[str, Any], table: dict[str, Any]) -> dict[str, Any]:
    known = facts(row.get("message"))

    def said(field: str) -> Any:
        return row.get(_OWN[field]) if field in _OWN else known.get(field)

    cells = {}  # by the field's name: what reads a page for somebody's names (common/showcase.py) knows them by it
    for column in table["columns"]:
        value = said(column["field"])
        number = as_float(value) if column.get("number") else None
        cells[column["field"]] = number if number is not None else str(value or "").strip()
    remarks = [remark["text"] for remark in table.get("remarks", []) if _holds(remark["when"], said)]
    return {"cells": cells, "remark": " ".join(remarks)}


def _one_row(rows: list[dict[str, Any]], rule: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows of a table with each thing once (``one_row_by``): the row of the rule's section stands, and what it does not
    say - the addresses a published port is bound to - is taken from the other rows of the same fields."""
    said: dict[tuple, dict[str, str]] = {}
    keys = []
    for row in rows:
        known = facts(row.get("message"))
        key = tuple(str((row.get(_OWN[field]) if field in _OWN else known.get(field)) or "") for field in rule["fields"])
        keys.append(key if all(key) else None)
        if keys[-1] and _section(row.get("metric_item")) == rule["section"]:
            said.setdefault(key, known)
    kept = []
    for row, key in zip(rows, keys):
        if key not in said:
            kept.append(row)
        elif _section(row.get("metric_item")) == rule["section"]:
            others = [facts(other.get("message")) for other, its in zip(rows, keys)
                      if its == key and _section(other.get("metric_item")) != rule["section"]]
            more = {name: value for known in others for name, value in known.items() if name not in said[key]}
            kept.append({**row, "message": ", ".join([str(row.get("message") or ""), *(f"{n}={v}" for n, v in more.items())])})
    return kept


def _changes(rows: list[dict[str, Any]], table: dict[str, Any]) -> list[dict[str, str]]:
    """The changes of this table's items, newest first. A thing that came or went is told once, by the section the table lists;
    another value is told of any section: which program holds a port is a row of its own beside the port's."""
    sections = set(table.get("sections", []))
    told = []
    for row in rows:
        if str(row.get("metric_unit") or "") != CHANGE_UNIT:
            continue
        _, kind, item = (str(row.get("metric_item") or "").split(":", 2) + ["", ""])[:3]
        if sections and kind != "changed" and _section(item) not in sections:
            continue
        told.append({"at": str(row.get("collected_at") or ""), "kind": kind, "item": item,
                     "said": str(row.get("message") or "").partition(" | between ")[0].partition(": ")[2]})
    return sorted(told, key=lambda one: (one["at"], one["item"]), reverse=True)


def build_tables(rows: list[dict[str, Any]], change_rows: list[dict[str, Any]],
                 tables: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The stated tables that have something to say for one server, each from its metrics' newest collection. A metric this
    server does not have makes no table; one whose collection failed makes one that says so."""
    built = []
    for table in server_tables() if tables is None else tables:
        own = [row for row in rows if row.get("metric_code") in table["metrics"]]
        if not own:
            continue
        if table.get("one_row_by"):
            own = _one_row(own, table["one_row_by"])
        sections, units = set(table.get("sections", [])), set(table.get("units", []))
        if units and not any(str(row.get("metric_unit") or "") in {*units, UNREADABLE_UNIT} for row in own):
            continue
        listed, unread, summary, failed = [], [], [], []
        for row in own:
            unit = str(row.get("metric_unit") or "")
            if unit == SUMMARY_UNIT and row.get("metric_item") == SECTIONS_ITEM:
                continue
            if not str(row.get("metric_item") or "").strip():
                failed.append(str(row.get("message") or "the collection failed and gave no reason"))
            elif unit == UNREADABLE_UNIT:
                unread.append({"section": str(row["metric_item"]), "why": str(row.get("message") or "")})
            elif unit == SUMMARY_UNIT or row["metric_item"] in metric_summary_items().get(row["metric_code"], ()):
                summary.append(str(row.get("message") or ""))
            elif (not sections or _section(row["metric_item"]) in sections) and (not units or unit in units):
                listed.append(_row(row, table))
        # Advice first; within each half by the columns from the left.
        listed.sort(key=lambda one: (not one["remark"], _in_order(one["cells"])))
        used = [column for column in table["columns"] if any(one["cells"][column["field"]] not in ("", None) for one in listed)]
        built.append({
            "key": table["key"], "title": table["title"], "note": table.get("note", ""), "under": table.get("under", ""),
            "columns": [{"field": column["field"], "label": column["label"], "number": bool(column.get("number"))} for column in used],
            "rows": [{"cells": {column["field"]: one["cells"][column["field"]] for column in used}, "remark": one["remark"]} for one in listed],
            "remarked": sum(1 for one in listed if one["remark"]),
            "notRead": unread, "failed": failed, "summary": " · ".join(one for one in summary if one),
            "collectedAt": max((str(row.get("collected_at") or "") for row in own), default=""),
            "changes": _changes([row for row in change_rows if row.get("metric_code") in table.get("changes", [])], table),
        })
    return built
