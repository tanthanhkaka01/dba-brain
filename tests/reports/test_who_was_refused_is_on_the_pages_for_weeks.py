"""An address that tried to get in is on the page for weeks, each attempt counted once.

On 2026-12-10 one machine tried the accounts that products ship with on three servers, and sent a fourth nothing but
broken packets. The collectors look a day back and the page showed the newest read: the next morning it had never been
there, and no page said that the four had one visitor. The stored rows could not be added up either - a host is read
every hour over the last 24, and seven reads that each said 12 were the same twelve.
"""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from dbabrain.db.metric_store import MetricStore
from dbabrain.lib import refusals, report_settings
from dbabrain.reports import refused

NOW = int(datetime.datetime(2026, 12, 30, 14, 30, tzinfo=datetime.timezone.utc).timestamp())
HOUR, DAY = 3600, 86400
SCANNER = "192.0.2.16"


def _iso(epoch, form="%Y-%m-%dT%H:%M:%SZ"):
    return datetime.datetime.fromtimestamp(epoch, tz=datetime.timezone.utc).strftime(form)


def _row(server, hours, *, source=SCANNER, code="SECURITY_HOST_LOGONS", kind="failed logon", way="SSH password", account="root (3)", names=0, read=NOW, **more):
    """One read's row: ``hours`` is ``{hours ago: times}``."""
    at = {NOW - ago * HOUR: times for ago, times in hours.items()}
    fields = {"kind": kind, "source": source, "account": account, "names_no_account_has": names, "reason": "wrong password or key", "way": way,
              "first": _iso(min(at)), "last": _iso(max(at)), "by_hour": ";".join(f"{_iso(one, '%Y-%m-%dT%H')}x{times}" for one, times in at.items()), **more}
    return {"server_id": server, "metric_code": code, "metric_item": f"source:{source}", "metric_unit": "attempts", "collected_at": _iso(read),
            "message": " | ".join(f"{name}={value}" for name, value in fields.items())}


def _count(*rows, days=30):
    return refusals.by_server(rows, now=NOW, period=lambda _code: days * DAY)


def test_seven_reads_that_each_said_twelve_are_twelve():
    reads = [_row("H1", {9: 7, 8: 5}, read=NOW - ago * HOUR) for ago in range(7)]
    (row,), = _count(*reads).values()
    assert (row["times"], row["address"], row["way"]) == (12, SCANNER, "SSH")


def test_an_hour_a_read_saw_half_of_is_the_most_that_any_read_saw():
    """The hour at the end of a read is not over, and the one at its beginning is cut off."""
    (row,), = _count(_row("H1", {5: 3}), _row("H1", {5: 9, 4: 2}), _row("H1", {5: 1, 4: 6})).values()
    assert row["times"] == 9 + 6


def test_what_is_older_than_the_period_is_not_counted_and_moves_no_first():
    (row,), = _count(_row("H1", {24 * 40: 100, 24 * 3: 4}), _row("H1", {24 * 3: 4, 2: 1}), days=30).values()
    assert (row["times"], row["first"], row["last"]) == (5, NOW - 3 * DAY, NOW - 2 * HOUR)
    assert _count(_row("H1", {24 * 40: 100}), days=30) == {}


def test_a_row_of_before_the_hours_were_written_is_not_guessed_at():
    old = _row("H1", {5: 3})
    old["message"] = old["message"].split(" | by_hour=")[0]
    assert _count(old) == {}


def test_a_login_and_a_broken_packet_of_one_address_are_told_apart():
    engine = {"code": "SECURITY_FAILED_LOGINS", "way": "SQL Server"}
    rows = _count(_row("S1", {5: 34}, kind="failed login", account="sa", names=10, **engine), _row("S1", {5: 40}, kind="refused connection", account="", **engine))["S1"]
    assert [(row["kind"], row["times"], row["accounts"], row["unknownNames"]) for row in rows] == [
        ("refused connection", 40, [], 0), ("failed login", 34, ["sa"], 10)]


def test_windows_says_its_logon_types_and_is_one_way_in():
    (row,), = _count(_row("H1", {5: 3}, way="network (2); remote desktop (1)", account="CORP\\ann (2); CORP\\bob (1)", machine="PC-7 (3)")).values()
    assert (row["way"], row["accounts"], row["machine"]) == ("Windows", ["CORP\\ann", "CORP\\bob"], "PC-7")


# -- one address, several servers --------------------------------------------------------------------------------------- #
MODELS = [{"server_id": "S1", "ip": "198.51.100.1", "reportUrl": "s1.html"}, {"server_id": "S1-HOST", "ip": "198.51.100.1"},
          {"server_id": "S2", "ip": "198.51.100.2"}, {"server_id": "APP", "ip": "198.51.100.9"}]


def _fleet(*rows, **own):
    settings = report_settings.declared({("inventory", "refused", name, ""): value for name, value in own.items()})
    return refused.for_fleet(_count(*rows), MODELS, settings=settings)


def test_an_address_that_two_servers_refused_is_one_row_that_names_them():
    (row,) = _fleet(_row("S1", {5: 34}), _row("S2", {30: 41}, kind="refused connection", way="SQL Server", code="SECURITY_FAILED_LOGINS"),
                    _row("S2", {2: 1}, source="198.51.100.77"))
    assert (row["address"], row["times"], [(one["server_id"], one["times"], one["reportUrl"]) for one in row["servers"]]) == (
        SCANNER, 75, [("S2", 41, ""), ("S1", 34, "s1.html")])
    assert row["servers"][0]["ways"] == {"SQL Server, refused connection": 41} and row["first"] == NOW - 30 * HOUR


def test_an_instance_and_its_host_are_one_server():
    assert _fleet(_row("S1", {5: 3}), _row("S1-HOST", {5: 3})) == []


def test_from_how_many_servers_on_is_the_blocks_setting():
    rows = _row("S1", {5: 3}), _row("S2", {5: 3})
    assert len(_fleet(*rows)) == 1 and _fleet(*rows, least_servers=3) == []


@pytest.mark.parametrize("source", ["this host", "<local machine>", "<named pipe>", "127.0.0.1", "::1"])
def test_what_is_no_address_of_another_machine_is_not_of_several_servers(source):
    assert _fleet(_row("S1", {5: 3}, source=source), _row("S2", {5: 3}, source=source)) == []


def test_an_address_of_the_inventory_has_its_name():
    (row,) = _fleet(_row("S1", {5: 3}, source="198.51.100.9"), _row("S2", {5: 3}, source="198.51.100.9"))
    assert row["name"] == "APP"


# -- the block of one server --------------------------------------------------------------------------------------------- #
SETTINGS = report_settings.declared()


def _block(rows=(), first=None, newest=()):
    return refused.for_server(_count(*rows).get("H1", []), first=first or {}, newest=list(newest), names={}, settings=SETTINGS, now=NOW, every={"SECURITY_HOST_LOGONS": HOUR})


def _first(days_ago, covers=DAY):
    return {"SECURITY_HOST_LOGONS": {"collected_at": _iso(NOW - days_ago * DAY), "message": f"failed_logons=0 | window_seconds={DAY} | covers_seconds={covers} | by_hour=yes"}}


def test_a_period_longer_than_what_is_kept_is_told():
    """A quiet month and a month nobody read look the same."""
    assert _block(first=_first(3))["since"] == [{"what": "the host", "at": NOW - 4 * DAY}]
    assert _block(first=_first(29))["since"] == [], "that read looked a day back: thirty days are whole"
    assert _block(first=_first(29, covers=HOUR))["since"] == [{"what": "the host", "at": NOW - 29 * DAY - HOUR}], "its log held an hour of the day"


def test_a_log_that_is_written_over_before_it_is_read_again_is_said():
    def newest(covers):
        return [{"metric_code": "SECURITY_HOST_LOGONS", "metric_unit": "summary", "metric_item": "logons",
                 "message": f"failed_logons=3 | window_seconds=86400 | covers_seconds={covers} | by_hour=yes"}]
    assert _block(first=_first(29), newest=newest(20 * 60))["short"] == [{"what": "the host", "holds": "20 min"}]
    assert _block(first=_first(29), newest=newest(HOUR))["short"] == []


def test_a_log_nobody_writes_to_covers_no_hour():
    """63 hosts of one estate write no failed logon down, and said of it that they had been read for the whole time."""
    read = {"collected_at": _iso(NOW), "message": "failed_logons=not audited | window_seconds=86400 | covers_seconds=86400 | by_hour=yes"}
    assert refusals.covers(read) == 0 and refusals.covered_since(read) == NOW
    assert refusals.covers({"message": "refusals=0 | covers_seconds=172800 | by_hour=yes"}) == 172800


def test_a_log_that_was_not_read_is_said_and_another_log_of_the_metric_is_not_it():
    said = _block(newest=[{"metric_code": "SECURITY_HOST_LOGONS", "metric_unit": "unreadable", "metric_item": item, "message": f"{item}: denied"}
                          for item in ("source", "service")])
    assert said["notRead"] == [{"what": "the host", "why": "source: denied"}] and said["rows"] == []


def test_a_server_no_metric_of_these_reads_has_no_block():
    assert _block() == {}


def test_the_store_answers_since_when_the_rows_are_by_the_hour(tmp_path):
    store = MetricStore(tmp_path / "store.sqlite")
    store.initialize()
    with store.connect() as conn:
        conn.execute("INSERT INTO metric_runs (run_id, started_at, status) VALUES (1, ?, 'DONE')", (_iso(NOW),))
        for ago, says in ((9, "failed_logons=4 | window_seconds=86400"), (3, "failed_logons=4 | window_seconds=86400 | covers_seconds=86400 | by_hour=yes"),
                          (1, "failed_logons=0 | window_seconds=86400 | covers_seconds=86400 | by_hour=yes")):
            conn.execute("INSERT INTO metric_results (run_id, collected_at, target_id, server_id, ip, db_type, db_name, metric_code, metric_item, "
                         "metric_value, metric_unit, status, importance, message) VALUES (1, ?, 'H1', 'H1', '', 'host', '', 'SECURITY_HOST_LOGONS', "
                         "'logons', '4', 'summary', 'LOGGING', 1, ?)", (_iso(NOW - ago * DAY), says))
    found = store.fetch_first_reads(codes=list(refusals.CODES), saying=refusals.BY_HOUR, seconds=30 * DAY, as_of="2026-12-30")
    assert refusals.covered_since(found["H1"]["SECURITY_HOST_LOGONS"]) == NOW - 4 * DAY


def test_both_pages_draw_it_and_say_that_nobody_is_told():
    templates = Path(refused.__file__).parent / "templates"
    server, fleet = ((templates / name).read_text(encoding="utf-8") for name in ("server_report.html", "inventory_report.html"))
    assert "refused: () => refusedBlock(d.refused)" in server and "It tells nobody" in server and "Not the whole period:" in server
    assert "const REFUSED = __REFUSED__;" in fleet and "It tells nobody" in fleet
