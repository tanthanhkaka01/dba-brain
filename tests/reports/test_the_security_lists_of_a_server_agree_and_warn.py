"""What a server's page says of its security agrees from list to list, and nothing dangerous stands on it without a word.

The operator, 2026-12-31: *use cases and test cases that hold the security part tight: port, process, firewall, defender ...*.
The rows are those the collectors write, put through the shipped tables of ``reports_config.json`` as a build puts them, for a
server that is shut and guarded and for one that is open in every way. ``security_rules`` holds one list to another: the ports
to the firewall, what listens to what runs, the antivirus to what it found, the administrators of one list to those of the
other. Each pair is then made to contradict itself, which has to be told; and each danger, one by one, has to get its remark.

``tests_estate`` runs the same rules on real servers, and knocks on their doors.
"""

from __future__ import annotations

import copy
import json

import pytest
import security_rules as rules

from dbabrain.reports import page_texts
from dbabrain.reports.server_tables import build_tables

TABLES = json.loads(page_texts.SHIPPED_REPORTS_CONFIG.read_text(encoding="utf-8"))["server_tables"]
AT = "2026-12-31T03:00:00Z"
OFF = "every address: the firewall is off"


def _row(code: str, item: str, value: object, said: str = "", unit: str = "", status: str = "LOGGING") -> dict:
    return {"metric_code": code, "metric_item": item, "metric_value": str(value), "metric_unit": unit, "status": status, "message": said, "collected_at": AT}


def _said(**facts) -> str:
    return " | ".join(f"{name}={value}" for name, value in facts.items())


def port(number: int, let_in: str, *, scope: str = "any", program: str = "svchost", services: str = "", protocol: str = "tcp") -> dict:
    named = f", services={services}" if services else ""
    return _row("SECURITY_HOST_LISTENERS", f"listen:{protocol}:{number}", scope,
                f"protocol={protocol}, port={number}, scope={scope}, let_in={let_in}, program={program}{named}, addresses=0.0.0.0 ::", "listener")


def ports_head(firewall: str, everywhere: int, let_in: int) -> dict:
    return _row("SECURITY_HOST_LISTENERS", "listeners", everywhere,
                f"on_every_address={everywhere}, let_in_from_every_address={let_in}, firewall={firewall}, firewall_not_read=, read_by=netstat", "summary")


def service(name: str, label: str) -> dict:
    return _row("OS_SERVICE_INVENTORY", name, "10", f"display_name={label}, state=Running, start_mode=Auto, pid=7, cpu_percent=0.0, memory_mb=10, processes=1", "MB")


def defence(item: str, what: str, state: str, detail: str = "-", **more) -> dict:
    kind = {"way_in": "way in"}.get(item.split(":")[0], item.split(":")[0])
    return _row("SECURITY_HOST_DEFENCES", item, state, _said(kind=kind, what=what, state=state, **more, detail=detail), "defence")


def share(name: str, who: str) -> dict:
    return _row("SECURITY_HOST_SHARES", f"share:{name}", who, _said(kind="Windows share", share=name, path=f"D:\\{name}", through_the_share="-"), "share")


def session(account: str, power: str) -> dict:
    return _row("SECURITY_HOST_SESSIONS", f"session:{account}#1", 90000, _said(
        kind="desktop session", account=account, power=power, state="disconnected", left_for="1 d 1 h", detail="-"), "seconds idle", "WARNING" if power == "domain admin" else "LOGGING")


def kept(name: str, power: str) -> dict:
    return _row("SECURITY_HOST_CREDENTIALS", f"service:{name}", "ACME\\svc", _said(
        kind="service", what=name, account="ACME\\svc", power=power, kept="on the disk (LSA secret)", state="Running, starts Auto", detail="-"), "account")


def right(item: str, name: str, holder: str, state: str = "enabled") -> dict:
    return _row("SECURITY_PRIVILEGED_ACCESS", f"{item}:{name}:{holder}", state, _said(
        kind="role" if item == "server_role" else "login", right=name, holder=holder, type="sql login", created="2026-01-01", note=""), "privilege")


def engine(item: str, kind: str, what: str, state: str) -> dict:
    return _row("SECURITY_INSTANCE_DEFENCES", item, state, _said(kind=kind, what=what, state=state, detail="-"), "state")


def account(name: str, *, on: str = "yes", administrator: str = "no", password: str = "set") -> dict:
    return _row("SECURITY_HOST_ADMINS", f"account:{name}", "on" if on == "yes" else "off", _said(
        account=f"ACME-HOST\\{name}", switched_on=on, administrator=administrator, built_in_administrator="no", password=password, last_sign_in="2026-12-30"), "account")


def setting(name: str, value: int) -> dict:
    return _row("SQL_CONFIGURATION", name, value, f"config={name}, value={value}", "setting")


def cube(state: str) -> dict:
    return _row("SECURITY_ANALYSIS_SERVICES", "default:clients", state, _said(instance="default", kind="setting", what="who does not say who he is", state=state, detail="-"), "setting")


def grant(who: str) -> dict:
    return _row("DATABASE_USER_PERMISSIONS", f"erp\\{who}", "DB_GRANT", f"database=erp, grantee={who}, priv=CONNECT", "grant")


def container(name: str, ports: str, user: str) -> dict:
    return _row("OS_CONTAINER_INVENTORY", f"container:{name}", "running", f"name={name}, image={name}:1, health=none stated, started=2026-12-26T06:59:27Z, restarts=0, "
                f"when_it_stops=always, memory_limit_mb=none, ports={ports}, runs_as={user}", "container")


def _heads(**counted) -> list[dict]:
    """The rows each collector writes of its own list."""
    return [_row("OS_SERVICE_INVENTORY", "services", counted["services"], f"running={counted['services']}, not_running=4, total={counted['services'] + 4}, auto_start_not_running=0", "services"),
            _row("SECURITY_HOST_SHARES", "shares", 1, _said(anyone_writes=counted["anyone_writes"], windows_own_not_listed=4, account="dbabrain"), "summary"),
            _row("SECURITY_HOST_SESSIONS", "sessions", 1, _said(domain_admins=counted["domain_admins"], left_behind=counted["domain_admins"], account="dbabrain"), "summary"),
            _row("SECURITY_HOST_CREDENTIALS", "credentials", 1, _said(domain_admins=counted["domain_admins"], not_read="nothing", account="dbabrain"), "summary"),
            _row("SECURITY_HOST_THREATS", "threats", 0, _said(still_standing=0, dealt_with_and_recent=0, read_from=counted["read_from"], not_read="nothing", account="dbabrain"), "summary"),
            _row("SECURITY_PRIVILEGED_ACCESS", "holders", 2, _said(grants=2, sysadmin=1, whole_list="yes"), "summary"),
            _row("SECURITY_INSTANCE_DEFENCES", "instance", 1, _said(connections_over_the_network=10, encrypted=counted["encrypted"], by_a_sql_login=2), "summary")]


#: A server whose doors are shut but for the engine's own, with a guard awake.
SHUT = [
    ports_head("on", 2, 1), port(1433, "every address", program="MSSQLSERVER", services="MSSQLSERVER"), port(3389, "nobody: no rule", program="TermService", services="TermService"),
    port(5985, "this host alone", scope="loopback", program="System"),
    service("MSSQLSERVER", "SQL Server"), service("TermService", "Remote Desktop Services"),
    defence("firewall:domain", "domain networks", "on", in_use_now="yes"), defence("firewall:public", "public networks", "on", in_use_now="no"),
    defence("antivirus:WinDefend", "Microsoft Defender", "on", "signatures 0 day(s) old, mode Normal"),
    defence("antivirus:WinDefend tamper protection", "Microsoft Defender, Tamper Protection", "on"),
    defence("way_in:smb 1", "file sharing, SMB 1", "off"), defence("way_in:remote desktop", "Remote Desktop", "on", let_in="nobody: no rule"),
    defence("way_in:remote desktop sign-in", "Remote Desktop, who one is (NLA)", "asked first"),
    defence("way_in:account lockout", "an account of this host, wrong passwords", "after 10 wrong passwords"),
    defence("way_in:password length", "an account of this host, shortest password", "12 characters"),
    account("operator", administrator="yes"), account("former", on="no"), session("ACME-HOST\\operator", "administrator of this host"),
    setting("xp_cmdshell", 0), cube("refused"), grant("app"), container("web", "3389->80/tcp", "1001:1001"),
    share("reports", "named accounts only"), session("ACME\\a.person", "ordinary"), kept("MSSQLSERVER", "ordinary"),
    right("server_role", "sysadmin", "dba"), right("login", "the first login (sa)", "sa", "disabled"),
    engine("network:forced encryption", "network", "encryption of every connection", "on"), engine("door:linked server ERP", "door out", "linked server ERP", "each login by its own account"),
    *_heads(services=2, anyone_writes=0, domain_admins=0, read_from="Microsoft Defender", encrypted=10)]
#: The same server open in every way the page has a word for.
OPEN = [
    ports_head("off", 3, 3), port(1433, OFF, program="MSSQLSERVER", services="MSSQLSERVER"), port(3389, OFF, program="TermService", services="TermService"),
    port(5900, OFF, program="tvnserver"),
    service("MSSQLSERVER", "SQL Server"), service("TermService", "Remote Desktop Services"), service("tvnserver", "TightVNC Server"),
    defence("firewall:domain", "domain networks", "off", in_use_now="yes"), defence("firewall:public", "public networks", "on", in_use_now="no"),
    defence("antivirus:none", "none", "none found", "neither Defender nor a service of HOST_AV_SERVICES is installed"),
    defence("antivirus:WinDefend tamper protection", "Microsoft Defender, Tamper Protection", "off"),
    defence("way_in:smb 1", "file sharing, SMB 1", "on"), defence("way_in:remote desktop", "Remote Desktop", "on", let_in=OFF),
    defence("way_in:remote desktop sign-in", "Remote Desktop, who one is (NLA)", "not asked first"),
    defence("way_in:account lockout", "an account of this host, wrong passwords", "never locked"),
    defence("way_in:password length", "an account of this host, shortest password", "none at all is taken"),
    share("everything", "anyone writes"), session("ACME\\administrator", "domain admin"), kept("MSSQLSERVER", "domain admin"),
    right("server_role", "sysadmin", "dba"), right("login", "the first login (sa)", "sa"),
    engine("network:forced encryption", "network", "encryption of every connection", "off"), engine("door:linked server ERP", "door out", "linked server ERP", "everybody as erp_user"),
    _row("SECURITY_HOST_THREATS", "scanner:none", "none found", _said(kind="scanner", what="none", became="none found", detail="nothing looks for malware on this host"), "scanner"),
    _row("SECURITY_HOST_LOGONS", "audit:logon", "off", _said(kind="audit policy", detail="failed logons are written down nowhere on this host"), "setting"),
    _row("SECURITY_HOST_LOGONS", "source", "unreadable", "this host writes no failed logon down", "unreadable"),
    _row("SECURITY_HOST_LOGONS", "logons", "not audited", _said(failed_logons="not audited", window_seconds=86400, covers_seconds=86400, cut="no"), "summary"),
    account("former", on="no", administrator="yes"), account("open", password="none"), cube("let in"),
    setting("xp_cmdshell", 1), setting("Ole Automation Procedures", 1),
    {**(agent := container("agent", "", "0:0")), "message": agent["message"] + ", on_the_host=root, through=the engine's socket"},
    *_heads(services=3, anyone_writes=1, domain_admins=1, read_from="nothing", encrypted=0)]
#: A Linux host with neither a firewall nor a scanner, as its collectors tell it.
LINUX = [
    ports_head("off", 1, 1), port(8080, OFF, program="haproxy"),
    defence("firewall:ufw", "ufw", "off"), defence("firewall:iptables", "the rules loaded for what comes in", "off", in_force="none"),
    _row("SECURITY_HOST_THREATS", "scanner:none", "none found", _said(kind="scanner", what="none", became="none found", detail="no scanner is installed: nothing looks for malware on this host"), "scanner"),
    _row("SECURITY_HOST_THREATS", "threats", 0, _said(still_standing=0, gone_and_recent=0, read_from="nothing", not_read="nothing", account="root"), "summary")]


def page(rows: list[dict]) -> dict:
    """A server's page as far as its security goes."""
    return {"tables": build_tables(copy.deepcopy(rows), [], TABLES), "access": {"logins": [{"name": "dba", "roles": ["sysadmin"]}, {"name": "app", "roles": []}]},
            "linkedServers": [{"name": "ERP"}]}


@pytest.mark.parametrize("subject", list(rules.RULES))
@pytest.mark.parametrize("server", ["shut", "open"])
def test_the_lists_of_one_server_agree(server, subject):
    assert rules.faults(subject, page({"shut": SHUT, "open": OPEN}[server])) == []


def test_a_server_that_is_shut_and_guarded_gets_no_remark():
    """A page that warns of everything is read by nobody."""
    assert [(table["key"], row["cells"], row["remark"]) for table in page(SHUT)["tables"] for row in table["rows"] if row["remark"]] == []


@pytest.mark.parametrize("danger", rules.DANGERS, ids=lambda danger: danger[0])
def test_each_danger_stands_on_the_page_with_its_remark(danger):
    _what, key, dangerous = danger
    found = [one for one in rules.rows(page(OPEN), key) if dangerous(one)]
    assert found and all(one["remark"].strip() for one in found)


def _told(code: str, item: str, value: object, unit: str, status: str = "LOGGING", **facts) -> dict:
    return _row(code, item, value, _said(**facts), unit, status)


def _host_login(source: str, state: str, **more) -> dict:
    return _told("SECURITY_INSTANCE_DEFENCES", f"rule:{source}", state, "state", kind="who may log on", what=source, state=state, **more, detail="-")


def _starts(item: str, status: str = "LOGGING", there: str = "yes") -> dict:
    return _told("SECURITY_HOST_AUTOSTART", item, "C:\\one.exe", "autostart", status, kind="service", what=item, program="C:\\one.exe", is_there=there, detail="-")


def _keeps(item: str, kind: str, state: str) -> dict:
    return _told("SECURITY_HOST_CREDENTIALS", item, state, "guard" if kind == "guard" else "credential", kind=kind, what=item, state=state, detail="-")


def _found(stands: str, status: str) -> dict:
    return _told("SECURITY_HOST_THREATS", "threat:Trojan:Win32/Made.Up", "stands" if stands == "yes" else "removed", "threat", status, kind="threat", what="Trojan:Win32/Made.Up", stands=stands,
                 became="still there" if stands == "yes" else "removed", detail="-")


def _calls(watched: str, status: str) -> dict:
    return _told("SECURITY_HOST_CONNECTIONS", "public:one:192.0.2.66:443", 1, "connections", status, kind="public", program="one", to="192.0.2.66", port=443, connections=1, hosts=1, watched=watched)


def _state(item: str, kind: str, state: str) -> dict:
    return engine(item, kind, item.split(":", 1)[1], state)


#: What each list has to warn of: ``name: (the list, the row that is dangerous, its harmless twin)``. Written by hand and not taken
#: from the remarks of ``reports_config.json``, so that a remark that goes missing there is red here.
WARNED = {
    **{f"the service {name}": ("services", service(name, name), service("W32Time", "Windows Time")) for name in (
        "Spooler", "RemoteRegistry", "TlntSvr", "FTPSVC", "SNMP", "SSDPSRV", "bthserv", "AnyDesk", "TeamViewer", "tvnserver", "A1Agent", "ScreenConnect")},
    **{f"tcp {number} open to the network": ("ports", port(number, OFF), port(number, "this host alone", scope="loopback")) for number in (21, 23, 512, 513, 514, 2375, 5800, 5900, 5901)},
    **{f"udp {number} open to the network": ("ports", port(number, OFF, protocol="udp"), port(number, "this host alone", scope="loopback", protocol="udp")) for number in (69, 161)},
    "a container that starts again and again": ("containers", {**container("web", "", "1001"), "metric_value": "restarting"}, container("web", "", "1001")),
    "a container that says it is ill": ("containers", {**(ill := container("web", "", "1001")), "message": ill["message"].replace("none stated", "unhealthy")}, container("web", "", "1001")),
    "a program somebody else can replace": ("autostart", _starts("service:one", "WARNING"), _starts("service:one")),
    "a program that starts and is not there": ("autostart", _starts("service:one", there="no"), _starts("service:one")),
    "a call to a watched address": ("connections", _calls("yes", "WARNING"), _calls("no", "LOGGING")),
    "a password for the automatic sign-in": ("credentials", _keeps("automatic:DefaultPassword", "automatic sign-in", "password in clear"), _keeps("service:one", "service", "Running")),
    "passwords in clear in memory": ("credentials", _keeps("guard:passwords in clear in memory", "guard", "yes"), _keeps("guard:passwords in clear in memory", "guard", "no")),
    "local accounts with full rights from afar": ("credentials", _keeps("guard:local accounts over the network", "guard", "full rights"),
                                                  _keeps("guard:local accounts over the network", "guard", "rights cut")),
    "a key without a passphrase": ("credentials", _keeps("key:/home/one/.ssh/id_rsa", "private key", "no passphrase"), _keeps("key:/home/one/.ssh/id_rsa", "private key", "passphrase")),
    "an account nobody ever used": ("accounts", {**(new := account("new")), "message": new["message"].replace("2026-12-30", "never")}, account("new")),
    "a threat that still stands": ("threats", _found("yes", "CRITICAL"), _found("no", "LOGGING")),
    "a threat dealt with today": ("threats", _found("no", "WARNING"), _found("no", "LOGGING")),
    "a log that was emptied": ("logons", _told("SECURITY_HOST_LOGONS", "cleared:1", 1, "event", kind="log cleared", detail="Security"),
                               _told("SECURITY_HOST_LOGONS", "service:1", 1, "event", kind="service installed", detail="one")),
    # iptables lists nothing on a host that firewalld guards: its rules are in a table of nftables' own.
    "a Linux host without a firewall": ("defences", defence("firewall:iptables", "the rules loaded for what comes in", "off", in_force="none"),
                                        defence("firewall:iptables", "the rules loaded for what comes in", "off")),
    "a host nobody looks for malware on": ("threats", _row("SECURITY_HOST_THREATS", "scanner:none", "none found", _said(kind="scanner", what="none", became="none found"), "scanner"), _found("no", "LOGGING")),
    "no antivirus known": ("defences", defence("antivirus:none", "none", "none found"), defence("antivirus:WinDefend", "Microsoft Defender", "on")),
    "PostgreSQL without encryption": ("instance_defences", _state("setting:ssl", "setting", "off"), _state("setting:ssl", "setting", "on")),
    "a rule that asks for no encryption": ("instance_defences", _host_login("host all", "scram-sha-256", encryption="not asked for"), _host_login("hostssl all", "scram-sha-256", encryption="required")),
    "a rule that asks for no password": ("instance_defences", _host_login("host all", "trust"), _host_login("host all", "scram-sha-256")),
    "a password sent as it is": ("instance_defences", _host_login("host all", "password"), _host_login("host all", "scram-sha-256")),
    "failed logins the engine writes down nowhere": ("instance_defences", _state("access:login auditing", "access", "none"), _state("access:login auditing", "access", "failed only")),
    "a linked server that makes everybody sa": ("instance_defences", _state("door:linked server ERP", "door out", "everybody as sa"), _state("door:linked server ERP", "door out", "each login by its own account")),
    "an engine that runs as the system": ("instance_defences", _state("service:SQL Server", "service", "LocalSystem"), _state("service:SQL Server", "service", "NT Service\\MSSQLSERVER")),
    "Oracle that believes the client's own word": ("instance_defences", _state("parameter:remote_os_authent", "parameter", "TRUE"), _state("parameter:remote_os_authent", "parameter", "FALSE")),
    "Oracle that audits nothing": ("instance_defences", _state("parameter:audit_trail", "parameter", "NONE"), _state("parameter:audit_trail", "parameter", "DB")),
    "assemblies nobody signed": ("instance_settings", setting("clr strict security", 0), setting("clr strict security", 1)),
    "no default trace": ("instance_settings", setting("default trace enabled", 0), setting("default trace enabled", 1)),
}


@pytest.mark.parametrize("danger", list(WARNED))
def test_a_dangerous_row_is_warned_of_and_its_harmless_twin_is_not(danger):
    key, dangerous, harmless = WARNED[danger]
    [warned], [quiet] = rules.rows(page([dangerous]), key), rules.rows(page([harmless]), key)
    assert warned["remark"].strip() and not quiet["remark"]


def test_a_threat_that_stands_agrees_with_the_head_of_its_list():
    head = _row("SECURITY_HOST_THREATS", "threats", 1, _said(still_standing=1, dealt_with_and_recent=0, read_from="Microsoft Defender", not_read="nothing"), "summary")
    assert rules.faults("threats", page([_found("yes", "CRITICAL"), head])) == []


def test_a_linked_server_that_makes_everybody_sa_is_told_more_than_that_it_takes_everybody():
    [as_sa], [as_one] = (rules.rows(page([_state("door:linked server ERP", "door out", f"everybody as {who}")]), "instance_defences") for who in ("sa", "erp_user"))
    assert as_sa["remark"] != as_one["remark"]


def test_a_linux_host_with_no_firewall_and_no_scanner_is_told_so_as_a_windows_one_is():
    assert rules.faults("nothing dangerous without a remark", page(LINUX)) == []


def test_a_linux_host_with_no_firewall_is_told_so_once():
    """Two tools that are off are one host without a firewall."""
    assert [one["what"] for one in rules.rows(page(LINUX), "defences") if one["remark"]] == ["the rules loaded for what comes in"]


def test_every_list_of_the_servers_page_is_read_by_a_rule(monkeypatch):
    """A list added to ``server_tables`` is watched from its first day, or this says its name."""
    read, table = set(), rules.table
    monkeypatch.setattr(rules, "table", lambda data, key: (read.add(key), table(data, key))[1])
    for server in (SHUT, OPEN):
        for subject in rules.RULES:
            rules.faults(subject, page(server))
    assert {one["key"] for one in TABLES} - read == {"memory"}, "the memory of the processes says nothing of security"


# ------------------------------------------------------------------------------- one list made to contradict another
def _without(prefix: str) -> list[dict]:
    return [row for row in OPEN if not row["metric_item"].startswith(prefix)]


CONTRADICTED = {
    "ports": [ports_head("on", 9, 1), *SHUT[1:]],
    "firewall": [ports_head("on", 2, 1), port(1433, OFF, program="MSSQLSERVER"), *SHUT[3:]],
    "remote desktop": [*(row for row in SHUT if row["metric_item"] != "way_in:remote desktop"), defence("way_in:remote desktop", "Remote Desktop", "on", let_in="every address")],
    "the database's own port": [row for row in SHUT if row["metric_item"] != "listen:tcp:1433"],
    "services": [*SHUT, service("another", "Another")],
    "processes behind the ports": [*SHUT, port(4444, "nobody: no rule", program="unknown", services="NotRunning")],
    "what starts by itself": [*SHUT, _row("SECURITY_HOST_AUTOSTART", "autostart", 9, _said(listed=7, in_the_windows_folder=2, warnings=0, not_read="nothing"), "summary"),
                              _row("SECURITY_HOST_AUTOSTART", "service:one", "C:\\one.exe", _said(kind="service", what="one", program="C:\\one.exe", is_there="yes", detail="-"), "autostart")],
    "what the host calls": [*SHUT, _row("SECURITY_HOST_CONNECTIONS", "connections", 5, _said(opened=5, taken=1, public_addresses=1, watched_seen=0), "summary"),
                            _row("SECURITY_HOST_CONNECTIONS", "private:lsass:1", 1, _said(kind="private", program="lsass", to="192.0.2.1", port=1, connections=1, hosts=1, watched="no"), "connections")],
    "antivirus": [*(row for row in OPEN if row["metric_item"] != "antivirus:none"), defence("antivirus:WinDefend", "Microsoft Defender", "on", "signatures 0 day(s) old")],
    "threats": [row if row["metric_item"] != "threats" else {**row, "message": row["message"].replace("still_standing=0", "still_standing=2")} for row in SHUT],
    "sessions": _without("session:"),
    "accounts of the host": [*SHUT, session("ACME-HOST\\former", "ordinary")],
    "credentials kept": _without("service:MSSQL"),
    "rights on a database": [*SHUT, grant("a_stranger")],
    "containers": [*SHUT, container("hidden", "9200->9200/tcp", "1001:1001")],
    "shares": _without("share:"),
    "failed logons": [*(row for row in OPEN if row["metric_item"] != "audit:logon"), _row("SECURITY_HOST_LOGONS", "source:192.0.2.7", 4, _said(kind="failed logon", source="192.0.2.7"), "attempts")],
    "failed logins of the engine": [*SHUT, _row("SECURITY_FAILED_LOGINS", "sa @ 192.0.2.9", 3, "login=sa, address=192.0.2.9, times=3", "failed_logins"),
                                    _row("SECURITY_FAILED_LOGINS", "total", 99, "distinct_logins=1, total_failed_24h=99, login_auditing=failed logins", "summary")],
    "highest rights": [*SHUT, right("server_role", "sysadmin", "somebody nobody lists")],
    "the engine's defences": [*SHUT, engine("door:linked server HIDDEN", "door out", "linked server HIDDEN", "each login by its own account")],
    "nothing dangerous without a remark": None,
}


@pytest.mark.parametrize("subject", list(rules.RULES))
def test_a_list_that_contradicts_another_is_told(subject):
    if CONTRADICTED[subject] is None:
        data = page(OPEN)
        for table in data["tables"]:
            for row in table["rows"]:
                row["remark"] = ""
    else:
        data = page(CONTRADICTED[subject])
    assert rules.faults(subject, data) != []
