"""The lists a server's page shows whole: ``reports_config.json`` ``server_tables``.

A metric that lists what exists - the services a host runs, the ports it listens on, who holds an instance's highest
rights - was drawn as a chart an item, the first ``page_rules.charts.max_items`` of them: 24 of the 114 services of one server,
the print spooler among the 90 left out. Such a list is a table, whole, and which metrics have one is said here: a list
more is an entry in this file and no code.

A table is ``{"key", "title", "metrics", "columns", ...}``, in the order the page draws them:

* ``metrics`` - the metric codes whose newest collection it lists. They are drawn here and no more as status chips, and the
  page's line of what it left out does not count them;
* ``columns`` - ``{"field", "label"}`` each: ``item``, ``value``, ``unit``, ``status``, ``message``, or a key of the row's
  message (``key=value``, parted by a comma or ``|``). ``number: true`` sorts it by size. A column no row has is not drawn;
* ``sections`` - the sections (``<section>:<name>``) of the items it lists; none stated, all of them;
* ``units`` - the ``metric_unit`` of the rows it lists, where the metric's rows are of several kinds (``grant`` among the accounts of an
  instance); none stated, all of them. A server that has no such row, and none that was not read, has no such table;
* ``one_row_by`` - ``{"fields": [...], "section"}``: rows that say the same in these fields are one thing told twice. The row of
  ``section`` is kept, and takes from the other what it does not say itself: a port Docker publishes stood once as its
  container's and once as a socket whose program was not read;
* ``changes`` - the metrics that compare two reads of these (``store/inventory_change.py``): each change of the page's span is
  listed under the table, newest first;
* ``remarks`` - ``{"when": {field: [values]}, "text"}``: what is said of a row every ``when`` holds for, by a whole word of
  the field, case aside. Such a row comes first. It is advice, and grades nothing;
* ``under`` - the section of the page it stands under (:data:`SECTIONS`); without it, with the other tables near the page's end;
* ``note`` - what the page says above it; ``why`` - the reason, for whoever edits it.
"""

from __future__ import annotations

from typing import Any

from dbabrain.lib import report_blocks

__all__ = ["SECTIONS", "SERVER_TABLES", "change_codes", "listed_codes", "stated_server_tables", "state_server_tables"]

#: The key of ``reports_config.json`` that holds the tables.
SERVER_TABLES = "server_tables"

#: The sections of the server page a table may stand under, in the page's order.
SECTIONS = report_blocks.codes("server_metrics", without=(*report_blocks.IN_THE_SERVER_PAGE, "tables"))

_TABLE = {"key", "title", "metrics", "columns", "sections", "changes", "remarks", "note", "why", "one_row_by", "under", "units"}
_COLUMN = {"field", "label", "number"}
_REMARK = {"when", "text"}


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _texts(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(_text(one) for one in value)


def _known(record: Any, fields: set[str], needed: tuple[str, ...], where: str) -> None:
    if not isinstance(record, dict):
        raise ValueError(f"{where} is not an object")
    unknown = sorted(set(record) - fields)
    if unknown:
        raise ValueError(f"{where}.{unknown[0]} is not a field of it (known: {', '.join(sorted(fields))})")
    for name in needed:
        if name not in record:
            raise ValueError(f"{where} states no {name}")


def stated_server_tables(document: Any) -> list[dict[str, Any]]:
    """The tables ``reports_config.json`` states, held to their fields. Raises ``ValueError`` naming what is wrong. An empty
    list is a node that wants none."""
    tables = document.get(SERVER_TABLES) if isinstance(document, dict) else None
    if tables is None:
        raise ValueError(f"reports_config.json states no {SERVER_TABLES}: run `dbabrain common upgrade-config` "
                         "(step report-texts), which writes the shipped ones")
    if not isinstance(tables, list):
        raise ValueError(f"reports_config.json {SERVER_TABLES} must be a list")
    seen: set[str] = set()
    for index, table in enumerate(tables):
        where = f"reports_config.json {SERVER_TABLES}[{index}]"
        _known(table, _TABLE, ("key", "title", "metrics", "columns"), where)
        for name in ("key", "title", "note", "why"):
            if name in table and not _text(table[name]):
                raise ValueError(f"{where}.{name} must be a text")
        for name in ("metrics", "sections", "changes", "units"):
            if name in table and not _texts(table[name]):
                raise ValueError(f"{where}.{name} must be a list of texts")
        if "under" in table and table["under"] not in SECTIONS:
            raise ValueError(f"{where}.under must be a section of the server page: {', '.join(SECTIONS)}")
        if table["key"] in seen:
            raise ValueError(f"{where}: the table {table['key']} is stated twice")
        seen.add(table["key"])
        if not isinstance(table["columns"], list) or not table["columns"]:
            raise ValueError(f"{where}.columns must be a list with at least one column")
        for number, column in enumerate(table["columns"]):
            at = f"{where}.columns[{number}]"
            _known(column, _COLUMN, ("field", "label"), at)
            if not _text(column["field"]) or not _text(column["label"]) or not isinstance(column.get("number", False), bool):
                raise ValueError(f"{at}: field and label must be texts, and number true or false")
        if "one_row_by" in table:
            at = f"{where}.one_row_by"
            _known(table["one_row_by"], {"fields", "section"}, ("fields", "section"), at)
            if not _texts(table["one_row_by"]["fields"]) or not _text(table["one_row_by"]["section"]):
                raise ValueError(f"{at}: fields must be a list of texts, and section a text")
        remarks = table.get("remarks", [])
        if not isinstance(remarks, list):
            raise ValueError(f"{where}.remarks must be a list")
        for number, remark in enumerate(remarks):
            at = f"{where}.remarks[{number}]"
            _known(remark, _REMARK, ("when", "text"), at)
            when = remark["when"]
            if not isinstance(when, dict) or not when or not all(_text(field) and _texts(values) for field, values in when.items()):
                raise ValueError(f"{at}.when must name at least one field, each with a list of texts")
            if not _text(remark["text"]):
                raise ValueError(f"{at}.text must be a text")
    return tables


def listed_codes(tables: list[dict[str, Any]]) -> list[str]:
    """The metrics a table lists, each once."""
    return sorted({code for table in tables for code in table["metrics"]})


def change_codes(tables: list[dict[str, Any]]) -> list[str]:
    """The metrics whose changes stand under a table, each once."""
    return sorted({code for table in tables for code in table.get("changes", [])})


def state_server_tables(document: dict[str, Any], shipped: dict[str, Any]) -> list[dict[str, str]]:
    """Write the shipped tables into a ``reports_config.json`` that states none; those it states are the node's, whole.
    What ``upgrade-config`` (``report-texts``) runs. Returns the change made, as the step reports it."""
    if not isinstance(document, dict) or SERVER_TABLES in document or not (shipped or {}).get(SERVER_TABLES):
        return []
    document[SERVER_TABLES] = shipped[SERVER_TABLES]
    return [{"where": SERVER_TABLES, "field": "(the tables)",
             "value": f"the shipped tables: {len(shipped[SERVER_TABLES])}"}]
