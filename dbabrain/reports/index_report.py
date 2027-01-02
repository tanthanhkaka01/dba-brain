"""A report of its own for index health, one per server_id.

Index data does not fit anywhere else. ``MAINTENANCE_INDEX_USAGE`` emits one row per index —
around 29,000 for a single large database — so it cannot go in the hourly alert report (it would
bury every real alert), and it cannot go in the per-server chart series (nothing there is a time
series). The inventory page carries the counts, which answer *how much* dead weight exists but not
*which* indexes.

So this is the third thing: one report per server, listing the indexes an operator would actually
act on, with the counts as context.

Two rules shape what is listed:

* **Never suggest dropping something that enforces a rule.** A primary key, a unique constraint and
  the clustered index can show zero seeks for years and still be doing their job. They are counted
  and, when disabled, alerted on — never listed as drop candidates.
* **A disabled clustered index is an incident, not maintenance.** The whole table is inaccessible
  until it is rebuilt, so it is reported first and separately from everything else.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dbabrain.lib import engine_sections, page_banner, page_kit, page_style, report_archive, report_blocks
from dbabrain.lib import sealed_tree as _sealed
from dbabrain.lib.json_io import atomic_write_text
from dbabrain.db import report_declaration, report_head
from dbabrain.db.metric_store import MetricStore
from dbabrain.lib.store_reads import UNREADABLE_UNIT
from dbabrain.lib.timezone import display_now, format_display, format_display_text, format_offset, offset_minutes
from dbabrain.db import DbaBrainStore
from dbabrain.reports import long_table
from dbabrain.reports.server_report import page_href

INDEX_REPORT_CODE = "rp_index_usage_by_server"
INDEX_REPORT_TYPE = "index_usage"
INDEX_METRIC_CODE = "MAINTENANCE_INDEX_USAGE"
FRAGMENTATION_METRIC_CODE = "MAINTENANCE_INDEX_FRAGMENTATION"
#: The tables without a clustered index. Each of the other two leaves them out by what it asks (``index_id > 0``), so who planned
#: the rebuilds of a night from this page did not know of them (2.11).
HEAP_METRIC_CODE = "MAINTENANCE_HEAP_FRAGMENTATION"

#: What each of the metrics reads, as the page names it beside a database it could not read.
_READS = {INDEX_METRIC_CODE: "index usage", FRAGMENTATION_METRIC_CODE: "fragmentation", HEAP_METRIC_CODE: "heaps"}

#: Oracle's index rows. A separate code, not an Oracle variant of the usage metric, because Oracle
#: records no per-index usage unless each index is put into ``ALTER INDEX ... MONITORING USAGE`` —
#: a change to the database, not to the monitor. Rows filed under the usage code would render as
#: several hundred zero-seek indexes that look unused and are not, which is the reading that gets
#: an index dropped and a report query broken. The page they produce says inventory, not usage.
ORACLE_INDEX_METRIC_CODE = "INDEX_INVENTORY"

#: How many detail rows of each kind a single server's report lists. The counts stay exact; only
#: the listing is bounded, because a report nobody can scroll through is a report nobody reads.
DEFAULT_DETAIL_LIMIT = 25

#: Where the webhost publishes reports. The host serves ``<runtime>/reports`` under ``/report_dba/``
#: (see dbabrain.webhost.cli), so anything written there is reachable at this prefix. Config rather
#: than a literal: the port, mount and host are all deployment facts, not code facts.
# Resolution lives in dbabrain.lib.report_archive: the SLA app links to its published page too,
# and two copies of "where are the reports" is how a link starts 404ing.
from dbabrain.lib.data_sources import report_base_url  # noqa: E402,F401


#: What the page is made of.
_PAGE_CODES = [INDEX_METRIC_CODE, ORACLE_INDEX_METRIC_CODE, FRAGMENTATION_METRIC_CODE, HEAP_METRIC_CODE]


def server_dashboard_url(server_id: str) -> str:
    """Link to this server's metrics page, built with the same helper the page itself uses.

    Reusing ``page_href`` rather than formatting the query string here means the slug can never
    drift from the one the page was published under - a link that 404s is worse than no link.
    """
    return report_base_url() + page_href(server_id)


#: The fleet inventory page, under the stable name the web host serves (``--latest`` in
#: dbabrain.webhost.cli), not this run's stamped file. Same href the server metrics page links
#: back to, so the three reports agree on where "the fleet" is.
INVENTORY_PAGE = "database-inventory.html"


#: The list of these reports, which every page's menu opens (:func:`write_index_list`).
INDEX_PAGE = "index-usage.html"


def inventory_url() -> str:
    """Link up to the fleet inventory report."""
    return report_base_url() + INVENTORY_PAGE


def _kv(message: str) -> dict[str, str]:
    """Parse the ``k=v`` message body a metric writes, whichever separator it used.

    **Two collectors feed this page and they do not agree on the separator.**
    ``MAINTENANCE_INDEX_USAGE`` writes ``USED: db=APP, schema=dbo, ...`` and
    ``MAINTENANCE_INDEX_FRAGMENTATION`` writes ``db=APP | schema=dbo | ...`` — pipes, because a
    fragmentation row carries an index type (``NONCLUSTERED INDEX``) and a size, and the author
    wanted a separator no value could contain.

    Splitting only on "," therefore returned **one** field for every fragmentation row: the key
    ``db``, holding the entire rest of the message as its value. The collector had written

        db=APPDB_Prod | schema=sales | table=OrderLineDay | index=IX_... |
        index_type=NONCLUSTERED INDEX | partition=9/21 | page_count=3781 | size_mb=29.5 |
        stats_updated=2026-09-11T00:46:42 | action=REBUILD

    and the page rendered Part, Type, Pages, Size MB and Stats updated as ``-`` on all 162 rows,
    while Action showed the renderer's *recomputed* verdict rather than the collector's. That is
    the exact defect ``_fragmented_section`` was written to fix: the columns were added, the
    collector was taught to measure them, and the parser between them was never told.

    **The separator is decided by counting, not by looking for a pipe.** A usage message contains
    one as well — it ends ``... is_unique_constraint=0 | primary key: enforces uniqueness ...`` —
    so "has a pipe" is true of both formats and picking on it turns a 19-field usage row into two.
    Parsing with each and keeping the richer result reads the message the way it was written,
    whichever collector wrote it, and a new field in either format needs nothing here.

    The message may open with a kind prefix — ``COLD: db=APP, ...`` — and a naive split glues it
    onto the first key (``COLD: db`` instead of ``db``). That was harmless only because the first
    field is ``db``, which this page never reads; reordering the fields would have made it a
    silent miss. Strip it instead — and only when the text before the colon holds no ``=``, so a
    timestamp inside a value (``stats_updated=2026-09-11T00:46:42``) is never mistaken for one.
    """
    text = str(message or "")
    head, sep, rest = text.partition(":")
    if sep and "=" not in head:
        text = rest

    def _split(separator: str) -> dict[str, str]:
        fields: dict[str, str] = {}
        for part in text.split(separator):
            key, found, value = part.partition("=")
            if found:
                fields[key.strip()] = value.strip()
        return fields

    by_comma = _split(",")
    by_pipe = _split("|")
    return by_pipe if len(by_pipe) > len(by_comma) else by_comma


#: What the collector says of counters that do not reach back far enough for *unused*, *cold* and *droppable* to mean
#: anything (``068_sqlserver_index_usage.sql``). How far is its own setting, ``sql_settings`` ``trusted_min_hours``: a week
#: as shipped, and an ERP with a month-end close states more. This report held a second one, seven days, of its own.
_SHORT_SAMPLE = re.compile(r"SHORT SAMPLE.*?until (\d+) days of uptime|(sample too short)", re.S)
#: The counts that are of the sample, not of the indexes.
_OF_THE_SAMPLE = ("unused", "cold", "droppable")


def _int(value: Any) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return 0


def _short_sample(message: str) -> dict[str, str]:
    """``{"needs": "7"}`` where the collector says its counters are provisional, ``""`` where it withheld the detail; ``{}``
    for a sample to act on. Read, never judged again here: the row knows the uptime and the limit it was held to."""
    found = _SHORT_SAMPLE.search(str(message or ""))
    return {"needs": found.group(1) or ""} if found else {}


def collect_index_rows(store_source, *, days: int = 3,
                       as_of: str | None = None) -> dict[str, dict[str, Any]]:
    """Latest index rows per server, split into the groups the report renders.

    Only the newest collection per server is used. The metric runs on a long interval and each run
    replaces the previous picture wholly, so mixing two runs would double-count every index.
    """
    rows = MetricStore(store_source).fetch_newest_collections(
        codes=_PAGE_CODES, days=int(days), as_of=as_of)

    newest: dict[str, str] = {}
    # Fragmentation keeps its own clock, and so do the heaps. Each is a separate metric on a separate
    # schedule, so its newest run almost never carries the same timestamp as the index inventory's — dating
    # it from `newest` would filter every row of it away instead of de-duplicating them.
    newest_of: dict[tuple[str, str], str] = {}
    for row in rows:
        server = str(row["server_id"] or "")
        stamp = str(row["collected_at"] or "")
        if not server:
            continue
        code = str(row["metric_code"])
        if code in (FRAGMENTATION_METRIC_CODE, HEAP_METRIC_CODE):
            newest_of[code, server] = max(stamp, newest_of.get((code, server), ""))
            continue
        # Both index codes date a server's run: an Oracle server has no usage rows at all, and
        # taking the newest stamp only from those would leave its own rows filtered out by the
        # "newest run" test below — the page would be created and then be empty.
        if code not in (INDEX_METRIC_CODE, ORACLE_INDEX_METRIC_CODE):
            continue
        if stamp > newest.get(server, ""):
            newest[server] = stamp

    servers: dict[str, dict[str, Any]] = {}
    for row in rows:
        server = str(row["server_id"] or "")
        if not server:
            continue
        entry = servers.setdefault(server, {
            "server_id": server, "ip": str(row["ip"] or ""), "collected_at": newest.get(server, ""),
            "totals": {}, "databases": [], "disabled": [], "droppable": [], "fragmented": [],
            # The fragmentation run's own time: it runs on its own schedule, and its list sat under
            # the usage run's stamp as if read with it.
            "fragmentation_as_of": newest_of.get((FRAGMENTATION_METRIC_CODE, server), ""),
            "heaps": [], "heaps_as_of": newest_of.get((HEAP_METRIC_CODE, server), ""), "not_read": [],
            "indexes": [],
        })
        code = str(row["metric_code"])

        if str(row["metric_unit"] or "") == UNREADABLE_UNIT:
            # A database (or one heap) the collector could not read: said on the page, or its absence reads as nothing found.
            if str(row["collected_at"] or "") == newest_of.get((code, server), newest.get(server, "")):
                fields = _kv(row["message"] or "")
                table = ".".join(part for part in (fields.get("schema"), fields.get("table")) if part)
                entry["not_read"].append({"what": _READS.get(code, code), "database": fields.get("db", ""), "table": table,
                                          "why": fields.get("why", "") or str(row["message"] or "")})
            continue

        if code == HEAP_METRIC_CODE:
            fields = _kv(row["message"] or "")
            if str(row["collected_at"] or "") == entry["heaps_as_of"] and fields.get("table"):
                entry["heaps"].append({"item": str(row["metric_item"] or ""), "forwarded_pct": str(row["metric_value"] or ""),
                                       **{key: fields.get(key, "") for key in ("rows", "size_mb", "page_fullness_pct")}})
            continue

        if code == ORACLE_INDEX_METRIC_CODE:
            if str(row["collected_at"] or "") != newest.get(server, ""):
                continue
            entry["engine"] = "oracle"
            fields = _kv(row["message"] or "")
            if str(row["metric_unit"] or "").lower() == "summary":
                entry["totals"] = {key: _int(value) for key, value in fields.items()}
                continue
            item = str(row["metric_item"] or "")
            unusable = _int(fields.get("is_disabled"))
            entry.setdefault("indexes", []).append({
                "item": item,
                # No usage state exists on this engine, and inventing one ("COLD") would be the
                # whole reason this code is separate from the usage metric.
                "kind": "UNUSABLE" if unusable else "",
                "type": fields.get("type_desc", "?"),
                "index_id": "",
                "is_unique": _int(fields.get("is_unique")),
                "is_primary": _int(fields.get("is_primary_key")),
                "is_uq_constr": _int(fields.get("is_unique_constraint")),
                "is_disabled": unusable,
                "has_filter": 0,
                "table": fields.get("table", ""),
                "size_mb": fields.get("size_mb", ""),
                "extents": _int(fields.get("extents")),
                "last_stats": fields.get("last_stats_update", "never"),
            })
            if unusable:
                entry["disabled"].append({"item": item, "type": fields.get("type_desc", "?"),
                                          # Oracle has no clustered index; an IOT is the nearest
                                          # thing and it cannot be UNUSABLE without the table
                                          # being gone, so nothing here is ever the "incident"
                                          # kind the SQL Server section reports first.
                                          "clustered": False})
            continue

        if code == FRAGMENTATION_METRIC_CODE:
            # Same rule as the inventory rows above, and for the same reason: this is a snapshot,
            # not a series. Without it every daily sample in the window stacks up, so one index
            # sitting at 96% for three days reads as three separate fragmented indexes — which is
            # how APPDB_Prod reported "Fragmented (26)" on a day it had 4.
            if str(row["collected_at"] or "") != entry["fragmentation_as_of"]:
                continue
            message = str(row["message"] or "")
            if "action=REBUILD" in message or "action=REORGANIZE" in message:
                # Every field the collector measured, not just the two the table used to show.
                # A row saying "99.9%" and nothing else cannot be acted on: the cost of the fix is
                # the size, and on a partitioned index the identity is the partition.
                fields = _kv(message)
                entry["fragmented"].append({
                    "item": str(row["metric_item"] or ""),
                    "pct": str(row["metric_value"] or ""),
                    "message": message,
                    "index_type": fields.get("index_type", ""),
                    "partition": fields.get("partition", ""),
                    "page_count": fields.get("page_count", ""),
                    "size_mb": fields.get("size_mb", ""),
                    "stats_updated": fields.get("stats_updated", ""),
                    # The collector already decided this, from its own >=60 threshold. Reading it
                    # back beats recomputing: the page used to call everything >=30% a REBUILD and
                    # so disagreed with the tool that measured it on every row between 30 and 59.
                    "action": fields.get("action", ""),
                })
            continue

        # Index-usage rows: only from that server's newest run.
        if str(row["collected_at"] or "") != newest.get(server, ""):
            continue
        fields = _kv(row["message"] or "")
        unit = str(row["metric_unit"] or "").lower()
        if unit == "summary":
            if fields.get("db"):
                entry["databases"].append({k: _int(v) for k, v in fields.items() if k != "db"}
                                          | {"database": fields["db"]})
            else:
                entry["totals"] = {k: _int(v) for k, v in fields.items()}
                # A timestamp, not a count - keep the text rather than _int()'ing it to 0.
                # The collector's sentence about the sample follows it, after a pipe: it is not part of the moment.
                since = fields.get("counters_since", "").partition("|")[0].strip()
                entry["totals"]["counters_since"] = entry["counters_since"] = since
                # Fractional days matter here: the metric reports detail from 12 hours of uptime,
                # and _int() would render 0.5 as "0 day(s)" - which reads as no sample at all.
                entry["totals"]["uptime_days"] = fields.get("uptime_days", "")
                entry["uptime_days"] = fields.get("uptime_days", "")
                entry["short_sample"] = _short_sample(row["message"])
            continue

        item = str(row["metric_item"] or "")
        kind = str(row["message"] or "").split(":", 1)[0].strip()
        # MISSING rows are what the optimizer WISHED existed - they are not indexes on this
        # instance. Counting them here inflated "All indexes" to 1053 against a true total of
        # 949, which is exactly the 104 missing-index suggestions.
        if kind == "MISSING":
            continue
        # Every index is kept, not only the actionable ones: the report is an inventory, and a
        # reader asking "is THIS index used?" needs the ones with nothing wrong with them too.
        entry.setdefault("indexes", []).append({
            "item": item,
            "kind": kind if kind in ("USED", "UNUSED", "COLD") else "",
            "type": fields.get("type_desc", "?"),
            # Carried per row so :func:`_recommend` can word the action for the engine that
            # produced it: PostgreSQL has no REBUILD, and its constraint-backed indexes refuse
            # DROP INDEX outright.
            "engine": "postgresql" if unit == "idx_scan" else "",
            "index_id": fields.get("index_id", ""),
            "is_unique": _int(fields.get("is_unique")),
            "is_primary": _int(fields.get("is_primary_key")),
            "is_uq_constr": _int(fields.get("is_unique_constraint")),
            "is_disabled": _int(fields.get("is_disabled")),
            "has_filter": _int(fields.get("has_filter")),
            "seeks": _int(fields.get("user_seeks")),
            "scans": _int(fields.get("user_scans")),
            "lookups": _int(fields.get("user_lookups")),
            "writes": _int(fields.get("user_updates")),
            "last_read": fields.get("last_read", "never"),
            "last_stats": fields.get("last_stats_update", "never"),
        })
        # PostgreSQL writes the same metric code with the same field names, so everything above
        # is shared. What differs is the two engine-specific words below: it has no clustered
        # index (so nothing has to be excluded for *being* the table), and its `type_desc` is the
        # access method — `btree`, `gin`, `brin`. Keying the drop rule on the literal
        # "NONCLUSTERED" would have left every PostgreSQL page reporting "droppable: 22" in its
        # totals and listing none of them.
        postgres = unit == "idx_scan"
        if postgres:
            entry["engine"] = "postgresql"
        if _int(fields.get("is_disabled")):
            entry["disabled"].append({"item": item, "type": fields.get("type_desc", "?"),
                                      # On PostgreSQL this flag carries an INVALID index, which is
                                      # never the "table is inaccessible" incident a disabled
                                      # clustered index is — it is one index the planner ignores.
                                      "clustered": (not postgres
                                                    and fields.get("type_desc") == "CLUSTERED")})
        elif ((postgres or fields.get("type_desc") == "NONCLUSTERED")
                and not _int(fields.get("is_unique"))
                and not _int(fields.get("is_primary_key"))
                and not _int(fields.get("is_unique_constraint"))
                and _int(fields.get("user_seeks")) + _int(fields.get("user_scans"))
                + _int(fields.get("user_lookups")) == 0):
            entry["droppable"].append({
                "item": item,
                "writes": _int(fields.get("user_updates")),
                "last_read": fields.get("last_read", "never"),
                "kind": "COLD" if str(row["message"] or "").startswith("COLD") else "UNUSED",
            })
    for entry in servers.values():
        _fill_totals_from_databases(entry)
    return servers


#: Summary fields that are counts, and so can be added across databases. `counters_since` is a
#: timestamp and `database` a name; neither survives a sum, and both are handled separately.
_SUMMABLE_TOTALS = ("indexes_total", "used", "unused", "cold", "disabled", "disabled_clustered",
                    "droppable", "tables")


def _fill_totals_from_databases(entry: dict[str, Any]) -> None:
    """Build a server's totals by adding up its per-database summaries, where it has none of its own.

    SQL Server emits a cluster-wide summary because one connection reaches every database. The
    PostgreSQL variant deliberately does not: it is declared ``per_database``, so the collector
    runs it once per database, and a row calling itself the total would be written once per
    database under the same ``metric_item`` — on the PGLAB cluster, three rows each claiming to be
    the server total, of which this parser would keep whichever arrived last. That is how a server
    with 66 indexes came to report 1.
    """
    if entry.get("totals") or not entry.get("databases"):
        return
    totals = {key: sum(_int(db.get(key)) for db in entry["databases"]) for key in _SUMMABLE_TOTALS}
    totals["missing_suggestions"] = 0
    totals["databases_covered"] = len(entry["databases"])
    entry["totals"] = totals


def html_file_name(server_id: str) -> str:
    """Published file name for one server's index report."""
    from dbabrain.reports.server_report import _slug  # noqa: PLC0415 - same package, avoids a cycle

    return f"index-usage_{_slug(server_id)}.html"


#: The words each block's heading in the report's text holds; what stands above the first heading is the summary.
_HEADINGS = {"clustered_disabled": "disabled CLUSTERED index(es)", "unusable": "UNUSABLE index(es)", "disabled": "Disabled indexes",
             "never_analyzed": "Never analyzed", "by_database": "By database", "drop_candidates": "rop candidates",
             "not_read": "Not read", "fragmented": "Fragmented", "heaps": "Heaps to rebuild", "all_indexes": "All indexes"}


def _parts(text: str) -> dict[str, str]:
    """The report's text by the page's declared blocks (``lib.report_blocks``), ``""`` for one this server has none of. A
    heading no block is declared for is said by its words: the page is not built with a part nobody knows."""
    parts = {"summary": [], **{code: [] for code in _HEADINGS}}
    code = "summary"
    for line in text.splitlines():
        if line.startswith("### "):
            code = next((name for name, words in _HEADINGS.items() if words in line), "")
            if not code:
                raise report_blocks.BlockError(f"the index report has a part no block is declared for: {line[4:]}")
        parts[code].append(line)
    return {name: "\n".join(lines) for name, lines in parts.items()}


def _markdown_tables_to_html(text: str) -> str:
    """Turn the report's pipe tables into real HTML tables, leave everything else as text.

    Deliberately tiny and local rather than a markdown dependency: the only markdown this report
    emits is pipe tables and `###` headings, and a full parser would be a new dependency for two
    constructs.
    """
    html: list[str] = []
    head: list[str] = []
    rows: list[list[str]] = []
    for line in [*text.splitlines(), ""]:
        stripped = line.strip()
        is_row = stripped.startswith("|") and stripped.endswith("|")
        # The |---|---| separator carries alignment, not data.
        is_rule = is_row and set(stripped.replace("|", "").replace(" ", "")) <= {"-", ":"}
        if is_row and not is_rule:
            cells = [_inline(c.strip()) for c in stripped.strip("|").split("|")]
            if head:
                rows.append(cells)
            else:
                head = cells
            continue
        if is_rule:
            continue
        if head:
            html.append(long_table.render(head, rows))
            head, rows = [], []
        if stripped.startswith("## ") and not stripped.startswith("### "):
            # The one line that qualifies every number on the page, so it is rendered as a banner
            # rather than a paragraph. Buried under the tables, it was read past.
            html.append(f'<div class="banner">{_escape(stripped[3:])}</div>')
        elif stripped.startswith("### "):
            html.append(f'<h3 class="part">{_escape(stripped[4:])}</h3>')
        elif stripped.startswith("http://") or stripped.startswith("https://"):
            html.append(f'<p><a href="{_escape(_page_href(stripped))}">{_escape(stripped)}</a></p>')
        elif stripped:
            html.append(f"<p>{_link_urls(_inline(stripped.removeprefix('> ')))}</p>")
    return chr(10).join(html)


def _inline(text: str) -> str:
    """:func:`_escape`, with ``**bold**`` drawn: the page printed the asterisks around the two sentences that matter most."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", _escape(text))


def _escape(text: str) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("`", ""))


def _page_href(url: str) -> str:
    """The href for a URL in the report text: relative when it is one of our own pages.

    The text keeps the absolute URL because the same text is sent to Telegram, where a relative
    link means nothing. In the page it becomes relative, so it resolves against whatever host
    served the page rather than the one that rendered it. Before this, a published page outlived
    the node that made it and kept linking at the retired host - measured.
    """
    from dbabrain.lib.report_links import href_for_page

    return href_for_page(url, report_base_url())


def _link_urls(text: str) -> str:
    """Make bare URLs clickable.

    A lambda rather than a backreference template: the replacement kept losing its escape on
    the way into this file and produced an empty href - a link to nowhere, which is worse than
    plain text because it looks like it works.
    """
    import re as _re

    from dbabrain.lib.report_links import linkify_bare_pages

    linked = _re.sub(r"(https?://\S+)",
                     lambda m: '<a href="' + _page_href(m.group(1)) + '">' + m.group(1) + '</a>',
                     text)
    if "<a href=" in linked:
        return linked
    # No absolute URL on this line. With `report_base_url` unset - which is now the default,
    # because it is derived rather than typed - the text already says `database-inventory.html`,
    # relative and correct, and only the anchor was missing. Measured: a page built on a fresh
    # node had no anchors at all while the docs claimed it fell back to relative hrefs.
    return linkify_bare_pages(linked, lambda page: f'<a href="{page}">{page}</a>')

def peer_status(entry: dict[str, Any]) -> str:
    """The worst thing found on one server, as the picker colours it.

    Deliberately the same rule ``create_index_reports`` uses for the stored report level: a dot
    that disagrees with the report it links to is worse than no dot.
    """
    if any(d.get("clustered") for d in entry.get("disabled", [])):
        return "crit"
    if entry.get("disabled") or entry.get("fragmented") or entry.get("heaps") or (entry.get("droppable") and not entry.get("short_sample")):
        return "warn"
    return "ok"


def build_peer_links(servers: dict[str, dict[str, Any]],
                     order: list[str] | None = None) -> list[dict[str, str]]:
    """The picker entries for every server that gets a report in this run.

    Built from the same dict the reports are rendered from, so the picker can only ever offer
    pages that are being written beside it — the rule the server metrics page follows too, for
    the same reason: a link to a 404 looks like it should work.

    ``order`` is the inventory's display order (``inventory_report.build_models``: ``server_order``, then
    server_id), the order the server metrics page's picker and the fleet page show: this picker sorted by
    name, so one estate listed its servers two ways on two pages. A server the order does not name comes
    after, by name; with none, by name as before.
    """
    rank = {str(name).lower(): position for position, name in enumerate(order or [])}
    # The usage metric only marks the PostgreSQL rows and the inventory metric the Oracle ones, so
    # an entry with neither is SQL Server. Grouped by the rule every page shares (lib.engine_sections).
    return [
        {"server_id": name,
         "file": html_file_name(name),
         "status": peer_status(servers[name]),
         "engine": engine_sections.section_of(servers[name].get("engine") or "sqlserver")}
        for name in sorted(servers, key=lambda name: (rank.get(name.lower(), len(rank)), name))
    ]


#: Picker colours, matching server-metrics.html so one estate does not get two colour languages.
_PEER_COLORS = {"crit": "#dc2626", "warn": "#c2700a", "ok": "#15803d"}


def _peer_nav_html(peers: list[dict[str, str]], current: str) -> str:
    """A row of links to every other server's index report — the picker, in static HTML.

    This page is one file per server, so it has no JavaScript to switch servers with. What it can
    do is carry the same list of links on every page, which is what makes the set navigable at all
    instead of reachable only from whoever remembers the file naming rule.
    """
    if len(peers) < 2:
        return ""
    # One row per engine, the same sections the server-metrics picker shows: a flat row of
    # every server mixed SQL Server, Oracle and PostgreSQL pages.
    rows: list[str] = []
    for key, label in engine_sections.present_sections(
            str(peer.get("engine") or "sqlserver") for peer in peers):
        chips: list[str] = []
        members = [peer for peer in peers
                   if engine_sections.section_of(peer.get("engine") or "sqlserver") == key]
        for peer in members:
            dot = (f'<span class="dot" style="background:'
                   f'{_PEER_COLORS.get(peer["status"], _PEER_COLORS["ok"])}"></span>')
            name = dot + _escape(peer["server_id"])
            chips.append(f'<span class="chip on">{name}</span>' if peer["server_id"] == current
                         else f'<a class="chip" href="{_escape(peer["file"])}">{name}</a>')
        rows.append(f'<span class="picker-label">{_escape(label)} <b>{len(members)}</b></span>'
                    f'<span class="picker-row">{"".join(chips)}</span>')
    # These pages are archived once a day and served back by `?date=`, so a reader who arrived at
    # a dated snapshot has to stay in it when they click to another server — otherwise the picker
    # silently drops them back into today, on a page that still looks like the one they chose.
    # Static HTML, so the rewrite happens in the browser from this page's own query string.
    keep_date = (
        "<script>(function(){var d=new URLSearchParams(location.search).get('date');"
        "if(!d)return;document.querySelectorAll('.picker a.chip,a[data-keep-date]')"
        ".forEach(function(a){var h=a.getAttribute('href');"
        "a.setAttribute('href',h+(h.indexOf('?')<0?'?':'&')+'date='+encodeURIComponent(d));});"
        "})();</script>")
    return ('<div class="picker"><span class="picker-title">Index reports</span>'
            + "".join(rows) + "</div>" + keep_date)


def write_index_report_html(entry: dict[str, Any], text: str, out_dir: Path,
                            peers: list[dict[str, str]] | None = None,
                            *, stamp: str | None = None,
                            archive_only: bool = False) -> Path:
    """Publish one server's report where the webhost already serves files.

    ``stamp`` also writes that day's dated copy, which is what ``?date=`` serves. ``archive_only``
    writes *only* the dated copy — a backfill rebuilding a past day must not publish it as the
    live report.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / html_file_name(entry["server_id"])
    server_id = str(entry.get("server_id") or "")
    engine = engine_sections.section_label(engine_sections.section_of(entry.get("engine") or "sqlserver"))
    # The report text is shared with Telegram and opens with its own title line; on the page the
    # masthead says it, so the line is not repeated under it. Nor are its two links to other reports: a chat has no menu,
    # and a page has.
    body = "\n".join(line for line in text.splitlines()
                      if not line.startswith(("Index Usage Report", "Index Inventory Report", "Server dashboard: ",
                                              "Fleet inventory: ")))
    page = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>Index Usage — {_escape(server_id)}</title>"
        "<style>" + page_style.CSS + _INDEX_PAGE_CSS + long_table.CSS + page_banner.CSS + "</style></head><body>"
        '<header class="masthead"><div class="wrap">'
        + report_head.head(INDEX_PAGE, scope=server_id,
            # The moment the numbers were measured, not the moment the file was written. A page
            # rebuilt for a past day by the backfill must say that day, or the stamp is a lie that
            # looks like a fact.
            snapshot_at=format_display_text(entry.get("collected_at")),
            # Only the pages this report root actually holds. A root whose SLA app has never run
            # has no sla.html, and offering it produces the one thing every page rule here
            # forbids: a link that 404s. The menu's entry is the list of these pages, which a whole pass
            # writes before them; every index page carries a picker over the others too.
            held=lambda name: (out_dir / name).exists())
        + f'<!--dbo:block:title--><h1 class="title">{_escape(server_id)}</h1>'
        + f'<p class="subtitle">{_escape(engine)} · index '
        + ("inventory" if engine == "Oracle" else "usage") + _age_html(entry.get("collected_at")) + "</p>"
        + _kpi_strip(entry)
        + "<!--/dbo:block:title--></div></header><div class=\"wrap content\"><!--dbo:blocks-->"
        + report_blocks.mark("picker", _peer_nav_html(peers or [], server_id))
        + "".join(report_blocks.mark(code, _markdown_tables_to_html(part)) for code, part in _parts(body).items())
        + "<!--/dbo:blocks--></div>" + _AGE_JS + "</body></html>"
    )
    page = page_kit.inline(report_head.body("index_usage", page))
    if stamp:
        atomic_write_text(out_dir / report_archive.archive_name(stamp, html_file_name(entry["server_id"])), page, made_again=True)
    if archive_only:
        return path
    atomic_write_text(path, page, made_again=True)
    return path


#: What only the index page needs beyond lib.page_style: the restart caveat as a banner, and tables
#: that fit their window.
#:
#: The first column of every table here is a name, and an index's is one unbroken token -
#: ``database.schema.table.index``, 125 characters on the estate's largest server - beside fifteen
#: more columns. Nothing in it can wrap, so the table was half again as wide as any screen and was
#: read by dragging it sideways. The name may now break anywhere - what Bootstrap and Tabler call
#: ``text-break`` - in the face and size of every other cell; the other cells stay whole, and all
#: are a little tighter.
#:
#: **The name column takes the same share of every table.** A table spreads its spare width over
#: its columns by what each holds, so *Fragmented* (eight columns) gave its names 780px and *All
#: indexes* (sixteen) 640px on the same screen: one page, two tables, and the columns after the
#: name began in two different places. Stated as a share it is the same in each wherever there is
#: room; on a narrow window the sixteen-column table takes what it needs and the name gives way,
#: as before.
_INDEX_PAGE_CSS = (
    # The restart caveat is Tabler's warning alert (lib.page_kit.ALIASES); only its size is the page's.
    ".banner{font-size:17px;font-weight:700;line-height:1.35;margin:18px 0 6px}"
    ".content [data-block] > p{margin:6px 0}"
    ".content thead th:first-child,.content tbody td:first-child{width:34%}"
    ".content tbody td:first-child{overflow-wrap:anywhere;min-width:200px}"
)

#: The counters the strip shows, in reading order, and when each is a warning or an alarm.
_KPI_ORDER = ("indexes_total", "used", "unused", "cold", "disabled", "unusable", "droppable",
              "fragmented", "stale_statistics", "databases")
_KPI_LEVEL = {"disabled": "alert", "unusable": "alert", "droppable": "warnum", "fragmented": "warnum",
              "stale_statistics": "warnum", "stale_stats_30d": "warnum", "never_analyzed": "warnum"}


def _kpi_strip(entry: dict[str, Any]) -> str:
    """The page's totals as stat cards - the shape every report page opens with."""
    totals = entry.get("totals") or {}
    keys = [key for key in _KPI_ORDER if key in totals]
    keys += [key for key in totals if key not in keys and isinstance(totals.get(key), int)][:4]
    cards = []
    short = entry.get("short_sample")
    for key in keys[:10]:
        if short and key in _OF_THE_SAMPLE:
            # 7,159 droppable from a day and a half of counters led the page, over a line that said to drop nothing.
            cards.append(f'<div class="kpi"><div class="num">-</div><div class="lbl">{_escape(key)} - {_escape(_covers(entry))}'
                         "</div></div>")
            continue
        value = _int(totals.get(key))
        level = page_style.kpi_class(value, _KPI_LEVEL.get(key, ""))
        cards.append(f'<div class="kpi {level}"><div class="num">{value:,}</div>'
                     f'<div class="lbl">{_escape(key.replace("_", " "))}</div></div>')
    return f'<div class="kpi-strip">{"".join(cards)}</div>' if cards else ""


def _covers(entry: dict[str, Any]) -> str:
    """``short sample: 1.5 of 7 days`` - how far the counters reach, and how far the collector needs them to."""
    needs = (entry.get("short_sample") or {}).get("needs")
    days = entry.get("uptime_days") or "?"
    return f"short sample: {days} of {needs} days" if needs else f"sample too short: {days} day(s)"


def _recommend(row: dict[str, Any], *, short: bool = False) -> str:
    """The action for one index, by the same rules the summary tables use. ``short``: its counters do not reach back far
    enough to say that nobody reads it.

    PostgreSQL differs on the two lines that name a command. It has no REBUILD — an invalid index
    is dropped and re-created — and an index a constraint owns refuses ``DROP INDEX`` outright, so
    telling somebody to drop it is an instruction that fails when they run it.
    """
    postgres = str(row.get("engine") or "") == "postgresql"
    if row["is_disabled"] and postgres:
        # `is_disabled` carries INVALID here: the planner ignores it while every write still
        # maintains it. Never the table-inaccessible incident a disabled clustered index is.
        return "**DROP and re-create — INVALID**"
    if row["is_disabled"] and row["type"] == "CLUSTERED":
        return "**REBUILD now — table inaccessible**"
    if row["is_disabled"]:
        return "REBUILD or DROP"
    if row["is_primary"]:
        return "KEEP — primary key"
    if row["is_uq_constr"]:
        return "KEEP — constraint owns it" if postgres else "KEEP — unique constraint"
    if row["type"] == "CLUSTERED":
        return "KEEP — table storage"
    if row["seeks"] + row["scans"] + row["lookups"] > 0:
        return "keep — in use"
    if row["is_unique"]:
        return "review carefully — unique"
    return "wait — short sample" if short else "review, then DROP"


def _cap(rows: list, limit: int | None) -> tuple[list, int]:
    """Apply a cap, reporting how many were left out. ``limit=None`` means show everything."""
    if limit is None or len(rows) <= limit:
        return rows, 0
    return rows[:limit], len(rows) - limit


def _float(value: Any) -> float:
    """A percentage or a size as a number, so a table can be sorted by it.

    The fragmented list used to be sorted on the **string**, which put `100.0` below `99.9`
    because `'1' < '9'` — the single worst index on the instance landed at the bottom of a capped
    table and was the first row dropped.
    """
    try:
        return float(str(value).strip().rstrip("%"))
    except (TypeError, ValueError):
        return -1.0


def _action_of(row: dict[str, Any]) -> str:
    """The collector's own verdict on a fragmented index; only a row stored before the collector carried one is judged here, and then
    with the collector's threshold, not a different one."""
    return str(row.get("action") or ("REBUILD" if _float(row.get("pct")) >= 60 else "REORGANIZE"))


def _fragmented_section(fragmented: list[dict[str, Any]], limit: int | None, *, as_of: str = "") -> list[str]:
    """The fragmented table, with enough on each row to decide what to do about it.

    It used to be three columns — index, percentage, and an action the page recomputed with the
    wrong threshold. Three problems, all measured against a real instance:

    * **The count was of partitions and read as indexes.** 157 rows were 22 indexes; a
      date-partitioned table published one index name fourteen times at fourteen percentages,
      which reads as a duplicated row and is really the finding — twelve partitions at 99% that
      the maintenance job had never touched.
    * **Nothing said how big.** 99% fragmented is a different problem on 30 MB than on 53 GB, and
      the size decides whether the rebuild fits in the window at all. The collector had measured
      `page_count` all along and the page dropped it.
    * **The action disagreed with the tool that chose it.** The collector calls >=60% REBUILD and
      the rest REORGANIZE; the page called everything >=30% a REBUILD, so every row between 30 and
      59 was rendered wrong.

    Rows collected before this landed carry none of the extra fields. They render as `-` rather
    than being dropped — a store holds weeks of them, and a page that hid them would look like the
    fragmentation had been fixed.
    """
    distinct = {row.get("item", "").split("#p")[0] for row in fragmented}
    total_mb = sum(_float(row.get("size_mb")) for row in fragmented if _float(row.get("size_mb")) > 0)

    heading = f"### Fragmented ({len(fragmented)})"
    if len(distinct) < len(fragmented):
        # Said in the heading, because "157 fragmented indexes" and "157 fragmented partitions of
        # 22 indexes" are different findings and only the second one is true.
        heading += f" — {len(fragmented)} partitions across {len(distinct)} indexes"
    if as_of:
        heading += f" · fragmentation read {format_display_text(as_of)}"
    out = [heading, ""]
    if total_mb > 0:
        rebuild_mb = sum(max(_float(row.get("size_mb")), 0) for row in fragmented if _action_of(row) == "REBUILD")
        rebuild = sum(1 for row in fragmented if _action_of(row) == "REBUILD")
        out += [f"To rebuild: {rebuild}, {rebuild_mb:,.1f} MB. To reorganize: {len(fragmented) - rebuild}, {total_mb - rebuild_mb:,.1f} MB. "
                "Fragmentation is measured in LIMITED mode, so record count and page density are "
                "not collected — they need a SAMPLED scan.", ""]

    out += ["| Index | Part | Type | Frag | Pages | Size MB | Stats updated | Action |",
            "| --- | ---: | --- | ---: | ---: | ---: | --- | --- |"]
    ordered = sorted(fragmented, key=lambda r: _float(r.get("pct")), reverse=True)
    shown, hidden = _cap(ordered, limit)
    for row in shown:
        pct = row.get("pct") or "?"
        action = _action_of(row)
        pages = row.get("page_count") or ""
        out.append(
            f"| `{_index_label(row['item'])}` | {row.get('partition') or '-'} "
            f"| {_short_index_type(row.get('index_type'))} | {pct}% "
            f"| {f'{_int(pages):,}' if pages else '-'} | {row.get('size_mb') or '-'} "
            f"| {(row.get('stats_updated') or '-').replace('T', ' ')} | {action} |")
    if hidden:
        out.append(f"| _... and {hidden} more_ | | | | | | | |")
    out.append("")
    return out


def _not_read_section(not_read: list[dict[str, Any]]) -> list[str]:
    """The databases (and heaps) a metric could not read, by name: two databases of one server were left out of *Fragmented* on
    every night they were watched, and the page said *Fragmented (69)* and no more."""
    out = [f"### Not read ({len(not_read)})", "", "What is not read is in none of the lists below, and its absence there says nothing of it.", "",
           "| Database | Table | What was asked | Why |", "| --- | --- | --- | --- |"]
    out += [f"| {row['database'] or '-'} | {row['table'] or '-'} | {row['what']} | {row['why'].replace('|', ' ')} |"
            for row in sorted(not_read, key=lambda row: (row["database"], row["what"], row["table"]))]
    return [*out, ""]


def _heaps_section(heaps: list[dict[str, Any]], limit: int | None, *, as_of: str = "") -> list[str]:
    """The tables without a clustered index that a rebuild would do something for, the largest first.

    Two reasons, each with its own number: forwarded records (a read of such a row costs a second read) and pages that stand
    mostly empty (what a purge left; a heap gives nothing back by itself)."""
    room_mb = sum(max(_float(row["size_mb"]), 0) * (100 - max(_float(row["page_fullness_pct"]), 0)) / 100 for row in heaps)
    out = [f"### Heaps to rebuild ({len(heaps)})" + (f" · heaps read {format_display_text(as_of)}" if as_of else ""), "",
           "Tables without a clustered index. `ALTER INDEX` does nothing for them: `ALTER TABLE ... REBUILD` does, and rebuilds every "
           f"nonclustered index of the table with it. Room in their pages: {room_mb:,.0f} MB.", "",
           "| Table | Size MB | Rows | Forwarded | Pages full | Recommend action |", "| --- | ---: | ---: | ---: | ---: | --- |"]
    shown, hidden = _cap(sorted(heaps, key=lambda row: _float(row["size_mb"]), reverse=True), limit)
    out += [f"| `{_index_label(row['item'])}` | {row['size_mb'] or '-'} | {_int(row['rows']):,} | {row['forwarded_pct'] or '?'}% "
            f"| {row['page_fullness_pct'] or '?'}% | ALTER TABLE ... REBUILD, or a clustered index |" for row in shown]
    if hidden:
        out.append(f"| _... and {hidden} more_ | | | | | |")
    return [*out, ""]


def _index_label(item: Any) -> str:
    r"""An index's name as every table of the page writes it: ``database.schema.table.index``.

    The fragmentation collector names its item ``database\schema.table.index`` and the usage
    collector ``database.schema.table.index``, so one index read two ways in two tables of one page,
    and a name copied from *Fragmented* was not found by searching *All indexes*. Only what is shown
    changes: the stored item is the series' key and stays as it is.
    """
    return str(item).replace("\\", ".", 1)


def _short_index_type(value: Any) -> str:
    """`NONCLUSTERED INDEX` -> `NONCLUSTERED`. The word "INDEX" in an index table is noise."""
    text = str(value or "").strip()
    if not text:
        return "-"
    return text.removesuffix(" INDEX") or text


def _format_oracle_index_report(entry: dict[str, Any], *, limit: int | None) -> str:
    """The Oracle page: an index **inventory**, and it says so in its own title.

    A separate renderer rather than branches through the SQL Server one, because almost every
    sentence there is about a number Oracle does not have. "user_seeks = 0" cannot appear on a
    page where nothing counts seeks; "drop candidates" cannot be offered where nothing knows what
    is read. Sharing the layout while quietly leaving those columns empty would produce the one
    outcome this page exists to avoid — an index dropped because a report showed a zero that was
    never a measurement.

    What Oracle can state without being asked to start recording is here: what exists, how big it
    is, whether it still works, and how old its statistics are.
    """
    totals = entry.get("totals") or {}
    every = entry.get("indexes") or []
    out: list[str] = [f"Index Inventory Report — {entry['server_id']}"]
    if entry.get("ip"):
        out.append(f"Host: {entry['ip']}")
    if entry.get("collected_at"):
        out.append(f"Collected: {format_display_text(entry['collected_at'])}")
    out.append(f"Server dashboard: {server_dashboard_url(entry['server_id'])}")
    out.append(f"Fleet inventory: {inventory_url()}")
    out.append("")
    # First, and in the reader's way. Someone arriving from the SQL Server version of this page
    # will look for the usage columns, and the honest answer is that this instance is not
    # recording them — not that every index here is idle.
    out.append("## This instance does not record index usage")
    out.append("")
    out.append("Oracle keeps no per-index seek/scan counters unless each index is placed into"
               " `ALTER INDEX ... MONITORING USAGE`, which is a change to the database rather than"
               " to the monitor. So there are no usage columns and no drop candidates here: an"
               " index that is never read looks exactly like one read a thousand times a minute."
               " Everything below is what Oracle states on its own — what exists, its size,"
               " whether it is still usable, and how old its statistics are.")
    out.append("")
    out += ["| Metric | Count | Meaning |",
            "| --- | ---: | --- |",
            f"| indexes_total | {totals.get('indexes_total', 0)} | every index on a user table |",
            f"| unusable | {totals.get('unusable', 0)} | UNUSABLE — queries full-scan, DML raises ORA-01502 |",
            f"| unique_indexes | {totals.get('unique_indexes', 0)} | enforcing uniqueness; never drop candidates |",
            f"| never_analyzed | {totals.get('never_analyzed', 0)} | no statistics at all |",
            f"| stale_stats_30d | {totals.get('stale_stats_30d', 0)} | statistics older than 30 days |",
            ""]

    unusable = entry.get("disabled") or []
    if unusable:
        out += [f"### CRITICAL — {len(unusable)} UNUSABLE index(es)",
                "",
                "The definition is kept and the structure is gone: queries fall back to full"
                " scans and any DML on the table fails with ORA-01502.",
                "",
                "| Index | Type | Recommend action |",
                "| --- | --- | --- |"]
        shown, hidden = _cap(unusable, limit)
        for row in shown:
            out.append(f"| `{row['item']}` | {row['type']} | **ALTER INDEX ... REBUILD now** |")
        if hidden:
            out.append(f"| _... and {hidden} more_ | | |")
        out.append("")

    stale = [row for row in every if str(row.get("last_stats", "")) == "never"]
    if stale:
        out += [f"### Never analyzed ({len(stale)})",
                "",
                "No statistics were ever gathered for these, so the optimizer is costing them"
                " from defaults. On 8i that is the rule-based path in practice.",
                "",
                "| Index | Table | Recommend action |",
                "| --- | --- | --- |"]
        shown, hidden = _cap(sorted(stale, key=lambda r: r["item"]), limit)
        for row in shown:
            out.append(f"| `{row['item']}` | {row.get('table', '')} | ANALYZE INDEX ... COMPUTE STATISTICS |")
        if hidden:
            out.append(f"| _... and {hidden} more_ | | |")
        out.append("")

    if every:
        # Biggest first: without a usage column, size is the only cost this page can show, and
        # cost is what makes one row worth stopping on rather than the next.
        def by_size(row):
            try:
                return -float(str(row.get("size_mb") or 0))
            except ValueError:
                return 0.0

        shown, hidden = _cap(sorted(every, key=lambda r: (by_size(r), r["item"])), limit)
        out += [f"### All indexes ({len(every)})",
                "",
                "Every index on the instance, largest first.",
                "",
                "| Index | Table | Type | Uniq | PK | Constr | Unusable | Size MB | Extents "
                "| last_stats_update |",
                "| --- | --- | --- | :-: | :-: | :-: | :-: | ---: | ---: | --- |"]
        for row in shown:
            out.append(
                "| `{item}` | {table} | {type} | {uq} | {pk} | {ct} | {dis} | {size} | {ext} "
                "| {stats} |".format(
                    item=row["item"], table=row.get("table", ""), type=row["type"],
                    uq="Y" if row["is_unique"] else "", pk="Y" if row["is_primary"] else "",
                    ct="Y" if row["is_uq_constr"] else "", dis="Y" if row["is_disabled"] else "",
                    size=row.get("size_mb", ""), ext=row.get("extents", ""),
                    stats=row.get("last_stats", "never")))
        if hidden:
            out.append(f"| _... and {hidden} more_ |" + " |" * 9)
        out.append("")

    if not (unusable or stale):
        out.append("No unusable indexes, and every index has statistics.")
    return "\n".join(out).rstrip() + "\n"


def format_index_report(entry: dict[str, Any], *, limit: int | None = DEFAULT_DETAIL_LIMIT) -> str:
    """Render one server's index report as tables, each row carrying its own recommended action.

    Tables rather than prose: every row here is a decision about one index, and a decision needs
    the facts side by side. The action column is per row and not per section, because the right
    action genuinely differs within a section - a disabled clustered index must be rebuilt now,
    a disabled nonclustered one can equally well be dropped.

    An Oracle server is rendered by :func:`_format_oracle_index_report` instead: it has no usage
    counters at all, and every heading here is about one.
    """
    if str(entry.get("engine") or "") == "oracle":
        return _format_oracle_index_report(entry, limit=limit)
    totals = entry.get("totals") or {}
    short = entry.get("short_sample") or {}

    def of_sample(key: str) -> object:
        """A count that is of the sample: none on a short one, where it says how little was seen."""
        return "-" if short else totals.get(key, 0)

    out: list[str] = [f"Index Usage Report — {entry['server_id']}"]
    if entry.get("ip"):
        out.append(f"Host: {entry['ip']}")
    if entry.get("collected_at"):
        out.append(f"Collected: {format_display_text(entry['collected_at'])}")
    out.append(f"Server dashboard: {server_dashboard_url(entry['server_id'])}")
    # Up, not sideways. A "This report:" line pointing at the page the reader already has open
    # answers a question nobody asked; the link that is missing from here is the one back to the
    # fleet, which is where a reader goes next after deciding about this instance.
    out.append(f"Fleet inventory: {inventory_url()}")
    out.append("")

    # First, and loudly. Every number below is relative to this instant, and a reader who misses
    # it will read "user_seeks = 0" as "never used" and drop an index that is simply idle since
    # the last restart. Putting it under the tables was burying the one fact that qualifies them.
    since = (totals.get("counters_since") or entry.get("counters_since") or "").strip()
    uptime = totals.get("uptime_days") or ""
    if since or uptime:
        headline = "Usage counters cover " + (f"{uptime} day(s)" if uptime else "the period")
        if since:
            headline += f", since the instance restarted at {since}"
        out.append("## " + headline)
        out.append("")
        out.append("They are zeroed by a restart, so `user_seeks = 0` means \"not used since that"
                   " instant\", not \"never used\". `last_stats_update` is a different clock again:"
                   " it is set by UPDATE STATISTICS / auto-update, not by usage, so a heavily used"
                   " index can still carry statistics from months ago.")
        out.append("")
        # The metric reports detail from 12 hours of uptime, so this report can now be read long
        # before the sample is safe to act on. The counts below are the same either way; what
        # changes is whether "droppable" means anything yet, and that has to be stated where the
        # counts are, not left to whoever remembers the collector's rule.
        if short:
            needs = f" of the {short['needs']} they need" if short["needs"] else ""
            out.append(f"> **Short sample — do not drop anything on the strength of this report.**"
                       f" The counters cover only {uptime} day(s){needs}"
                       " (`trusted_min_hours` of MAINTENANCE_INDEX_USAGE). A weekly report, a month-end close or a"
                       " quarterly batch has not necessarily run yet, so an index serving one of"
                       " them still reads as cold. Use this to see the shape of the instance;"
                       " re-read it after the sample is complete before dropping anything.")
            out.append("")

    out += ["| Metric | Count | Meaning |",
            "| --- | ---: | --- |",
            f"| indexes_total | {totals.get('indexes_total', 0)} | every index on a user table |",
            f"| used | {totals.get('used', 0)} | had a seek, scan or lookup |",
            f"| unused | {of_sample('unused')} | written but never read |",
            f"| cold | {of_sample('cold')} | never read AND never written since restart |",
            f"| disabled | {totals.get('disabled', 0)} | ALTER INDEX ... DISABLE was run |",
            f"| droppable | {of_sample('droppable')} | nonclustered, not unique, no constraint, never read |"]
    if totals.get("fragmented") or entry.get("fragmented"):
        to_rebuild = sum(1 for row in entry.get("fragmented") or [] if _action_of(row) == "REBUILD")
        out.append(f"| fragmented | {len(entry.get('fragmented') or [])} | 30 % or more: {to_rebuild} to rebuild, the others to reorganize |")
    if entry.get("heaps"):
        out.append(f"| heaps | {len(entry['heaps'])} | tables without a clustered index that a rebuild would do something for |")
    out.append("")
    if entry.get("not_read"):
        out += _not_read_section(entry["not_read"])
    clustered = [d for d in entry.get("disabled", []) if d.get("clustered")]
    if clustered:
        out += [f"### CRITICAL — {len(clustered)} disabled CLUSTERED index(es)",
                "",
                "| Index | Type | Impact | Recommend action |",
                "| --- | --- | --- | --- |"]
        shown, hidden = _cap(clustered, limit)
        for row in shown:
            out.append(f"| `{row['item']}` | CLUSTERED | table is inaccessible | "
                       "**ALTER INDEX ... REBUILD now** |")
        out.append("")

    other_disabled = [d for d in entry.get("disabled", []) if not d.get("clustered")]
    if other_disabled:
        out += [f"### Disabled indexes ({len(other_disabled)})",
                "",
                "| Index | Type | Impact | Recommend action |",
                "| --- | --- | --- | --- |"]
        shown, hidden = _cap(other_disabled, limit)
        for row in shown:
            out.append(f"| `{row['item']}` | {row['type']} | structure gone, definition kept | "
                       "REBUILD to restore, or DROP if not wanted |")
        if hidden:
            out.append(f"| _... and {hidden} more_ | | | |")
        out.append("")

    per_db = sorted(entry.get("databases", []),
                    key=lambda d: (d.get("droppable", 0), d.get("cold", 0)), reverse=True)
    listed = [d for d in per_db if d.get("droppable") or d.get("cold") or d.get("disabled")]
    if listed:
        out += ["### By database",
                "",
                "| Database | Total | Cold | Disabled | Droppable | Recommend action |",
                "| --- | ---: | ---: | ---: | ---: | --- |"]
        shown, hidden = _cap(listed, limit)
        for row in shown:
            drop = row.get("droppable", 0)
            action = ("wait — short sample" if drop and short else "review the drop candidates above" if drop
                      else "no action — cold indexes here are constraints or clustered")
            out.append(f"| {row['database']} | {row.get('indexes_total', 0)} | {row.get('cold', 0)} "
                       f"| {row.get('disabled', 0)} | {drop} | {action} |")
        if hidden:
            out.append(f"| _... and {hidden} more_ | | | | | |")
        out.append("")

    droppable = sorted(entry.get("droppable", []), key=lambda r: r["writes"], reverse=True)
    if droppable:
        out += [f"### Never read in {entry.get('uptime_days') or '?'} day(s) of counters, no drop candidates yet ({len(droppable)})"
                if short else f"### Drop candidates ({len(droppable)})",
                "",
                "Nonclustered, not unique, not enforcing a constraint, never read. "
                "Highest write cost first — that is what the index is charging for.",
                "",
                "| Index | user_updates | last_read | State | Recommend action |",
                "| --- | ---: | --- | --- | --- |"]
        shown, hidden = _cap(droppable, limit)
        for row in shown:
            out.append(f"| `{row['item']}` | {row['writes']} | {row['last_read']} | {row['kind']} | "
                       f"{'wait — short sample' if short else 'review, then DROP'} |")
        if hidden:
            out.append(f"| _... and {hidden} more_ | | | | |")
        out.append("")

    fragmented = entry.get("fragmented") or []
    if fragmented:
        out += _fragmented_section(fragmented, limit, as_of=str(entry.get("fragmentation_as_of") or ""))
    heaps = entry.get("heaps") or []
    if heaps:
        out += _heaps_section(heaps, limit, as_of=str(entry.get("heaps_as_of") or ""))

    every = entry.get("indexes") or []
    if every:
        shown, hidden = _cap(sorted(every, key=lambda r: r["item"]), limit)
        out += [f"### All indexes ({len(every)})",
                "",
                "Every index on the instance, including the healthy ones — the answer to "
                "\"is THIS index used?\" has to be here, not only the problems.",
                "",
                "| Index | id | Type | Uniq | PK | Constr | Filt | Disabled | seeks | scans | "
                "lookups | updates | last_read | last_stats_update | State | Recommend action |",
                "| --- | ---: | --- | :-: | :-: | :-: | :-: | :-: | ---: | ---: | ---: | ---: "
                "| --- | --- | --- | --- |"]
        for row in shown:
            out.append(
                "| `{item}` | {index_id} | {type} | {uq} | {pk} | {ct} | {fl} | {dis} | {seeks} "
                "| {scans} | {lookups} | {writes} | {last_read} | {last_stats} | {state} "
                "| {action} |".format(
                    item=row["item"], index_id=row["index_id"], type=row["type"],
                    uq="Y" if row["is_unique"] else "", pk="Y" if row["is_primary"] else "",
                    ct="Y" if row["is_uq_constr"] else "", fl="Y" if row["has_filter"] else "",
                    dis="Y" if row["is_disabled"] else "",
                    seeks=row["seeks"], scans=row["scans"], lookups=row["lookups"],
                    writes=row["writes"], last_read=row["last_read"],
                    last_stats=row.get("last_stats", "never"),
                    state=row["kind"] or "-", action=_recommend(row, short=bool(short))))
        if hidden:
            out.append(f"| _... and {hidden} more_ |" + " |" * 15)
        out.append("")

    if not (clustered or other_disabled or droppable or fragmented or heaps):
        out.append("No disabled indexes, no drop candidates and nothing fragmented"
                   + (" in what was read." if entry.get("not_read") else "."))
    return "\n".join(out).rstrip() + "\n"


def _age_html(collected_at: Any) -> str:
    """Where the page says how long ago it was read - counted by the browser: a page whose server is no longer collected is
    written by nobody again, and only its reader's clock knows its age."""
    return f' · <span data-read-at="{_escape(str(collected_at))}"></span>' if collected_at else ""


#: Fills :func:`_age_html`; a dated copy (``?date=``) is of its day and says nothing.
_AGE_JS = ("<script>(function(){if(new URLSearchParams(location.search).get('date'))return;"
           "document.querySelectorAll('[data-read-at]').forEach(function(e){"
           "var h=(Date.now()-Date.parse(e.getAttribute('data-read-at')))/36e5;if(!(h>=0))return;"
           "e.textContent=h<1?'read less than an hour ago':'read '+(h<48?Math.floor(h)+' h':Math.floor(h/24)+' days')+' ago';"
           "});})();</script>")


def write_index_list(fleet: dict[str, dict[str, Any]], out_dir: Path, *, order: list[str] | None = None,
                     stamp: str | None = None, archive_only: bool = False) -> Path:
    """``index-usage.html``: every server's index report in one table - when it was read, how far its counters reach and what
    it found - and, apart, the pages no pass writes any more.

    The menu opened one server's page, the first by name; each carries a picker over the others, but the one it opened was
    of a server whose index metric had stopped, twelve days old under a menu entry of today."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    peers = build_peer_links(fleet, order)
    for peer in peers:
        entry = fleet[peer["server_id"]]
        totals, short = entry.get("totals") or {}, entry.get("short_sample")
        oracle = str(entry.get("engine") or "") == "oracle"
        covers = "-" if oracle else f"{entry.get('uptime_days')} days" if entry.get("uptime_days") else (
            f"since {entry['counters_since']}" if entry.get("counters_since") else "-")
        candidates = ("no usage is read" if oracle else f"<span class='badge bg-yellow-lt'>{_escape(_covers(entry))}</span>" if short
                      else f"{len(entry.get('droppable') or []):,}")
        dot = f'<span class="dot" style="background:{_PEER_COLORS[peer["status"]]};margin-right:7px"></span>'
        rows.append(
            f"<tr><td>{dot}<a href='{_escape(peer['file'])}'>{_escape(peer['server_id'])}</a></td>"
            f"<td>{_escape(engine_sections.section_label(peer['engine']))}</td>"
            f"<td>{_escape(format_display_text(entry.get('collected_at')))}</td><td>{_escape(covers)}</td>"
            f"<td class='num-cell'>{_int(totals.get('indexes_total')) or len(entry.get('indexes') or []):,}</td>"
            f"<td class='num-cell'>{candidates}</td><td class='num-cell'>{len(entry.get('disabled') or []):,}</td>"
            f"<td class='num-cell'>{len(entry.get('fragmented') or []):,}</td></tr>")
    written = {peer["file"] for peer in peers}
    left = [] if archive_only else sorted(path for path in out_dir.glob("index-usage_*.html") if path.name not in written)
    stale = "".join(
        f"<tr><td><a href='{_escape(path.name)}'>{_escape(path.stem.removeprefix('index-usage_'))}</a></td>"
        f"<td>{_escape(format_display(datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)))}</td></tr>" for path in left)
    newest = max((str(entry.get("collected_at") or "") for entry in fleet.values()), default="")
    head = "".join(f"<th>{name}</th>" for name in ("Server", "Engine", "Read at", "Counters cover")) + "".join(
        f"<th class='num-cell'>{name}</th>" for name in ("Indexes", "Drop candidates", "Disabled or unusable", "Fragmented"))
    page = page_kit.inline(report_head.body("index_usage_list",
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'><title>Index usage</title>"
        "<style>" + page_style.CSS + page_banner.CSS + '</style></head><body><header class="masthead"><div class="wrap">'
        + report_head.head(INDEX_PAGE, snapshot_at=format_display_text(newest), held=lambda name: (out_dir / name).exists(),
                           state=("", f"{len(rows)} servers read" + (f"; {len(left)} no longer collected" if left else "")))
        + "<!--dbo:block:title-->" + '<h1 class="title">Index usage</h1><p class="subtitle">one report per server: which indexes are used, disabled, '
        "fragmented, and which nobody read since the counters began"
        + _age_html(newest) + '</p><!--/dbo:block:title--></div></header><div class="wrap content"><!--dbo:blocks-->'
        + report_blocks.mark("servers", f"<div class='table-responsive'><table class='table table-sm'><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>")
        + report_blocks.mark("not_collected", f"<h3 class='part'>Not collected any more</h3><p class='subtitle'>The last pass read no index metric of these servers. Their pages are as "
           "they were last written.</p><div class='table-responsive'><table class='table table-sm'><thead><tr><th>Page</th>"
           f"<th>Last written</th></tr></thead><tbody>{stale}</tbody></table></div>" if stale else "")
        + "<!--/dbo:blocks--></div>" + _AGE_JS + "</body></html>"))
    if stamp:
        atomic_write_text(out_dir / report_archive.archive_name(stamp, INDEX_PAGE), page, made_again=True)
    path = out_dir / INDEX_PAGE
    if not archive_only:
        atomic_write_text(path, page, made_again=True)
    return path


#: What the pages in the folder were made of (:func:`_made_of`) and their names, written after the last of them. JSON, and
#: not named so: a ``.json`` in that folder is a page's data, which the showcase copies.
MADE_OF_FILE = "index-usage.made-of"


def _made_of(readings: list[dict[str, Any]], out_dir: Path, *, days: int, limit: int, day: str,
             order: list[str] | None) -> str:
    """Everything a build of the index pages is made of, in one word: the newest reading of each index metric on each
    server, and what the pages carry around it - the menu with its version, its links and a lockdown's notice, the
    numbers and names this node set for their blocks, the clock, the pages lying beside them. Two builds of one word write the
    same pages.

    ``day`` is part of it, so the day's own copy is written on each day."""
    stated = [
        readings,
        report_head.head(INDEX_PAGE, held=lambda name: (out_dir / name).exists()), sorted(report_declaration.page_blocks().items()),
        report_base_url(), format_offset(offset_minutes()), sorted(path.name for path in out_dir.glob("index-usage_*.html")),
        int(days), int(limit), day, order or []]
    return hashlib.sha256(json.dumps(stated, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _still_stand(out_dir: Path, made_of: str) -> list[str] | None:
    """The pages the folder holds, when they were made of ``made_of`` and every one of them is still there."""
    try:
        held = json.loads(_sealed.read_text_opened(out_dir / MADE_OF_FILE))
        pages = [str(name) for name in held["pages"]]
        return pages if held["made_of"] == made_of and all((out_dir / name).is_file() for name in pages) else None
    except (OSError, ValueError, KeyError, TypeError, _sealed.SealedTreeError):
        return None  # no record of them, or none this node can read: they are built


def create_index_reports(*, sqlite_path: str | Path, days: int = 3,
                         limit: int = DEFAULT_DETAIL_LIMIT,
                         server_id: str | None = None,
                         output_dir: str | Path | None = None,
                         config=None,
                         display_name: str | None = None,
                         as_of: str | None = None,
                         archive_only: bool = False,
                         order: list[str] | None = None,
                         when_changed: bool = False) -> dict[str, Any]:
    """One report per server that has index data. Returns the created report ids. ``order`` - the
    inventory's display order, which the picker follows (:func:`build_peer_links`).

    ``when_changed``: leave the pages as they are when what they are made of is what it was (:func:`_made_of`). The
    metric is read once a night and the scheduled pass comes every half hour, each time through a quarter of a million rows
    and a hundred megabytes of pages to write the ones that were there. A build asked for by hand always builds."""
    store = DbaBrainStore(sqlite_path)
    # Publish by default. A report that exists only as a store row is the state the operator was
    # complaining about: nowhere to click. <runtime>/reports is exactly what the webhost serves.
    if output_dir is None and config is not None:
        output_dir = Path(config.runtime_dir) / "reports"
    # A backfill is dated by the day it describes, not by the day it is run.
    day = (as_of or "")[:10].replace("-", "") or display_now().strftime("%Y%m%d")
    whole = bool(output_dir) and not server_id and not archive_only
    if whole:
        # Asked before the rows are read: a reading that lands between the two is in the pages and not in what they are
        # recorded as made of, and the next pass builds again.
        readings = MetricStore(sqlite_path).fetch_newest_readings(
            codes=_PAGE_CODES, days=int(days))
        around = {"days": days, "limit": limit, "day": day, "order": order}
        standing = _still_stand(Path(output_dir), _made_of(readings, Path(output_dir), **around)) if when_changed else None
        if standing is not None:
            return {"created": 0, "published": 0, "unchanged": len(standing), "report_ids": [],
                    "skipped": [{"reason": "the pages were made of the newest reading of every server"}]}
    servers = collect_index_rows(sqlite_path, days=int(days), as_of=as_of)
    # A server whose metric has not run yet has no totals; an empty report is noise. Deciding that
    # up front rather than inside the loop is what lets every page carry the full picker: the list
    # has to be the servers that WILL have a file, and page one cannot know that from page one.
    fleet = {name: entry for name, entry in servers.items()
             if entry.get("totals") or entry.get("databases")}
    # The picker is the whole fleet even when only one page is being rebuilt (`--server-id`): the
    # other pages are already on disk from the last full run, and dropping them from the one page
    # an operator happens to open is how a set of reports stops being navigable. Anything not on
    # disk and not being written now is left out — a link to a 404 looks like it should work.
    peers = [peer for peer in build_peer_links(fleet, order)
             if not server_id or peer["server_id"] == server_id
             or (output_dir and (Path(output_dir) / peer["file"]).exists())]
    rendered = {k: v for k, v in fleet.items() if not server_id or k == server_id}
    if not rendered:
        return {"created": 0, "report_ids": [],
                "skipped": [{"reason": "no index metric data in the window"}]}

    generated_at = format_display()
    if output_dir and not server_id:
        # Before the pages, whose menu offers it.
        write_index_list(fleet, Path(output_dir), order=order, stamp=day, archive_only=archive_only)
    report_ids: list[int] = []
    published_count = unchanged = 0
    for name in sorted(rendered):
        entry = rendered[name]
        # Two renderings on purpose. The published page is the one an operator reads and scrolls,
        # so it lists EVERYTHING - a truncated inventory cannot answer "is this index used?" for
        # the index they came to look up. The stored copy stays capped because it is a database
        # row that also feeds Telegram, where a 29k-row body is neither storable nor sendable.
        text = format_index_report(entry, limit=int(limit))
        published = ""
        if output_dir:
            full_text = format_index_report(entry, limit=None)
            published = str(write_index_report_html(entry, full_text, Path(output_dir), peers,
                                                    stamp=day, archive_only=archive_only))
            published_count += 1
        totals = entry.get("totals") or {}
        # The report is per server, so its level is the worst thing found on THAT server: a
        # disabled clustered index means a table is unreadable right now.
        level = "critical" if any(d.get("clustered") for d in entry.get("disabled", [])) else "logging"
        # A backfill republishes a past day as a page; it must not also file that day's findings
        # as new store reports, which would re-alert on things already dealt with days ago.
        if archive_only:
            continue
        # The pages are rebuilt every pass and the metric is read once a night: the same report was stored 67 times a
        # day for each server (3,519 rows in three days). A row is one reading's.
        source_id = f"index_usage:{name}:{entry.get('collected_at', '')}:{entry.get('fragmentation_as_of', '')}"
        if store.report_exists(report_code=INDEX_REPORT_CODE, source_id=source_id, since=str(entry.get("collected_at") or "")):
            unchanged += 1
            continue
        report_ids.append(store.insert_report(
            report_code=INDEX_REPORT_CODE,
            report_name=display_name or f"Index Usage — {name}",
            report_type=INDEX_REPORT_TYPE,
            report_level=level,
            report_text=text,
            source_type="metric_results",
            source_id=source_id,
            metadata={
                "server_id": name, "ip": entry.get("ip", ""),
                "collected_at": entry.get("collected_at", ""),
                "indexes_total": totals.get("indexes_total", 0),
                "droppable": len(entry.get("droppable", [])),
                "disabled": len(entry.get("disabled", [])),
                "fragmented": len(entry.get("fragmented", [])),
                "url": report_base_url() + html_file_name(name),
                "published_file": published,
                "generated_at": generated_at,
            },
        ))
    if whole:
        # After the last page, never before it: a build that stopped half way is not one to leave standing.
        pages = [INDEX_PAGE, *(html_file_name(name) for name in rendered)]
        atomic_write_text(Path(output_dir) / MADE_OF_FILE, json.dumps(
            {"made_of": _made_of(readings, Path(output_dir), **around),
             "pages": [*pages, *(report_archive.archive_name(day, name) for name in pages)]}))
    # `created` counts stored reports; `published` counts pages on disk. A backfill writes pages
    # without filing reports, so the two deliberately differ there.
    return {"created": len(report_ids), "published": published_count, "unchanged": unchanged,
            "report_ids": report_ids, "skipped": []}
