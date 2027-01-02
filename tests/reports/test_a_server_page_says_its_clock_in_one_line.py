"""A server's page says its clock in one place, a fact of the verdict (1.505; a full-width line until 2026-12-09).

Every instance's clock is read against one reference each hour (INSTANCE_CLOCK) and every host's NTP state
(OS_TIME_SYNC), but on the server page the two were charts folded under *Detailed / raw metrics* - the
operator, 2026-12-09, asked where the clock check was on the report at all. The line says the newest offset
against the reference, the zone and NTP, each in the collector's own status, and nothing when neither is
collected on that server.
"""

from __future__ import annotations

from pathlib import Path

from dbabrain.reports import server_report

OFFSET = ("reference 2026-12-09 11:13:20 +07:00 (dc-pri.example.lan), server 2026-12-09 11:13:20 +07:00: +0.044 s, "
          "0.044 s ahead of the reference (+/- 0.005 s; WARNING at 5 s, CRITICAL at 60 s).")


def _entry(code, item, last, status="OK", message="", at=1000, text=""):
    return {"code": code, "item": item, "last": last, "lastText": text or str(last), "status": status,
            "message": message, "lastAt": at}


def test_the_newest_offset_zone_and_ntp_are_said_with_the_reference_and_its_uncertainty():
    clock = server_report.build_clock([
        _entry("INSTANCE_CLOCK", "clock_offset", -0.017, at=900, message=OFFSET.replace("+0.044", "-0.017")),
        _entry("INSTANCE_CLOCK", "clock_offset", 0.044, at=1000, message=OFFSET),
        _entry("INSTANCE_CLOCK", "time_zone", 420.0, message="server zone +07:00 - the same zone."),
        _entry("OS_TIME_SYNC", "time_sync", None, text="yes", message="NTPSynchronized is yes."),
        _entry("OS_CPU_USAGE", "cpu", 12.0),
    ])
    assert clock["offset"] == 0.044 and clock["offsetAt"] == 1000
    assert (clock["reference"], clock["uncertainty"]) == ("dc-pri.example.lan", 0.005)
    assert (clock["zone"], clock["sync"], clock["syncStatus"]) == (420.0, "yes", "OK")


def test_a_clock_set_within_the_day_is_said_beside_the_ntp_state():
    clock = server_report.build_clock([
        _entry("OS_TIME_SYNC", "clock_steps", 76.9, status="LOGGING", at=1001, message="clock_steps=1, jumps=1, largest_seconds=76.9, at=2026-12-29T12:01:00Z"),
        _entry("OS_TIME_SYNC", "time_sync", None, text="yes", message="NTPSynchronized is yes.")])
    assert (clock["sync"], clock["steps"], clock["stepLargest"], clock["stepAt"]) == ("yes", 2, 76.9, "2026-12-29T12:01:00Z")
    assert "c.steps) small.push(" in (Path(server_report.__file__).parent / "templates" / "server_report.html").read_text(encoding="utf-8")


def test_a_drifting_clock_keeps_the_collector_s_status():
    clock = server_report.build_clock([_entry("INSTANCE_CLOCK", "clock_offset", 7.2, status="WARNING",
                                              message=OFFSET.replace("+0.044", "+7.200"))])
    assert clock["offsetStatus"] == "WARNING" and "zone" not in clock and "sync" not in clock


def test_a_server_where_neither_is_collected_has_no_line():
    assert server_report.build_clock([_entry("OS_CPU_USAGE", "cpu", 12.0)]) == {}
    assert server_report.build_payload([], [])["clock"] == {}


def test_the_page_draws_the_clock_as_one_fact_of_the_verdict():
    """The operator, 2026-12-09: the full-width line under the verdict was too loud and too long - *a small card that
    stands out*. The clock is a fact beside Critical / Warning / Series, its detail on hover."""
    page = (Path(server_report.__file__).parent / "templates" / "server_report.html").read_text(encoding="utf-8")
    assert "function clockFact(c)" in page and "clockLine" not in page
    facts = page[page.index("function verdict(h, server, clock)"):]
    assert facts.index("Series</div>") < facts.index("${clockFact(clock)}") < facts.index("</div>\n  </div>`;")
    assert "verdict: () => verdict(d.health, server, d.clock)" in page


def test_the_os_reading_stands_beside_the_sql_one():
    """The clock is read by SQL and by the host's OS (the operator, 2026-12-09): both offsets on the line."""
    os_message = OFFSET.replace("+0.044", "+1.250").replace("+/- 0.005 s", "+/- 1.900 s")
    clock = server_report.build_clock([
        _entry("INSTANCE_CLOCK", "clock_offset", 0.044, message=OFFSET),
        _entry("OS_CLOCK", "clock_offset", 1.25, message=os_message),
        _entry("OS_CLOCK", "time_zone", 420.0, message="server zone +07:00 - the same zone."),
    ])
    assert (clock["offset"], clock["osOffset"], clock["osUncertainty"]) == (0.044, 1.25, 1.9)
    assert clock["zone"] == 420.0


def test_a_host_read_only_by_its_os_still_has_a_line():
    clock = server_report.build_clock([_entry("OS_CLOCK", "clock_offset", -0.4, message=OFFSET)])
    assert clock["osOffset"] == -0.4 and clock["reference"] == "dc-pri.example.lan" and "offset" not in clock
