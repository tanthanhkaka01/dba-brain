"""A metric alert, from what a server answered to the message in a chat - and every case where there must be none.

From 2026-12-18 to 2026-12-22 no ``severity_map`` lowered an alert and every test passed: the collector, the map, the
report and the queue were each tested on what the test handed them, and the fault sat between two of them (2.7.0.37).
The operator, 2026-12-22: *there must be use cases that simulate a metric alert - no alert, alert, a failure - enough
to catch it.*

So here a node runs as it does on its schedule. The test writes the node's files (``db_instances.json``,
``metric_definitions.json`` - the shipped definitions of three metrics - ``reports_config.json``,
``telegram_groups.json``), says what each server answers, and runs the three jobs one after another: the collect pass,
the scheduled reports, the Telegram sender. Two things only are played: the SQL driver (a server refuses the
connection, fails the statement or returns rows - the shipped SQL is what it is sent) and Telegram's API (what it was
sent, or that it was unreachable). What is asserted is what a person sees: which chat got a message, and what it names.

``Node.later`` moves everything the node stored into the past instead of moving the clock, so no module is handed a
clock of its own.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dbabrain.common import db_connect
from dbabrain.lib import config as lib_config
from dbabrain.lib import telegram_route
from dbabrain.lib.config import DbaBrainConfig
from dbabrain.lib.file_lock import FileLock
from dbabrain.metrics import collector
from dbabrain.metrics.collector import collect_metrics
from dbabrain.reports import metrics_reports as mr
from dbabrain.telegram import api, send_queue

SALES, STOCK = "ACME-192-0-2-10", "ACME-192-0-2-20"
STATUS, BACKUP, DISK = "INSTANCE_STATUS", "BACKUP_AGE", "STORAGE_DISK_FREE_SPACE"
CHATS = {"logging": "-1001", "warning": "-1002", "critical": "-1003"}
CRITICAL_REPORT, WARNING_REPORT = "rp_metric_hourly_critical", "rp_metric_hourly_warning"
TO_LOGGING = {"CRITICAL": "LOGGING", "ERROR": "LOGGING", "WARNING": "LOGGING", "NO_DATA": "LOGGING"}
ALWAYS = {name: None for name in ("from_year", "to_year", "from_month", "to_month", "from_day", "to_day",
                                  "from_hour", "to_hour", "from_minute", "to_minute")}
SHIPPED = Path(collector.__file__).parent / "catalogue" / "metric_definitions.json"

#: What only that metric's shipped SQL says: how the played driver knows which one it was sent.
SAYS = {STATUS: "'ONLINE'", BACKUP: "BACKUP_AGE (SQL Server)", DISK: "dm_os_volume_stats"}


class Refused(Exception):
    """The driver's error on connect."""


class Broken(Exception):
    """The driver's error on the statement, the connection open."""


REFUSED = Refused("Login timeout expired: the server did not answer.")
BROKEN = Broken("Invalid object name 'msdb.dbo.backupset'.")


def reads(status: str, *, item: str = "SALESDB", value: str = "1", unit: str = "", message: str = "") -> list[dict]:
    """One row as a collector's SQL returns it."""
    return [{"metric_item": item, "metric_value": value, "metric_unit": unit, "status": status,
             "message": message or f"{item} reads {value}."}]


class Connection:
    """A connection to one played server, and its cursor."""

    rowcount = -1

    def __init__(self, node: Node, server_id: str) -> None:
        self.node, self.server_id, self.rows = node, server_id, []

    def cursor(self):
        return self

    def execute(self, sql, *_params):
        [code] = [code for code, words in SAYS.items() if words in sql]
        self.node.asked.append((self.server_id, code))
        answer = self.node.says.get((self.server_id, code), reads("OK"))
        if isinstance(answer, Broken):
            raise answer
        self.rows = list(answer)

    @property
    def description(self):
        return [(name,) for name in (self.rows or reads("OK"))[0]]

    def fetchmany(self, size):
        taken, self.rows = self.rows[:size], self.rows[size:]
        return [tuple(row.values()) for row in taken]

    def nextset(self):
        return False

    def close(self):
        pass


def report(code: str, *, max_age: int = 900, repeat: int = 180, active: bool = True) -> dict:
    return {"report_code": code, "display_name": code, "metric_max_age_seconds": max_age, "active": active,
            "time_window": {**ALWAYS, "repeat_interval": repeat, "timeout": 1800}}


class Node:
    """A node with two SQL Servers, each answering OK to all three metrics until the test says otherwise."""

    def __init__(self, estate, monkeypatch) -> None:
        self.estate, self.monkeypatch = estate, monkeypatch
        self.db = estate.root / "store.sqlite3"
        self.config = DbaBrainConfig(log_dir=estate.root / "logs", runtime_dir=estate.root / "runtime",
                                     sqlite_path=self.db)
        self.says: dict[tuple[str, str], list[dict] | Exception] = {}
        self.telegram_answers = True
        self.sent: list[tuple[str, str]] = []

        shipped = json.loads(SHIPPED.read_text(encoding="utf-8"))
        shipped["metrics"] = [item for item in shipped["metrics"] if item["metric_code"] in (STATUS, BACKUP, DISK)]
        estate.write("metric_definitions.json", shipped)
        self.reports(report(CRITICAL_REPORT), report(WARNING_REPORT))
        self.chats(CHATS)
        self.inventory()
        estate.write("users.json", {"database_credentials": [
            {"server_id": server_id, "db_type": "sqlserver", "credentials": [
                {"credential_name": "monitor", "username": "monitor", "password_ref": "ACME_MONITOR", "role": "MONITOR"}]}
            for server_id in (SALES, STOCK)]})
        monkeypatch.setenv("ACME_MONITOR", "x")
        estate.write("telegram_config.json", {"enabled": True,
                                              "groups_file": str(estate.data_dir / "telegram_groups.json")})
        monkeypatch.setattr(lib_config, "DEFAULT_CONFIG_PATH", Path(estate.config()))

        self.asked: list[tuple[str, str]] = []      # the statements a server was sent
        self.connects: list[str] = []               # the connections tried
        monkeypatch.setattr(db_connect, "connect_engine", self._connect)
        monkeypatch.setattr(api, "call_telegram_api", self._telegram)

    # -- the node's files --------------------------------------------------------------------- #
    def inventory(self, sales: dict | None = None, **record) -> None:
        """SALES with this ``metrics`` block (and record fields), STOCK plain."""
        self.estate.db_instances(
            self.estate.instance(**{"server_id": SALES, "ip": "192.0.2.10", "major_version": 16,
                                    "default_credential_name": "monitor",
                                    "metrics": {"enabled": True, **(sales or {})}, **record}),
            self.estate.instance(server_id=STOCK, ip="192.0.2.20", major_version=16,
                                 default_credential_name="monitor", metrics={"enabled": True}))

    def reports(self, *entries: dict) -> None:
        self.estate.write("reports_config.json", {"reports": list(entries)})

    def chats(self, levels: dict[str, str]) -> None:
        self.estate.write("telegram_groups.json", {"telegram_groups": [
            {"group_id": chat, "title": f"ACME {level}", "group_type": "group", "notify_level": level,
             "source_notify_level": level, "allow_command": 10, "active": True} for level, chat in levels.items()]})

    # -- the three jobs ----------------------------------------------------------------------- #
    def collect(self):
        return collect_metrics(config=self.config)

    def report(self) -> dict:
        return mr.run_scheduled_reports(
            sqlite_path=self.db, telegram_groups=telegram_route.telegram_groups(use_cache=False),
            reports_config_path=self.estate.data_dir / "reports_config.json", config=self.config)

    def send(self) -> dict:
        return send_queue.send_pending_messages(sqlite_path=self.db, bot_token="t", send_threads=1)

    def cycle(self) -> list[tuple[str, str]]:
        """One round of the three jobs: the ``(level, text)`` that reached a chat in it."""
        before = len(self.sent)
        self.collect()
        self.report()
        self.send()
        return self.sent[before:]

    def _connect(self, *, host, **_kwargs):
        server_id = {"192.0.2.10": SALES, "192.0.2.20": STOCK}[host]
        self.connects.append(server_id)
        refusal = self.says.get((server_id, STATUS))
        if isinstance(refusal, Refused):
            raise refusal
        return Connection(self, server_id)

    def _telegram(self, *, method_name, payload=None, **_kwargs):
        if not self.telegram_answers:
            raise api.TelegramUnreachable("Telegram HTTP 502: Bad Gateway")
        level = {chat: name for name, chat in CHATS.items()}[str(payload["chat_id"])]
        self.sent.append((level, str(payload["text"])))
        return {"ok": True, "result": {"message_id": len(self.sent)}}

    # -- time and the store ------------------------------------------------------------------- #
    def later(self, minutes: float) -> None:
        """``minutes`` go by: everything stored so far is that much older."""
        def back(stamp):
            if not stamp:
                return stamp
            moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00")) - timedelta(minutes=minutes)
            return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        with sqlite3.connect(self.db) as conn:
            conn.create_function("back", 1, back)
            conn.execute("UPDATE metric_results SET collected_at = back(collected_at)")
            conn.execute("UPDATE report_send_state SET last_sent_at = back(last_sent_at), last_run_at = back(last_run_at)")

    def grades(self, code: str, server_id: str = SALES) -> list[str]:
        """The status of each stored row, oldest first."""
        with sqlite3.connect(self.db) as conn:
            return [row[0] for row in conn.execute(
                "SELECT status FROM metric_results WHERE server_id = ? AND metric_code = ? ORDER BY result_id",
                (server_id, code))]


@pytest.fixture
def node(estate, monkeypatch):
    monkeypatch.setattr(collector, "DEFAULT_DATA_DIR", estate.data_dir)
    monkeypatch.setattr(collector, "DEFAULT_DEFINITIONS_PATH", estate.data_dir / "metric_definitions.json")
    monkeypatch.setattr(collector, "DEFAULT_OVERRIDES_PATH", estate.data_dir / "metric_importance_overrides.json")
    # Its own default path is bound when it is defined: unset, it would read this checkout's data/.
    monkeypatch.setattr(collector, "load_max_parallel_servers", lambda: 4)
    monkeypatch.setattr(mr, "DEFAULT_DATA_DIR", estate.data_dir)
    monkeypatch.setattr(mr, "DEFAULT_METRIC_DEFINITIONS_PATH", estate.data_dir / "metric_definitions.json")
    return Node(estate, monkeypatch)


def levels(messages: list[tuple[str, str]]) -> list[str]:
    return sorted(level for level, _text in messages)


def named(messages: list[tuple[str, str]], level: str) -> str:
    return "\n".join(text for at, text in messages if at == level)


# -- there must be an alert --------------------------------------------------------------------------- #

@pytest.mark.parametrize("status,level", [("CRITICAL", "critical"), ("WARNING", "warning"), ("NO_DATA", "warning"),
                                          ("ERROR", "warning")])
def test_a_finding_reaches_the_chat_of_its_level_and_no_other(node, status, level):
    node.says[SALES, BACKUP] = reads(status, message="The newest full backup of SALESDB is 60 hours old.")
    told = node.cycle()

    assert levels(told) == [level]
    text = named(told, level)
    assert "192.0.2.10" in text and "60 hours old" in text and "192.0.2.20" not in text


def test_two_levels_in_one_pass_go_each_to_its_own_chat(node):
    node.says[SALES, BACKUP] = reads("CRITICAL", message="No full backup of SALESDB.")
    node.says[STOCK, DISK] = reads("WARNING", item="E:", message="Volume E: has 9 percent free.")
    told = node.cycle()

    assert levels(told) == ["critical", "warning"]
    assert "No full backup" in named(told, "critical") and "Volume E:" not in named(told, "critical")
    assert "Volume E:" in named(told, "warning")


def test_the_warning_report_of_a_server_takes_nothing_from_its_critical_one(node):
    """2026-08-17: a warning report marked the critical rows it did not show, and 43 blocked sessions went untold."""
    node.reports(report(WARNING_REPORT), report(CRITICAL_REPORT))
    node.says[SALES, DISK] = reads("WARNING", item="E:", message="Volume E: has 9 percent free.")
    node.says[SALES, BACKUP] = reads("CRITICAL", message="No full backup of SALESDB.")
    told = node.cycle()

    assert "Volume E:" in named(told, "warning") and "No full backup" in named(told, "critical")


def test_a_server_that_does_not_answer_is_one_critical_message_naming_it(node):
    """Its other SQL metrics are not asked, so the outage is not buried under a line for each of them."""
    node.says[SALES, STATUS] = REFUSED
    told = node.cycle()

    assert levels(told) == ["critical"]
    assert "192.0.2.10" in told[0][1] and "did not answer" in told[0][1]
    assert node.connects.count(SALES) == 1 and node.grades(BACKUP) == []


def test_a_server_that_does_not_answer_hides_no_finding_of_another(node):
    node.says[SALES, STATUS] = REFUSED
    node.says[STOCK, BACKUP] = reads("CRITICAL", message="No full backup of STOCKDB.")
    text = named(node.cycle(), "critical")

    assert "192.0.2.10" in text and "No full backup of STOCKDB" in text


def test_a_server_whose_login_nobody_configured_is_a_critical_message_and_not_a_quiet_server(node):
    node.inventory(default_credential_name="no-such-login")
    told = node.cycle()

    assert levels(told) == ["critical"]
    assert "192.0.2.10" in told[0][1] and "Credential not found" in told[0][1] and "192.0.2.20" not in told[0][1]


def test_a_value_over_the_threshold_stated_for_the_server_alerts(node):
    node.inventory({"metric_overrides": {DISK: {"critical_threshold": 10, "higher_is_worse": False}}})
    node.says[SALES, DISK] = node.says[STOCK, DISK] = reads("OK", item="E:", value="8", message="E: 8 percent free.")
    told = node.cycle()

    assert levels(told) == ["critical"]
    assert "192.0.2.10" in told[0][1] and "192.0.2.20" not in told[0][1]


def test_a_map_that_raises_a_warning_sends_it_to_the_critical_chat(node):
    node.inventory({"metric_overrides": {BACKUP: {"severity_map": {"WARNING": "CRITICAL"}}}})
    node.says[SALES, BACKUP] = reads("WARNING")

    assert levels(node.cycle()) == ["critical"]
    assert node.grades(BACKUP) == ["WARNING"]


# -- there must be none --------------------------------------------------------------------------------- #

@pytest.mark.parametrize("status", ["OK", "LOGGING"])
def test_a_reading_that_is_no_finding_sends_nothing(node, status):
    node.says[SALES, BACKUP] = reads(status)

    assert node.cycle() == []
    assert node.grades(BACKUP) == [status]


@pytest.mark.parametrize("answer,grade", [(reads("CRITICAL"), "CRITICAL"), (reads("WARNING"), "WARNING"),
                                          (BROKEN, "WARNING"), ([], "NO_DATA")],
                         ids=["critical", "warning", "failed-read", "no-rows"])
@pytest.mark.parametrize("sales", [
    {"severity_map": TO_LOGGING},
    {"metric_overrides": {BACKUP: {"severity_map": TO_LOGGING}}},
], ids=["server", "metric"])
def test_a_lowered_finding_sends_nothing_and_is_stored_at_its_grade(node, sales, answer, grade):
    """The case that failed: the map is in ``db_instances.json``, the row is graded, and nobody is told."""
    node.inventory(sales)
    node.says[SALES, BACKUP] = answer

    assert node.cycle() == []
    assert node.grades(BACKUP) == [grade]


def test_a_map_on_one_item_silences_that_item_only(node):
    node.inventory({"metric_overrides": {DISK: {"metric_item_overrides": {"E:": {"severity_map": TO_LOGGING}}}}})
    node.says[SALES, DISK] = (reads("CRITICAL", item="E:", message="E: 1 percent free.")
                               + reads("CRITICAL", item="T:", message="T: 2 percent free."))
    text = named(node.cycle(), "critical")

    assert "T: 2 percent free" in text and "E: 1 percent free" not in text


def test_a_lowered_server_that_does_not_answer_sends_nothing(node):
    node.inventory({"severity_map": TO_LOGGING})
    node.says[SALES, STATUS] = REFUSED

    assert node.cycle() == []
    assert node.grades(STATUS) == ["CRITICAL"]


def test_a_lowered_server_keeps_no_other_server_quiet(node):
    node.inventory({"severity_map": TO_LOGGING})
    node.says[SALES, BACKUP] = reads("CRITICAL")
    node.says[STOCK, BACKUP] = reads("CRITICAL")
    told = node.cycle()

    assert levels(told) == ["critical"]
    assert "192.0.2.20" in told[0][1] and "192.0.2.10" not in told[0][1]


@pytest.mark.parametrize("codes", [[BACKUP], ["*"]], ids=["this-metric", "every-metric"])
def test_a_metric_kept_out_of_the_reports_is_collected_and_sends_nothing(node, codes):
    node.inventory(report_policy={"disabled_metric_codes": codes})
    node.says[SALES, BACKUP] = reads("CRITICAL")

    assert node.cycle() == []
    assert node.grades(BACKUP) == ["CRITICAL"]


@pytest.mark.parametrize("sales", [{"enabled": False}, {"metric_overrides": {BACKUP: {"enabled": False}}}],
                         ids=["the-server", "the-metric"])
def test_what_is_switched_off_is_neither_read_nor_told(node, sales):
    node.inventory(sales)
    node.says[SALES, BACKUP] = reads("CRITICAL")

    assert node.cycle() == []
    assert (SALES, BACKUP) not in node.asked and (STOCK, BACKUP) in node.asked


def test_a_report_switched_off_sends_nothing_and_the_other_level_still_goes(node):
    node.reports(report(CRITICAL_REPORT, active=False), report(WARNING_REPORT))
    node.says[SALES, BACKUP] = reads("CRITICAL")
    node.says[STOCK, DISK] = reads("WARNING", item="E:")

    assert levels(node.cycle()) == ["warning"]


# -- from one cycle to the next -------------------------------------------------------------------------- #

def test_one_reading_is_told_once(node):
    node.says[SALES, BACKUP] = reads("CRITICAL")
    assert levels(node.cycle()) == ["critical"]

    node.later(5)                      # the report is due again; BACKUP_AGE, read hourly, is not
    assert node.cycle() == []
    assert node.grades(BACKUP) == ["CRITICAL"]


def test_a_finding_still_there_at_the_next_reading_is_told_again(node):
    node.says[SALES, BACKUP] = reads("CRITICAL")
    node.cycle()
    node.later(61)

    assert levels(node.cycle()) == ["critical"]


def test_a_finding_that_is_gone_sends_nothing_more(node):
    node.says[SALES, BACKUP] = reads("CRITICAL")
    node.cycle()
    node.later(61)
    node.says[SALES, BACKUP] = reads("OK")

    assert node.cycle() == []
    assert node.grades(BACKUP) == ["CRITICAL", "OK"]


def test_a_finding_met_inside_the_reports_interval_waits_and_is_told_when_it_is_due(node):
    node.says[SALES, BACKUP] = reads("CRITICAL")
    node.cycle()
    node.says[STOCK, STATUS] = REFUSED
    node.later(1)                      # INSTANCE_STATUS is due (30 s), the critical report is not (180 s)
    assert node.cycle() == []

    node.later(3)
    assert "192.0.2.20" in named(node.cycle(), "critical")


def test_a_reading_older_than_the_reports_window_is_not_told_as_new(node):
    node.cycle()
    node.later(61)
    node.says[SALES, BACKUP] = reads("CRITICAL")
    node.collect()
    node.later(20)                     # metric_max_age_seconds is 900
    node.report()
    node.send()

    assert node.sent == []


def test_a_map_written_between_two_cycles_silences_the_second(node):
    node.says[SALES, BACKUP] = reads("CRITICAL")
    assert levels(node.cycle()) == ["critical"]
    node.inventory({"severity_map": TO_LOGGING})
    node.later(61)

    assert node.cycle() == []


def test_a_map_taken_out_between_two_cycles_lets_the_second_alert(node):
    node.inventory({"severity_map": TO_LOGGING})
    node.says[SALES, BACKUP] = reads("CRITICAL")
    assert node.cycle() == []
    node.inventory()
    node.later(61)

    assert levels(node.cycle()) == ["critical"]


# -- when something fails ---------------------------------------------------------------------------------- #

@pytest.mark.parametrize("answer,said", [
    (BROKEN, "Invalid object name"),
    ([], "returned no rows"),
    (reads("UNKNOWN", message="The script could not read msdb."), "could not read msdb"),
    (reads("PURPLE"), "unsupported status"),
    ([{"metric_item": "SALESDB", "status": "OK"}], "missing required field"),
], ids=["the-statement-failed", "no-rows", "the-script-says-unknown", "a-status-nobody-knows", "a-row-cut-short"])
def test_a_metric_that_could_not_be_read_is_a_warning_and_never_silence(node, answer, said):
    node.says[SALES, BACKUP] = answer
    told = node.cycle()

    assert levels(told) == ["warning"]
    assert "192.0.2.10" in told[0][1] and said in told[0][1]


def test_telegram_unreachable_keeps_the_alert_and_the_next_pass_sends_it_once(node):
    node.says[SALES, BACKUP] = reads("CRITICAL")
    node.telegram_answers = False
    assert node.cycle() == []

    node.telegram_answers = True
    node.send()
    node.send()
    assert levels(node.sent) == ["critical"]


def test_no_chat_for_the_level_is_said_and_the_other_level_still_goes(node):
    node.chats({"warning": CHATS["warning"]})
    node.says[SALES, BACKUP] = reads("CRITICAL")
    node.says[STOCK, DISK] = reads("WARNING", item="E:")
    node.collect()
    answered = {entry["report_code"]: entry for entry in node.report()["reports"]}
    node.send()

    assert "not configured for level=critical" in answered[CRITICAL_REPORT]["skipped_reason"]
    assert levels(node.sent) == ["warning"]


def test_a_report_that_breaks_is_named_and_the_other_level_still_goes(node, monkeypatch):
    node.says[SALES, BACKUP] = reads("CRITICAL")
    node.says[STOCK, DISK] = reads("WARNING", item="E:")
    real = mr._format_level_report

    def breaks(**kwargs):
        if kwargs["level"] == "critical":
            raise KeyError("metric_item")
        return real(**kwargs)

    node.collect()
    with monkeypatch.context() as broken:
        broken.setattr(mr, "_format_level_report", breaks)
        assert node.report()["failed"] == [CRITICAL_REPORT]
    node.send()
    assert levels(node.sent) == ["warning"]

    node.later(4)                      # mended: the finding was not marked told by the pass that broke
    node.report()
    node.send()
    assert levels(node.sent) == ["critical", "warning"]


def test_the_store_lost_while_building_ends_the_pass_and_the_next_one_tells_it(node, monkeypatch):
    node.says[SALES, BACKUP] = reads("CRITICAL")
    node.collect()

    def lost(*_args, **_kwargs):
        raise ConnectionError("connection refused")

    with monkeypatch.context() as down:
        down.setattr(mr.DbaBrainStore, "fetch_metric_report_results", lost)
        with pytest.raises(ConnectionError):
            node.report()
    node.send()
    assert node.sent == []

    node.report()
    node.send()
    assert levels(node.sent) == ["critical"]


def test_an_inventory_that_cannot_be_read_sends_no_unlowered_alert(node):
    """Without the file nothing says which server is lowered: the report fails by name and the row waits."""
    node.inventory({"severity_map": TO_LOGGING})
    node.says[SALES, BACKUP] = node.says[STOCK, BACKUP] = reads("CRITICAL")
    node.collect()
    whole = (node.estate.data_dir / "db_instances.json").read_text(encoding="utf-8")
    (node.estate.data_dir / "db_instances.json").write_text(whole[: len(whole) // 2], encoding="utf-8")
    assert CRITICAL_REPORT in node.report()["failed"]
    node.send()
    assert node.sent == []

    (node.estate.data_dir / "db_instances.json").write_text(whole, encoding="utf-8")
    node.report()
    node.send()
    assert levels(node.sent) == ["critical"]
    assert "192.0.2.20" in node.sent[0][1] and "192.0.2.10" not in node.sent[0][1]


def test_a_report_another_pass_is_building_is_left_to_it_and_told_once(node):
    node.says[SALES, BACKUP] = reads("CRITICAL")
    node.collect()
    with FileLock(node.config.runtime_dir / "report_claims" / CRITICAL_REPORT, wait=False):
        node.report()
        node.send()
        assert node.sent == []
    node.report()
    node.report()
    node.send()

    assert levels(node.sent) == ["critical"]
