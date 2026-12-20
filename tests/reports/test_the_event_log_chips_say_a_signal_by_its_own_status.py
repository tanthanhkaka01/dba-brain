"""A disk's bad blocks read on the page as what they are - CRITICAL, named - not as one more amber count.

2.5.0.2 (the operator, 2026-12-18: *why is this SQL Server's report not critical for disk F, bad sectors?*):
ACME-192-0-2-53 logged 492 disk 7 *has a bad block* in a day. Once the collector held that CRITICAL, the
server page and the fleet page still drew every OS_EVENTLOG_CRITICAL row as an amber chip *N error events*, and
a signal row's detail was its message's ``top=`` - which a signal row has none of, so the bad blocks, the disk
and what to do were never on the page. Each chip now takes its row's own status, and a signal row says its finding.
"""

from __future__ import annotations

from dbabrain.reports.inventory_health import build_os_health
from dbabrain.reports.inventory_report import TEMPLATE_HTML as INVENTORY_PAGE
from dbabrain.reports.server_report import TEMPLATE_HTML as SERVER_PAGE

SERVER_TEMPLATE = SERVER_PAGE.read_text(encoding="utf-8")
INVENTORY_TEMPLATE = INVENTORY_PAGE.read_text(encoding="utf-8")
AT = "2026-12-18T08:10:00Z"
BAD_BLOCKS = ("0 event(s) in the last 3600s. Lasting: 500 event(s) in the last 86400s, ids=Disk/7 x500, "
              "newest_at=2026-12-18T01:50:50Z The device; \\Device\\Harddisk2\\DR2; has a bad block. - CRITICAL "
              "while one is in that window. Next: the disk holds bad blocks and a damaged medium does not heal.")


def _row(item, value, status, message):
    return {"metric_code": "OS_EVENTLOG_CRITICAL", "metric_item": item, "metric_value": str(value),
            "status": status, "message": message, "collected_at": AT}


def _events():
    rows = [_row("signal:storage", 500, "CRITICAL", BAD_BLOCKS),
            _row("signal:hardware", 0, "OK", "No hardware signal in the System log over the last 3600s."),
            _row("System", 500, "LOGGING", "window_hours=24, latest=2026-12-18T06:56:27Z, top=event_id=7 count=492 "
                 "source=Disk text=has a bad block., truncated=yes")]
    return {e["log"]: e for e in build_os_health({(r["metric_code"], r["metric_item"]): r for r in rows})["events"]}


def test_a_signal_row_carries_its_status_and_its_whole_finding():
    storage = _events()["signal:storage"]
    assert (storage["signal"], storage["status"], storage["count"]) == (True, "CRITICAL", 500)
    assert "has a bad block" in storage["detail"] and "does not heal" in storage["detail"]


def test_a_log_row_stays_context_with_its_top_ids():
    system = _events()["System"]
    assert (system["signal"], system["status"]) == (False, "LOGGING")
    assert system["detail"].startswith("event_id=7 count=492")


def test_the_server_page_colours_each_event_chip_by_its_own_status():
    assert 'const eventTone = e =>' in SERVER_TEMPLATE and 'st==="CRITICAL" ? " crit"' in SERVER_TEMPLATE
    assert '<span class="chip warn"><b>${esc(e.log)}</b>' not in SERVER_TEMPLATE


def test_the_fleet_page_colours_each_event_chip_by_its_own_status_and_names_a_signals_finding():
    assert "const evtTone = e =>" in INVENTORY_TEMPLATE and "st==='CRITICAL' ? 'crit'" in INVENTORY_TEMPLATE
    assert 'title="${esc(e.detail)}"' in INVENTORY_TEMPLATE
    assert ': ${e.count} error events</span>`).join("")' not in INVENTORY_TEMPLATE
