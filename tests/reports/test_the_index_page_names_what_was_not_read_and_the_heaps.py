"""The page a rebuild is planned from says which databases are not on it, and which tables have no index to rebuild.

It said *Fragmented (69)* of a server two of whose databases had never been read, and nothing of heaps: a table without a clustered index is in neither
of the lists above, and one database held 161 GB of them, one table's pages 4.8 % full.
"""

from __future__ import annotations

from dbabrain.lib import report_blocks
from dbabrain.reports import index_report as ir

AT, HEAPS_AT = "2026-12-30T19:10:00Z", "2026-12-30T19:40:00Z"


def _row(code, item, value, unit, message, at=AT):
    return {"server_id": "S1", "ip": "192.0.2.9", "collected_at": at, "metric_code": code, "metric_item": item, "metric_value": value, "metric_unit": unit,
            "status": "LOGGING", "message": message}


def _heap(table, size_mb, forwarded, full, at=HEAPS_AT):
    return _row(ir.HEAP_METRIC_CODE, f"SALES\\dbo.{table}", forwarded, "percent",
                f"db=SALES | schema=dbo | table={table} | forwarded_records=10 | rows=50600 | page_count=18500 | size_mb={size_mb} | page_fullness_pct={full} "
                "| action=ALTER TABLE ... REBUILD (or add a clustered index)", at)


ROWS = [
    _row(ir.INDEX_METRIC_CODE, "index_usage :: summary", "2", "summary", "indexes_total=2, used=2, databases_read=2 of 3, uptime_days=30.0, counters_since=2026-11-30 19:38:22"),
    _row(ir.INDEX_METRIC_CODE, "SALES.dbo.Orders.PK_Orders", "0", "user_updates", "USED: db=SALES, schema=dbo, table=Orders, type_desc=CLUSTERED, is_primary_key=1, user_seeks=4"),
    _row(ir.INDEX_METRIC_CODE, "not_read:OLDAPP", "not read", "unreadable", "db=OLDAPP | why=error 102: Incorrect syntax near '('."),
    _row(ir.FRAGMENTATION_METRIC_CODE, "not_read:OLDAPP", "not read", "unreadable", "db=OLDAPP | why=error 102: Incorrect syntax near '('."),
    _heap("OrderHistory", "144.5", "0.0", "4.8"), _heap("AppLog", "2508.4", "22.4", "91.0"), _heap("Yesterday", "9.0", "50.0", "9.0", "2026-12-29T19:40:00Z"),
    _row(ir.HEAP_METRIC_CODE, "not_read:SALES\\dbo.Huge", "not read", "unreadable", "db=SALES | schema=dbo | table=Huge | size_mb=18646.1 | why=the 900 seconds of one read were over", HEAPS_AT),
    _row(ir.HEAP_METRIC_CODE, "heap_fragmentation :: summary", "125", "count", "heaps_scanned(>1000pg)=125 databases_read=3 of 3 heaps_not_read=1", HEAPS_AT),
]


def _entry(monkeypatch, rows=ROWS):
    class Store:
        def __init__(self, *_a, **_k):
            pass

        def fetch_newest_collections(self, *, codes, **_k):
            assert ir.HEAP_METRIC_CODE in codes
            return rows

    monkeypatch.setattr(ir, "MetricStore", Store)
    return ir.collect_index_rows("ignored")["S1"]


def test_a_database_that_was_not_read_is_named_with_why_before_the_lists(monkeypatch):
    text = ir.format_index_report(_entry(monkeypatch), limit=None)
    assert "### Not read (3)" in text and text.index("### Not read") < text.index("### All indexes")
    assert "| OLDAPP | - | fragmentation | error 102: Incorrect syntax near '('. |" in text and "| OLDAPP | - | index usage |" in text
    assert "| SALES | dbo.Huge | heaps | the 900 seconds of one read were over |" in text


def test_a_database_that_was_not_read_is_no_index(monkeypatch):
    entry = _entry(monkeypatch)
    assert [row["item"] for row in entry["indexes"]] == ["SALES.dbo.Orders.PK_Orders"] and entry["fragmented"] == []


def test_the_heaps_worth_a_rebuild_are_listed_the_largest_first(monkeypatch):
    text = ir.format_index_report(_entry(monkeypatch), limit=None)
    assert "### Heaps to rebuild (2) · heaps read" in text and "Yesterday" not in text, "the newest reading alone"
    assert "| `SALES.dbo.AppLog` | 2508.4 | 50,600 | 22.4% | 91.0% | ALTER TABLE ... REBUILD, or a clustered index |" in text
    assert text.index("SALES.dbo.AppLog") < text.index("SALES.dbo.OrderHistory")
    assert "Room in their pages: 363 MB" in text


def test_a_clean_page_does_not_answer_for_what_was_not_read(monkeypatch):
    kept = [row for row in ROWS if row["metric_code"] != ir.HEAP_METRIC_CODE]
    assert "nothing fragmented in what was read." in ir.format_index_report(_entry(monkeypatch, kept), limit=None)
    assert "nothing fragmented.\n" in ir.format_index_report(_entry(monkeypatch, [row for row in kept if row["metric_unit"] != "unreadable"]), limit=None)


def test_the_page_is_drawn_with_both_blocks_in_their_place(monkeypatch, tmp_path):
    entry = _entry(monkeypatch)
    page = ir.write_index_report_html(entry, ir.format_index_report(entry, limit=None), tmp_path).read_text(encoding="utf-8")
    assert page.index('data-block="not_read"') < page.index('data-block="heaps"') < page.index('data-block="all_indexes"')
    assert [block.code for block in report_blocks.BLOCKS["index_usage"]][3] == "not_read"
