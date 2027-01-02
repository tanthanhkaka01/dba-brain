"""What a server has - its services, its open ports, who holds its highest rights, its settings - is a table, whole, on its page.

A metric that lists what exists was drawn as a chart an item, the first 24 of them: on one production SQL Server the page showed
24 of 114 services, and the print spooler, set to start with a machine that prints nothing, was among the 90 it left out. The
operator: *no alert is needed, but the server metric report must show it all*. Which metric is such a list is
``reports_config.json`` ``server_tables``, so that the next one is an entry in a file.

What must hold: no row is left out; what was not read is said to be not read, a failed collection too; a remark is advice and
grades nothing; and a table is added, changed and removed in the file alone.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.lib import server_tables as rules
from dbabrain.reports import page_texts, server_report, server_series
from dbabrain.reports.server_tables import build_tables, facts

SHIPPED = json.loads(page_texts.SHIPPED_REPORTS_CONFIG.read_text(encoding="utf-8"))
TEMPLATE = Path(server_report.__file__).resolve().parent / "templates" / "server_report.html"
NODE = shutil.which("node")
AT = "2026-12-25T03:00:00Z"


def _row(code, item, value, message="", unit="", **over):
    return {"metric_code": code, "metric_item": item, "metric_value": value, "metric_unit": unit, "status": "LOGGING", "message": message,
            "collected_at": AT, **over}


def _service(name, display, start="Auto", mb="10"):
    return _row("OS_SERVICE_INVENTORY", name, mb, f"display_name={display}, state=Running, start_mode={start}, pid=7, cpu_percent=0.5, memory_mb={mb}, processes=1", "MB")


def _port(proto, port, scope="any", program="sqlservr", **over):
    return _row("SECURITY_HOST_LISTENERS", f"listen:{proto}:{port}", scope,
                f"protocol={proto}, port={port}, scope={scope}, program={program}, addresses=0.0.0.0 ::", "listener", **over)


def _table(key, rows, changes=(), tables=None):
    return next((one for one in build_tables(list(rows), list(changes), tables or SHIPPED["server_tables"]) if one["key"] == key), None)


def _column(table, label):
    [field] = [column["field"] for column in table["columns"] if column["label"] == label]
    return [row["cells"][field] for row in table["rows"]]


# -- nothing is left out ------------------------------------------------------------------------------------------- #
def test_every_service_is_a_row_however_many_there_are():
    table = _table("services", [_service(f"svc{n}", f"Service {n}") for n in range(300)] + [_row("OS_SERVICE_INVENTORY", "services", "300", "running=300", "services")])
    assert len(table["rows"]) == 300 and "svc299" in _column(table, "Service")
    assert table["summary"] == "running=300", "the row that counts the others is no service"


def test_a_service_with_a_remark_stands_first_and_the_others_by_name():
    table = _table("services", [_service("svc10", "Ten"), _service("Spooler", "Print Spooler"), _service("svc9", "Nine")])
    assert _column(table, "Service") == ["Spooler", "svc9", "svc10"]
    assert "Disabled" in table["rows"][0]["remark"] and table["remarked"] == 1 and table["rows"][1]["remark"] == ""


def test_the_metrics_of_a_table_are_no_more_status_chips_nor_counted_as_left_out():
    static = {"code": "SQL_CONFIGURATION", "label": "x", "item": "xp_cmdshell", "static": True, "status": "OK", "last": 1, "lastText": "1", "lastAt": 1, "points": [], "unit": "",
              "numeric": True, "message": "", "tier": "detail"}
    payload = server_report.build_payload([static], [{"code": "OS_SERVICE_INVENTORY", "dropped": 90}, {"code": "OS_NETWORK", "dropped": 1}],
                                          table_rows=[_service("Spooler", "Print Spooler")])
    assert payload["cards"] == [] and [one["code"] for one in payload["omitted"]] == ["OS_NETWORK"]
    assert [table["key"] for table in payload["tables"]] == ["services"]


# -- what a row says ------------------------------------------------------------------------------------------------- #
def test_a_fact_of_a_message_may_hold_a_comma_and_an_equals_sign():
    assert facts("display_name=Agent, x64 (a=b), start_mode=Auto") == {"display_name": "Agent, x64 (a=b)", "start_mode": "Auto"}
    assert facts("kind=role | right=DBA WITH ADMIN OPTION | note=") == {"kind": "role", "right": "DBA WITH ADMIN OPTION", "note": ""}
    assert facts("Allow the use of xp_cmdshell") == {}


def test_ports_are_in_the_order_of_their_numbers_and_an_empty_column_is_not_drawn():
    table = _table("ports", [_port("tcp", 5985), _port("tcp", 135), _port("udp", 53), _port("tcp", 1433)])
    assert _column(table, "Port") == [135.0, 1433.0, 5985.0, 53.0]
    assert "Port in the container" not in [column["label"] for column in table["columns"]]


def _published(port, container, inner):
    return _row("SECURITY_HOST_LISTENERS", f"published:tcp:{port}", f"any, {container}",
                f"protocol=tcp, port={port}, scope=any, program=container {container}, container_port={inner}", "listener")


def test_a_port_docker_publishes_is_one_row_that_names_its_container():
    table = _table("ports", [_port("tcp", "8080", program="not read"), _port("tcp", "22", program="sshd"), _published("8080", "proxy", "80")])
    assert _column(table, "Port") == [22, 8080] and _column(table, "Program") == ["sshd", "container proxy"]
    assert _column(table, "Port in the container") == ["", "80"] and _column(table, "Addresses") == ["0.0.0.0 ::", "0.0.0.0 ::"]


def test_the_same_number_of_another_protocol_is_another_port():
    table = _table("ports", [_port("udp", "8080", program="not read"), _published("8080", "proxy", "80")])
    assert sorted(_column(table, "Protocol")) == ["tcp", "udp"]


def test_a_container_that_does_not_stay_up_stands_first_and_no_limit_is_a_word():
    def container(name, state, health="none stated", limit="none"):
        return _row("OS_CONTAINER_INVENTORY", f"container:{name}", state, f"name={name}, image=busybox, health={health}, started=2026-12-26T06:59:27Z, "
                    f"restarts=0, when_it_stops=always, memory_limit_mb={limit}, ports=8080->80/tcp", "container")

    table = _table("containers", [container("app", "running"), container("job", "restarting"), container("web", "running", "unhealthy", "512")])
    assert _column(table, "Container") == ["job", "web", "app"] and [bool(row["remark"]) for row in table["rows"]] == [True, True, False]
    assert _column(table, "Memory limit, MB") == ["none", 512, "none"]


def test_a_domain_administrator_signed_in_stands_first_whatever_the_account_is_called():
    def session(account, power, idle, left):
        return _row("SECURITY_HOST_SESSIONS", f"session:{account}#2026-11-04T02:11:40Z", idle, f"kind=desktop session | account={account} | power={power} | state=disconnected | "
                    f"left_for={left} | signed_in=2026-11-04T02:11:40Z | last_touched=2026-12-26T03:51:36Z | from=192.0.2.7 | at=no window | programs=ssms.exe | detail=-", "seconds idle")

    table = _table("sessions", [session("CORP\\anna", "ordinary", "60", "0 h 1 min"), session("DB01\\Administrator", "administrator of this host", "9", "49 d 20 h"),
                                session("CORP\\svc_erp", "domain admin", "269691", "3 d 2 h")])
    assert _column(table, "Account")[0] == "CORP\\svc_erp" and [bool(row["remark"]) for row in table["rows"]] == [True, False, False]
    assert _column(table, "Untouched for")[0] == "3 d 2 h" and _column(table, "Programs in it")[0] == "ssms.exe"


def test_a_password_that_lies_on_the_host_says_what_to_do_with_it():
    def kept(item, value, facts):
        return _row("SECURITY_HOST_CREDENTIALS", item, value, facts, "account")

    table = _table("credentials", [
        kept("service:Backup", "CORP\\anna", "kind=service | what=Backup | account=CORP\\anna | power=ordinary | kept=on the disk (LSA secret) | state=Running | detail=-"),
        kept("service:MSSQLSERVER", "CORP\\svc_erp", "kind=service | what=MSSQLSERVER | account=CORP\\svc_erp | power=domain admin | kept=on the disk (LSA secret) | state=Running | detail=-"),
        kept("autologon", "DB01\\kiosk", "kind=automatic sign-in | what=at the start of Windows | account=DB01\\kiosk | power=ordinary | kept=in clear in the registry | state=on | detail=-"),
        kept("guard:LSA protection", "off", "kind=guard | what=LSA protection | state=off | detail=-")])
    remarks = dict(zip(_column(table, "What"), [bool(row["remark"]) for row in table["rows"]]))
    assert remarks == {"MSSQLSERVER": True, "at the start of Windows": True, "Backup": False, "LSA protection": False}


def test_a_guard_that_stands_is_never_told_to_be_mended():
    """2026-12-29, on the first real page: 'not kept' holds the word 'kept', so a host that keeps no password in clear was told to stop keeping them. The words
    of both states are read from the collector itself: a state that is right must not hold the word its remark looks for."""
    source = (Path(__file__).resolve().parents[2] / "dbabrain/metrics/collectors/os/windows/037_security_host_credentials.ps1").read_text(encoding="utf-8")
    states = {what: words for what, *words in re.findall(r"Add-Guard '([^']+)' \$\(if \([^)]*\) \{ '([^']+)' \} else \{ '([^']+)' \}\)", source)}
    assert {"passwords in clear in memory", "local accounts over the network"} <= set(states)

    def remark(what, state):
        row = _row("SECURITY_HOST_CREDENTIALS", f"guard:{what}", state, f"kind=guard | what={what} | state={state} | detail=-", "guard")
        return bool(_table("credentials", [row])["rows"][0]["remark"])

    for what in ("passwords in clear in memory", "local accounts over the network"):
        assert [remark(what, state) for state in states[what]] == [True, False], what


def test_a_finding_that_stands_and_one_dealt_with_today_say_what_to_do_and_an_old_one_does_not():
    def found(name, became, stands, status, there="no"):
        return _row("SECURITY_HOST_THREATS", f"threat:{name}#2026-12-29T07:03:10Z", became, f"kind=finding | what={name} | became={became} | stands={stands} | found=2026-12-29T07:03:10Z | "
                    f"where=C:\\Users\\anna\\Downloads\\x.rar | still_there={there} | by=Unknown | account=CORP\\anna | ran=not known | severity=severe | read_from=Microsoft Defender | detail=-",
                    "threat", status=status)

    table = _table("threats", [found("Old", "removed", "no", "LOGGING"), found("Dealt", "quarantined", "no", "WARNING"),
                               found("Standing", "state 7, the file is still there", "yes", "ERROR", "yes"),
                               _row("SECURITY_HOST_THREATS", "scanner:ekrn", "not read", "what ekrn (running) found is not read here: ask its own console", "unreadable"),
                               _row("SECURITY_HOST_THREATS", "threats", "3", "still_standing=1 | read_from=Microsoft Defender", "summary")])
    remarks = {row["cells"]["what"]: row["remark"] for row in table["rows"]}

    assert list(remarks) == ["Dealt", "Standing", "Old"], "those with something to do stand first"
    assert "still on this host" in remarks["Standing"] and "dealt with" in remarks["Dealt"] and remarks["Old"] == ""
    assert table["notRead"] == [{"section": "scanner:ekrn", "why": "what ekrn (running) found is not read here: ask its own console"}], "another product's findings are not none"


def test_a_call_to_a_watched_address_stands_first_among_the_calls():
    def call(item, facts, status="LOGGING"):
        return _row("SECURITY_HOST_CONNECTIONS", item, "1", facts, "connections", status=status)

    table = _table("connections", [
        call("public:chrome:198.51.100.9:443", "kind=public | program=chrome | to=198.51.100.9 | port=443 | connections=1 | hosts=1 | watched=no | detail=-"),
        call("private:sqlservr:1433", "kind=private | program=sqlservr | to=10.0.0.5 10.0.0.6 | port=1433 | connections=4 | hosts=2 | watched=no | detail=-"),
        call("public:RuntimeBroker:203.0.113.57:9090", "kind=public | program=RuntimeBroker | to=203.0.113.57 | port=9090 | connections=2 | hosts=1 | watched=203.0.113.57 | detail=-", "WARNING"),
        _row("SECURITY_HOST_CONNECTIONS", "connections", "7", "opened=7 | taken=40 | watched=203.0.113.0/24", "summary")])

    assert _column(table, "Program") == ["RuntimeBroker", "sqlservr", "chrome"] and [bool(row["remark"]) for row in table["rows"]] == [True, False, False]
    assert _column(table, "Addresses")[1] == "10.0.0.5 10.0.0.6" and table["summary"] == "opened=7 | taken=40 | watched=203.0.113.0/24"


def test_what_starts_for_the_machine_and_somebody_else_can_replace_stands_first_with_what_came_under_it():
    def entry(item, kind, program, facts, status="LOGGING"):
        return _row("SECURITY_HOST_AUTOSTART", item, program, f"kind={kind} | what={item.split(':', 1)[1]} | program={program} | {facts} | more_files=0 | detail=-", "autostart", status=status)

    change = _row("SECURITY_HOST_AUTOSTART_CHANGE", "change:added:service:ganam", "C:\\Windows\\System32\\cmd.exe", "added: service:ganam (C:\\Windows\\System32\\cmd.exe) | between the read of a and the read of b",
                  "change")
    table = _table("autostart", [
        entry("service:MSSQLSERVER", "service", "C:\\Program Files\\SQL\\sqlservr.exe", "through=- | account=CORP\\svc_sql | starts=with Windows | for=the whole machine | is_there=yes | holder= | owner="),
        entry("service:ganam", "service", "C:\\Windows\\System32\\cmd.exe > C:\\Users\\anna\\bauk\\soilure.exe",
              "through=cmd | account=LocalSystem | starts=with Windows | for=the whole machine | is_there=yes | holder= | owner=CORP\\anna", "WARNING"),
        entry("run:machine:Old", "run key", "C:\\Tools\\gone.exe", "through=- | account= | starts=at a sign-in | for=the whole machine, as whoever signs in | is_there=no | holder= | owner="),
        entry("service:(in the Windows folder)", "service", "61 entries, 8eab97f0", "through=- | account= | starts=- | for=- | is_there=yes | holder= | owner="),
        _row("SECURITY_HOST_AUTOSTART", "sections", "service|task|run|startup|logon", "the sections this read is made of", "summary"),
        _row("SECURITY_HOST_AUTOSTART", "startup", "unreadable", "the Startup folder of CORP\\anna is closed to dbabrain", "unreadable")], [change])
    remarks = dict(zip(_column(table, "Entry"), [row["remark"] for row in table["rows"]]))

    assert list(remarks)[:2] == ["machine:Old", "ganam"] and "(in the Windows folder)" in remarks, "the row of Windows' own folder is a row too"
    assert "no administrator" in remarks["ganam"] and "not there" in remarks["machine:Old"] and remarks["MSSQLSERVER"] == ""
    assert _column(table, "Carried by")[1] == "cmd" and _column(table, "In the profile of")[1] == "CORP\\anna"
    assert [one["item"] for one in table["changes"]] == ["service:ganam"] and table["notRead"][0]["section"] == "startup"


def _of_the_list(*alerts):
    """One server's series of a metric that is a list, as the store gives them: its aggregate, and ``alerts`` ``(item, [(hour, status)])``."""
    def one(item, unit, samples):
        epochs = [[1798578000 + 3600 * hour, "C:\\x.exe" if unit != "summary" else "9", status] for hour, status in samples]
        return {"metric_code": "SECURITY_HOST_AUTOSTART", "metric_item": item, "last_at": f"2026-12-29T{21 + samples[-1][0]}:00:00Z", "samples": json.dumps(epochs),
                "metric_unit": unit, "message": "said", "error_type": None}
    return [one("autostart", "summary", [(hour, "LOGGING") for hour in range(3)])] + [one(item, "autostart", samples) for item, samples in alerts]


def test_an_alert_of_a_list_is_a_problem_of_the_server_from_its_first_read_and_no_chart():
    """The fleet page counted such alerts and sent the reader to the server's own page, whose problem list had none of them."""
    stored = _of_the_list(("service:open", [(2, "WARNING")]), ("service:mended", [(0, "WARNING"), (1, "WARNING")]))
    series, _ = server_series.load_server_series(server_series.open_series(stored), days=7)
    page = server_report.build_payload(series, [], now=1798578000 + 3 * 3600)

    [problem] = [one for one in page["problems"] if one["code"] == "SECURITY_HOST_AUTOSTART"]
    assert [row["item"] for row in problem["items"]] == ["service:open"] and problem["severity"] == "WARNING", "one that is over is no problem"
    assert page["health"]["warning"] == 1 and page["health"]["status"] == "WARNING"
    assert "service:open" not in json.dumps([page["series"], page["cards"]]), "its place is the list's own table"


@pytest.mark.skipif(not NODE, reason="a JavaScript engine runs the page's function")
def test_a_remark_is_a_row_as_wide_as_the_table(tmp_path):
    """In the first column of twelve it was three letters wide, and one entry was a screen high."""
    text = TEMPLATE.read_text(encoding="utf-8")
    start = text.index("const tableCell = ")
    script = tmp_path / "rows.js"
    script.write_text("const esc = s => String(s);\n" + text[start:text.index("function serverTablesBlock", start)]
                      + "\nconst t = {columns: [{field: 'a', label: 'A'}, {field: 'b', label: 'B'}, {field: 'n', label: 'N', number: true}]};"
                        "\nconsole.log(serverTableRows(t, [{cells: {a: 'x', b: 'y', n: 1}, remark: 'do this'}, {cells: {a: 'z', b: '', n: 2}, remark: ''}]));", encoding="utf-8")
    drawn = subprocess.run([NODE, str(script)], capture_output=True, text=True, timeout=60, check=True).stdout

    alike = script.read_text(encoding="utf-8").replace("remark: ''}]", "remark: 'do this'}]")
    (tmp_path / "alike.js").write_text(alike, encoding="utf-8")
    once = subprocess.run([NODE, str(tmp_path / "alike.js")], capture_output=True, text=True, timeout=60, check=True).stdout
    assert once.count("do this") == 1 and "The 2 rows above: do this" in once, "eleven doors with one advice were eleven times the same two lines"

    assert drawn.count("<tr") == 3 and '<td class="st-remark" colspan="3">do this</td>' in drawn
    assert ">x</td>" in drawn, "the first cell holds its own value alone"


def test_what_is_left_open_on_a_guarded_server_has_an_advice_too():
    """Looked at one by one, a live server's page listed five things somebody should act on and advised on none of them."""
    agent = _table("services", [_service("A1Agent", "Action1 Agent"), _service("W32Time", "Windows Time")])
    assert [bool(row["remark"]) for row in agent["rows"]] == [True, False] and "Remote management" in agent["rows"][0]["remark"]
    quiet = _table("logons", [_row("SECURITY_HOST_LOGONS", "audit:logon", "off", "kind=audit policy | detail=failed logons are written down nowhere", "setting"),
                              _row("SECURITY_HOST_LOGONS", "source", "unreadable", "none can be counted", "unreadable")])
    assert "Audit Logon, Failure" in quiet["rows"][0]["remark"] and quiet["notRead"], "said as unread, and what to do about it"
    guards = _table("instance_defences", [
        _row("SECURITY_INSTANCE_DEFENCES", "door:a", "everybody as user_link", "kind=door out | what=linked server a | state=everybody as user_link | detail=a"),
        _row("SECURITY_INSTANCE_DEFENCES", "door:b", "only those mapped", "kind=door out | what=linked server b | state=only those mapped | detail=b"),
        _row("SECURITY_INSTANCE_DEFENCES", "network:forced encryption", "off", "kind=network | what=encryption of every connection | state=off | detail=off")])
    assert {row["cells"]["what"]: bool(row["remark"]) for row in guards["rows"]} == {"linked server a": True, "linked server b": False, "encryption of every connection": True}


def test_a_remark_on_a_port_is_for_the_one_the_network_can_reach():
    table = _table("ports", [_port("tcp", 5900, scope="loopback"), _port("tcp", 23), _port("udp", 23)])
    assert [bool(row["remark"]) for row in table["rows"]] == [True, False, False] and table["rows"][0]["cells"]["port"] == 23.0


def test_a_setting_has_a_remark_only_at_the_value_it_is_about():
    on, off = (_table("instance_settings", [_row("SQL_CONFIGURATION", "xp_cmdshell", value, "Enable or disable command shell")]) for value in ("1", "0"))
    assert on["rows"][0]["remark"] and not off["rows"][0]["remark"]


def test_a_port_says_who_the_firewall_lets_in_beside_where_it_listens():
    table = _table("ports", [_row("SECURITY_HOST_LISTENERS", f"listen:tcp:{port}", "any", f"protocol=tcp, port={port}, scope=any, let_in={said}, program=x")
                             for port, said in (("1433", "from 192.0.2.0/24"), ("3389", "nobody: no rule"))])
    assert _column(table, "Firewall lets in") == ["from 192.0.2.0/24", "nobody: no rule"]


def test_the_accounts_of_a_host_are_one_table_for_windows_and_linux_and_the_administrator_switched_off_stands_first():
    def account(name, value, **said):
        return _row("SECURITY_HOST_ADMINS", f"account:{name}", value, ", ".join(f"{k}={v}" for k, v in {"account": name, **said}.items()), "account")
    windows = _table("accounts", [
        account("app", "enabled", switched_on="yes", administrator="no", password_days="1800", last_sign_in="2026-12-29", built_in_administrator="no"),
        account("gone", "disabled", switched_on="no", administrator="yes", password_days="90", last_sign_in="2024-01-02", built_in_administrator="no"),
        account("Administrator", "disabled", switched_on="no", administrator="yes", password_days="9", last_sign_in="never", built_in_administrator="yes"),
        _row("SECURITY_HOST_ADMINS", "group:Administrators:gone", "User", "account=gone", "account"),
        _row("SECURITY_HOST_ADMINS", "sections", "group|account", "what this read is made of", "summary")])
    assert _column(windows, "Account") == ["gone", "Administrator", "app"] and _column(windows, "Password, days old")[-1] == 1800
    assert windows["remarked"] == 1, "Windows' own Administrator cannot be taken out of its group"
    assert windows["summary"] == "", "what the comparison needs to know says nothing to a reader"
    linux = _table("accounts", [account("dev", "/bin/bash", uid="1000", shell="/bin/bash", password="set", password_days="142")])
    assert [column["label"] for column in linux["columns"]] == ["Account", "Shell", "Password", "Password, days old"], "each system's own columns alone"


def test_a_right_on_a_database_is_a_table_of_its_own_and_a_server_without_one_has_no_such_table():
    login = _row("DATABASE_USER_PERMISSIONS", "app@cluster", "ROLE", "name=app, disabled=no", "login")
    grant = _row("DATABASE_USER_PERMISSIONS", "app_db\\PUBLIC", "DB_GRANT", "database=app_db, grantee=PUBLIC, priv=CONNECT,TEMPORARY", "grant")
    table = _table("database_grants", [login, grant])
    assert [list(one["cells"].values()) for one in table["rows"]] == [["app_db", "PUBLIC", "CONNECT,TEMPORARY"]]
    assert _table("database_grants", [login]) is None


def test_a_rule_that_asks_for_no_encryption_has_an_advice_and_none_where_the_server_offers_none():
    def rule(what, encryption):
        return _row("SECURITY_INSTANCE_DEFENCES", f"rule:{what}", "scram-sha-256", f"kind=who may log on | what={what} | state=scram-sha-256 | encryption={encryption} | detail=line 1")
    ssl_off = _row("SECURITY_INSTANCE_DEFENCES", "setting:ssl", "off", "kind=setting | what=ssl | state=off | detail=x")
    table = _table("instance_defences", [rule("host", "not asked for"), rule("hostssl", "required")])
    assert [bool(one["remark"]) for one in table["rows"]] == [True, False] and "Encrypt the clients first" in table["rows"][0]["remark"]
    table = _table("instance_defences", [rule("host", "the server offers none"), ssl_off])
    assert [one["remark"][:35] for one in table["rows"] if one["remark"]] == ["The server offers no encryption at "], "that first"


def test_the_owner_rows_kept_for_the_comparison_are_not_ports():
    table = _table("ports", [_port("tcp", 1433), _row("SECURITY_HOST_LISTENERS", "owner:tcp:1433", "sqlservr", "", "owner")])
    assert len(table["rows"]) == 1


# -- what was not read ----------------------------------------------------------------------------------------------- #
def test_a_section_that_was_not_read_is_said_beside_the_rows_that_were():
    table = _table("ports", [_port("tcp", 22), _row("SECURITY_HOST_LISTENERS", "owner", "unreadable", "it takes root", "unreadable")])
    assert table["notRead"] == [{"section": "owner", "why": "it takes root"}] and len(table["rows"]) == 1


def test_a_collection_that_failed_is_a_table_that_says_why():
    table = _table("highest_rights", [_row("SECURITY_PRIVILEGED_ACCESS", "", "", "Connection failed: refused")])
    assert table["failed"] == ["Connection failed: refused"] and table["rows"] == []


def test_a_server_without_the_metric_has_no_table():
    assert build_tables([], [], SHIPPED["server_tables"]) == []


# -- what changed ---------------------------------------------------------------------------------------------------- #
def _change(item, message, at=AT, code="SECURITY_HOST_LISTENERS_CHANGE"):
    return _row(code, item, "any", message + " | between the read of a and the read of b, source_metric=X", "change", collected_at=at)


def test_the_changes_of_the_span_stand_under_the_table_newest_first():
    changes = [_change("change:added:listen:tcp:4444", "added: listen:tcp:4444 (any)", "2026-12-24T01:00:00Z"),
               _change("change:changed:owner:tcp:80", "changed: owner:tcp:80: httpd -> nginx"),
               _change("change:added:owner:tcp:4444", "added: owner:tcp:4444 (nc)", "2026-12-24T01:00:00Z"),
               _row("SECURITY_HOST_LISTENERS_CHANGE", "changes", None, "1 change(s) reported", "summary")]
    told = _table("ports", [_port("tcp", 1433)], changes)["changes"]
    assert [one["said"] for one in told] == ["owner:tcp:80: httpd -> nginx", "listen:tcp:4444 (any)"], "a new port is told once, its new holder is"


def test_the_changes_of_another_table_are_not_this_ones():
    other = _change("change:added:server_role:sysadmin:x", "added: x", code="SECURITY_PRIVILEGED_ACCESS_CHANGE")
    assert _table("ports", [_port("tcp", 1433)], [other])["changes"] == []


# -- the file decides ------------------------------------------------------------------------------------------------ #
def test_a_table_is_added_in_the_file_alone():
    mine = [{"key": "mine", "title": "Mine", "metrics": ["MY_LIST"], "columns": [{"field": "item", "label": "What"}, {"field": "size", "label": "Size", "number": True}]}]
    table = _table("mine", [_row("MY_LIST", "a", "1", "size=12")], tables=mine)
    assert table["rows"] == [{"cells": {"item": "a", "size": 12.0}, "remark": ""}] and table["title"] == "Mine"


@pytest.mark.parametrize("change, said", [
    (lambda t: t.pop("columns"), "states no columns"), (lambda t: t.update(colums=[]), "colums is not a field"),
    (lambda t: t["columns"].append({"field": "x"}), "states no label"), (lambda t: t["remarks"].append({"when": {}, "text": "x"}), "must name at least one field"),
    (lambda t: t["remarks"].append({"when": {"item": "Spooler"}, "text": "x"}), "each with a list of texts"), (lambda t: t.update(metrics=[]), "metrics must be a list")])
def test_a_table_said_wrongly_is_refused_by_name(change, said):
    document = copy.deepcopy(SHIPPED)
    change(next(table for table in document["server_tables"] if table["key"] == "services"))
    with pytest.raises(ValueError, match=re.escape(said)):
        rules.stated_server_tables(document)


def test_a_table_stated_twice_and_a_file_that_states_none_are_refused_and_an_empty_list_is_not():
    with pytest.raises(ValueError, match="stated twice"):
        rules.stated_server_tables({"server_tables": SHIPPED["server_tables"][:1] * 2})
    with pytest.raises(ValueError, match="upgrade-config"):
        rules.stated_server_tables({})
    assert rules.stated_server_tables({"server_tables": []}) == []


def test_upgrade_config_writes_the_shipped_tables_once_and_leaves_a_nodes_own():
    document = {}
    assert len(rules.state_server_tables(document, SHIPPED)) == 1 and document["server_tables"] == SHIPPED["server_tables"]
    assert rules.state_server_tables(document, SHIPPED) == []
    own = {"server_tables": []}
    assert rules.state_server_tables(own, SHIPPED) == [] and own["server_tables"] == []


def test_every_metric_and_change_a_shipped_table_names_is_in_the_catalogue():
    catalogue = Path(server_report.__file__).resolve().parents[1] / "metrics" / "catalogue" / "metric_definitions.json"
    known = {metric["metric_code"] for metric in json.loads(catalogue.read_text(encoding="utf-8"))["metrics"]}
    assert set(rules.listed_codes(SHIPPED["server_tables"]) + rules.change_codes(SHIPPED["server_tables"])) <= known


def _part(item, mb, rank, more=""):
    return _row("PERFORMANCE_MEMORY_PARTS", item, str(mb), f"started=2026-11-01 08:00:00, up_seconds=4924800, rank={rank}, share_pct=1.0{more}", "MB")


def test_the_memory_of_an_instance_stands_by_size_with_what_it_grew():
    """2.11.0.5: 38 GB of 64 were held by one object of the optimizer, and the page said how large the pool was."""
    rows = [_part("data pages", 24700, 2, ", last_day_mb=-680.0"), _part("CACHESTORE_SQLCP", 1140.5, 10, ", last_day_mb=new"),
            _part("MEMORYCLERK_SQLOPTIMIZER", 38760, 1, ", holds=compiling statements, a_day_mb=680.0, last_day_mb=680.0, detail=MEMOBJ_INDEXSTATSMGR 38700 MB"),
            _row("PERFORMANCE_MEMORY_PARTS", "memory", "65536.0", "total_server_memory_mb=65536", "summary")]
    table = _table("memory", rows)
    assert _column(table, "Part") == ["MEMORYCLERK_SQLOPTIMIZER", "data pages", "CACHESTORE_SQLCP"]
    assert _column(table, "Now, MB") == [38760.0, 24700.0, 1140.5]
    assert _column(table, "Last 24 h, MB") == [680.0, -680.0, "new"]
    assert _column(table, "MB a day") == [680.0, "", ""]
    assert _column(table, "Largest in it")[0] == "MEMOBJ_INDEXSTATSMGR 38700 MB" and table["summary"] == "total_server_memory_mb=65536"


def test_a_server_whose_processes_could_not_be_read_says_so_beside_its_shared_memory():
    rows = [_part("shared: Buffer Blocks", 8192, 1), _row("PERFORMANCE_MEMORY_PARTS", "processes", None, "the login may not read /proc", "unreadable")]
    table = _table("memory", rows)
    assert len(table["rows"]) == 1 and table["notRead"] == [{"section": "processes", "why": "the login may not read /proc"}]


# -- the page ---------------------------------------------------------------------------------------------------------- #
PAGE = """
const esc = s => String(s ?? "").replace(/</g, "&lt;"), when = s => s;
%(source)s
const cells = {}, act = () => { const on = {}; return {on, value: "", addEventListener: (kind, does) => { on[kind] = does; }, setAttribute(k, v) { this[k] = v; }}; };
const html = serverTablesBlock(%(tables)s, %(stands)s);
const find = act(), heads = [...html.matchAll(/data-st-sort="(\\d+)"/g)].map(act);
const document = {querySelector: () => html.includes("data-st-find") ? find : null, querySelectorAll: () => heads, getElementById: id => (cells[id] ??= {})};
bindServerTables();
const shown = () => [...(cells["st-rows-0"] || {innerHTML: ""}).innerHTML.matchAll(/<tr><td[^>]*>([^<]*)/g)].map(m => m[1]);
const out = [];
%(steps)s
process.stdout.write(JSON.stringify({html, out, count: (cells["st-count-0"] || {}).textContent}));
"""


def _page(tables, steps="", stands="()=>true"):
    text = TEMPLATE.read_text(encoding="utf-8")
    block = text[text.index("let SERVER_TABLES = [];"):text.index("/* ---------- Capacity forecast")]
    done = subprocess.run([NODE, "-"], input=PAGE % {"source": block, "tables": json.dumps(tables), "steps": steps, "stands": stands}, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


needs_node = pytest.mark.skipif(not NODE, reason="the table is drawn by JavaScript")


@needs_node
def test_the_page_draws_every_row_its_remark_and_what_was_not_read():
    rows = [_service("Spooler", "Print Spooler"), _service("W32Time", "Windows Time"), _row("OS_SERVICE_INVENTORY", "x", "", "no right", "unreadable")]
    html = _page([_table("services", rows)])["html"]
    assert "2 row(s) · 1 with a remark · not all read" in html and "PrintNightmare" in html and "not read: no right" in html and 'id="table-services"' in html


@needs_node
def test_a_word_finds_a_row_by_any_of_its_cells_and_a_heading_sorts_by_size():
    tables = [_table("services", [_service("a", "Alpha", mb="5"), _service("b", "Beta", mb="1200"), _service("c", "Gamma", mb="30")])]
    seen = _page(tables, 'heads[3].on.click(); out.push(shown()); heads[3].on.click(); out.push(shown()); find.value = "GAM"; find.on.input(); out.push(shown());')
    assert seen["out"] == [["a", "c", "b"], ["b", "c", "a"], ["c"]] and seen["count"] == 1


@needs_node
def test_a_name_from_the_host_is_text_on_the_page():
    assert "<script>" not in _page([_table("services", [_service("<script>x", "<script>y")])])["html"]


def test_the_page_draws_the_tables_and_wakes_them():
    text = TEMPLATE.read_text(encoding="utf-8")
    assert re.search(r"^\s*bindServerTables\(\);", text, re.MULTILINE)
    assert "+ serverTablesBlock(d.tables, t=>t.under === code)" in text, "under any block a table may state"
    assert "tables: () => serverTablesBlock(d.tables, t=>!t.under)" in text, "and the others where they stood"


def test_the_table_of_the_memory_states_where_it_stands_and_the_page_knows_none_by_its_name():
    """It stood four fifths down the page, and was moved by its key in the page's script until the operator's word:
    no exceptions."""
    stated = {table["key"]: table.get("under") for table in SHIPPED["server_tables"]}
    assert stated["memory"] == "memory" and [key for key, under in stated.items() if under] == ["memory"]
    text = TEMPLATE.read_text(encoding="utf-8")
    assert not [key for key in stated if f'"{key}"' in text.replace('t.under === "memory"', "")]


def test_a_table_under_a_section_the_page_does_not_have_is_refused():
    table = {"key": "x", "title": "X", "metrics": ["M"], "columns": [{"field": "item", "label": "I"}], "under": "memmory"}
    with pytest.raises(ValueError, match=r"server_tables\[0\].under must be a section of the server page: collection, verdict"):
        rules.stated_server_tables({"server_tables": [table]})


@needs_node
def test_each_table_is_drawn_once_under_its_section_or_with_the_others():
    tables = [_table("memory", [_part("data pages", 24700, 1)]), _table("services", [_service("a", "Alpha")])]
    under = _page(tables, stands="t=>t.under === 'memory'")["html"]
    others = _page(tables, stands="t=>!t.under")["html"]
    assert 'id="table-memory"' in under and 'id="table-services"' not in under
    assert 'id="table-services"' in others and 'id="table-memory"' not in others
    assert 'data-st-find="1"' in others, "a table keeps its number, by which its search box finds its rows"


@needs_node
def test_a_link_to_a_table_opens_the_fold_it_is_in():
    """The Memory section named the table by a link, and the link led to a closed line 32,000 pixels down."""
    text = TEMPLATE.read_text(encoding="utf-8")
    block = text[text.index("let ASKED_BLOCK = "):text.index("/* Restores (0.39.0)")]
    script = """
const outer = {tagName: "DETAILS", open: false}, inner = {tagName: "DETAILS", open: false, parentElement: {tagName: "DIV", parentElement: outer}, scrollIntoView(){ this.seen = true; }};
let clicked;
const location = {hash: "#table-memory"}, document = {getElementById: id => id === "table-memory" ? inner : null, addEventListener: (kind, does) => { clicked = does; }};
%s
const click = href => { const ev = {defaultPrevented: false, target: {closest: () => ({getAttribute: () => href})}, preventDefault(){ this.kept = true; }}; clicked(ev); return ev.kept === true; };
const went = click("#table-memory"), other = click("#nothing-here"), asked = ASKED_BLOCK;
process.stdout.write(JSON.stringify({outer: outer.open, inner: inner.open, seen: inner.seen, went, other, asked}));
""" % block
    done = subprocess.run([NODE, "-"], input=script, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"outer": True, "inner": True, "seen": True, "went": True, "other": False, "asked": "table-memory"}
    assert "if (ASKED_BLOCK){ openBlock(ASKED_BLOCK); ASKED_BLOCK = \"\"; }" in text, "the address's own block, once the server is drawn"
