"""The example pages name no object of the estate they were made of, and a build that still names one is refused.

A procedure's name says what a company does, in its own words, and is in no inventory a certification could ask. So a capture is
read as data - the field that holds a statement's object, a job, an index; SQL read as SQL; the rest by its form - and what was
read is looked for afterwards in what was written.

Every name here is made up.
"""

from __future__ import annotations

import json
import re

import pytest

from dbabrain.common import showcase, showcase_names
from dbabrain.lib import pseudonym
from dbabrain.lib.sqlserver_objects import sqlserver_objects

#: Two hundred characters, as a statement is cut on its way to a page; the last name is cut with it.
CUT = ("SELECT r.RosterPeriodId, r.TotalBonusAmount FROM pay.RosterBonus r WITH (NOLOCK) "
       "WHERE r.CreatedStamp >= @fromStamp AND r.Kind = 'NIGHT_SHIFT'").ljust(185) + " JOIN BonusRul"[:15].rjust(15)
FULL = "SELECT CityCode FROM pay.BonusRule"
SERVER = {
    "server": "a-server",
    "attribution": {"queries": [{"object": "usp_CancelBooking_ByCustomer", "text": CUT, "database": "PAYROLL_Prod"},
                                {"object": "", "text": "SELECT CASE Brand WHEN 'NORTHWIND' THEN N'Nwd' WHEN 'Normal' THEN 1 END FROM pay.Gantry WHERE T = 'Gantry'"},
                                {"object": "", "text": "/* ==== Author : Mina Harker Date : 2024-02-02 */ SELECT 1 -- ask Lucy first SELECT NightCount"},
                                {"object": "", "text": FULL}, {"object": "GetMachineTypes", "text": "EXEC pay.GetMachineTypes @kind = 1"},
                                {"object": "sp_executesql", "text": "SELECT 1".ljust(200, ".")}, {"object": "", "text": "SELECT 2".ljust(200, ".")}]},
    "jobs": {"jobs": [{"name": "Pay - RosterBonus - Every Night", "command": "USE [PAYROLL_Prod] EXEC [pay].[usp_CloseNight_All]"},
                      {"name": "syspolicy_purge_history", "command": "EXEC msdb.dbo.sp_purge_jobhistory"}]},
    "linkedServers": [{"name": "LNK_Bonus2", "sample": "PAYROLL_Prod.usp_CancelBooking_ByCustomer | PAYROLL_Prod.vwOpenBonus"},
                      {"name": "NIGHTHOUSE", "sample": ""}, {"name": "192.0.2.77", "sample": ""}, {"name": "192.0.2.77_nightclose", "sample": ""}],
    "tables": [{"key": "services", "rows": [{"cells": {"item": "Bonus_Mailer", "display_name": "Bonus_Mailer"}}, {"cells": {"item": "RpcSs", "display_name": "Remote Procedure Call"}}],
                "changes": []},
               {"key": "shares", "rows": [{"cells": {"share": "BONUS-Scans", "path": "D:\\Bonus_Scans", "through_the_share": "NIGHT-FS01\\bonus.copy write; Everyone read",
                                                     "anyone_in_the_folder": "BUILTIN\\Users read"}},
                                          {"cells": {"share": "Harker", "path": "D:\\Shares\\Harker & Co", "through_the_share": "NIGHT-FS\\Domain Users write; NIGHT-FS\\Payroll read",
                                                     "anyone_in_the_folder": "Everyone write"}}],
                "changes": [{"item": "share:Harker", "said": "share:Harker: named accounts only -> anyone writes", "kind": "changed"}]},
               {"key": "containers", "rows": [{"cells": {"name": "bonus_night_api", "image": "registry.example/bonus/night_shift:3", "when_it_stops": "always"}},
                                              {"cells": {"name": "db", "image": "postgres:18.7", "when_it_stops": "no"}}]},
               {"key": "logons", "rows": [{"cells": {"source": "192.0.2.9", "account": "CORP\\bonus_batch (12)", "names_no_account_has": 3}}]},
               {"key": "highest_rights", "rows": [{"cells": {"right": "sysadmin", "holder": "bonus_dba"}}],
                "changes": [{"item": "server_role:sysadmin:CORP\\bonus_left", "kind": "removed"}, {"item": "listen:tcp:4444", "kind": "added"}]}],
    "accounts": [{"sid": "S-1-5-21-1111111111-2222222222-3333333333-500", "account": "administrator"}, {"sid": "S-1-5-32-544", "account": "a group"}],
    "topSegments": [{"segment": "PAY.CT_BONUS_LINE", "tablespace": "PAY_TS"}], "files": [{"file": "D:\\ORADATA\\PAY_TS02.DBF"}],
    "listed": {"physicalFiles": [{"kind": "data", "database": "PAYROLL_Prod", "group": "BONUS_ARCHIVE_FG", "name": "Bonus_Archive_dat",
                                  "path": "E:\\BonusData_01\\Bonus_Archive_2.ndf"},
                                 {"kind": "data", "database": "PAYROLL_Prod", "group": "PRIMARY", "name": "Export", "path": "E:\\Data\\Export.mdf"},
                                 {"kind": "undo", "group": "SYSTEM", "path": "/u01/oradata/system01.dbf"}]},
    "series": [{"code": "DATABASE_CONSTRAINT_HEALTH", "item": "PAYROLL_Prod\\RosterBonus.FK_RosterBonus_Rule", "message": "not trusted"},
               {"code": "MAINTENANCE_INDEX_FRAGMENTATION", "item": "PAYROLL_Prod\\pay.RosterBonus.IX_RosterBonus_Stamp", "message": "ok"},
               {"code": "MAINTENANCE_INDEX_FRAGMENTATION", "item": "PAYROLL_Prod\\pay.RosterBonus.RosterBonus_ByStamp", "message": "ok"},
               {"code": "DATABASE_KEY_EXHAUSTION", "item": "PAYROLL_Prod :: keys", "message": "highest=IDENTITY pay.BonusLog.BonusLogId (int, 3 %)"},
               {"code": "LOG_RECENT_CRITICAL", "item": "errorlog", "message": "Could not find stored procedure 'dbo.usp_OldBonus_Report'."},
               {"code": "LOCK_TRANSACTION_HOLDERS", "item": "SPID=8", "message": "command=UPDATE, wait_type=LCK_M_U, last_sql=--BonusOfDay '2' "
                "set @tillHour=(select min(BonusHour01) from InlineBonusHours) IF OBJECT_ID('tempdb..#Bonus_InHouse') IS NULL SELECT BonusHo"},
               {"code": "DATABASE_KEY_EXHAUSTION", "item": "pay :: keys", "message": "highest=pay.bonus_log_id_seq (bigint, feeds pay.bonus.id int8)"},
               {"code": "BACKUP_DESTINATION_RISK", "item": "BACKUP | PAYROLL", "message":
                "example=F:\\backup\\BNS_NORTH\\Noon\\PAYROLL_backup_2026_12_22_122002_01.bak, twin=E:\\Backup\\SBBONUS_Backup.bak, evidence=history"},
               {"code": "LOG_RECENT_CRITICAL", "item": "errorlog",
                "message": "INSERT INTO tempdb.dbo.t18181BONUSAPP01_217120_9C9829C415F84E4396287C1BDF9359A9 (A)"},
               {"code": "CLUSTER_FCI_HEALTH", "item": "group:Cluster Group", "message": "cluster=NIGHTFARM, group=Cluster Group, state=Online"},
               {"code": "LOCK_TRANSACTION_HOLDERS", "item": "SPID=9", "message": "last_sql=SELECT 1 /* Get the hours for Lucy"},
               {"code": "OS_SERVICE_INVENTORY", "item": "Bonus_BE", "message": "display_name=Bonus_BE, state=Running, pid=4"},
               {"code": "OS_SERVICE_INVENTORY", "item": "BNSX", "message": "display_name=BNSX, state=Running, pid=5"},
               {"code": "OS_SERVICE_INVENTORY", "item": "Netlogon", "message": "display_name=Netlogon, state=Running, pid=6"},
               {"code": "OS_SERVICE_INVENTORY", "item": "CryptSvc", "message": "display_name=Cryptographic Services, state=Running, pid=7"},
               {"code": "OS_CERTIFICATE_EXPIRY", "item": "cert:0123456789ABCDEF0123456789ABCDEF01234567", "message": "subject=CN=a.example.com"},
               {"code": "LOCK_SLEEPING_OPEN_TRANSACTION", "item": "SPID=7",
                "message": "lock_count=1, applock_names=PAYROLL_Prod X 0:[bonus-night-worker]:(7ef61468), last_or_running_sql=SELECT 1"},
               {"code": "LOG_RECENT_CRITICAL", "item": "errorlog", "message": "Login failed for user 'bonus_reader'."}],
}
PAGE = """<html><body><table><tr><th>Index</th><th>Action</th></tr>
<tr><td>PAYROLL_Prod.pay.RosterBonus.PK_pay.RosterBonus</td><td>KEEP</td></tr></table>
<table><tr><th>Database</th></tr><tr><td>PAYROLL as PAYROLL_77R2</td></tr></table>
<table><tr><th>Restore</th><th>File</th></tr><tr><td>PAY_NIGHTLY_DRILL<div>run 5</div></td><td>arch_PAY_20261114_05f0uv0f_5_1_1</td></tr></table>
<p>The task Pay - RosterBonus - Every Night runs usp_CancelBooking_ByCustomer; sp_who2 shows who waits.</p></body></html>"""


def _learned(own=frozenset()):
    return showcase_names.learn([(False, json.dumps(SERVER)), (True, PAGE)], own=frozenset(own))


@pytest.fixture()
def build(tmp_path, monkeypatch):
    monkeypatch.setattr(showcase.identifier_scan, "collect_identifiers", lambda _data_dir=None: {"192.0.2.77": "address"})
    monkeypatch.setattr(showcase, "certify", lambda *a, **k: [])
    source = tmp_path / "pages"
    source.mkdir()
    (source / "server-metrics_a.json").write_text(json.dumps(SERVER), "utf-8")
    (source / "index.html").write_text(PAGE, "utf-8")

    def run(**request):
        answer = showcase.build({"source": str(source), "output": str(tmp_path / "out"), "stamp": False, **request})
        return answer, {path.name: path.read_text("utf-8") for path in (tmp_path / "out").iterdir()}
    run.out = tmp_path / "out"
    return run


@pytest.mark.parametrize("name, kind", [
    ("usp_CancelBooking_ByCustomer", "procedure"), ("GetMachineTypes", "procedure"), ("usp_CloseNight_All", "procedure"),
    ("usp_OldBonus_Report", "procedure"), ("vwOpenBonus", "procedure"), ("RosterBonus", "table"), ("BonusRule", "table"),
    ("BonusLog", "table"), ("CT_BONUS_LINE", "table"), ("IX_RosterBonus_Stamp", "index"), ("RosterBonus_ByStamp", "index"),
    ("PK_pay.RosterBonus", "index"),
    ("FK_RosterBonus_Rule", "constraint"), ("RosterPeriodId", "column"), ("NIGHT_SHIFT", "column"), ("fromStamp", "column"),
    ("BonusLogId", "column"), ("Pay - RosterBonus - Every Night", "job"), ("PAY_TS", "tablespace"), ("PAY_TS02", "tablespace"),
    ("LNK_Bonus2", "host"), ("NIGHTHOUSE", "host"), ("NIGHTFARM", "host"), ("/* Get the hours for Lucy", "note"), ("192.0.2.77_nightclose", "host"), ("bonus-night-worker", "lock"), ("Bonus_BE", "windows service"), ("BNSX", "windows service"),
    ("BonusOfDay", "column"), ("tillHour", "column"), ("BonusHour01", "column"), ("InlineBonusHours", "column"), ("Bonus_InHouse", "column"),
    ("/* ==== Author : Mina Harker Date : 2024-02-02 */", "note"), ("-- ask Lucy first", "note"), ("NightCount", "column"),
    ("'NORTHWIND'", "value"), ("'Nwd'", "value"),
    ("bonus_log_id_seq", "table"), ("BNS_NORTH", "folder"), ("SBBONUS_Backup", "folder"), ("PAY_NIGHTLY_DRILL", "entry"),
    ("t18181BONUSAPP01_217120_9C9829C415F84E4396287C1BDF9359A9", "table"),
    ("0123456789ABCDEF0123456789ABCDEF01234567", "thumbprint"), ("1111111111-2222222222-3333333333", "domain sid"),
    ("PAYROLL_77R2", "database"), ("bonus_reader", "credential"),
    ("Bonus_Mailer", "windows service"), ("bonus.copy", "credential"), ("bonus_batch", "credential"), ("NIGHT-FS01", "host"), ("bonus_left", "credential"),
    ("bonus_night_api", "host"), ("night_shift", "host"),
    ("Bonus_Archive_dat", "database"), ("Bonus_Archive_2", "database"), ("BonusData_01", "folder"), ("BONUS_ARCHIVE_FG", "tablespace"),
])
def test_a_name_is_learned_where_the_pages_have_it(name, kind):
    assert _learned().kinds[name] == kind


def test_who_holds_a_right_is_learned_from_the_field_that_names_them():
    from dbabrain.common import showcase

    found = showcase._terms_from_json_fields(json.dumps(SERVER))
    assert found["bonus_dba"] == "credential"


@pytest.mark.parametrize("name", ["sp_executesql", "sp_purge_jobhistory", "sp_who2", "syspolicy_purge_history", "NOLOCK", "SELECT"])
def test_the_engines_own_names_are_nobodys(name):
    assert name not in _learned().kinds
    assert name in ("syspolicy_purge_history", "NOLOCK", "SELECT") or name.casefold() in sqlserver_objects()


@pytest.mark.parametrize("name", ["LCK_M_U", "PAYROLL_backup_2026_12_22_122002_01", "arch_PAY_20261114_05f0uv0f_5_1_1", "Netlogon", "CryptSvc", "192.0.2.77", "a group", "S-1-5-32-544"])
def test_what_an_engine_a_job_or_windows_calls_its_own_is_nobodys_and_an_address_is_the_inventorys(name):
    assert name not in _learned().kinds


def test_a_filegroup_or_a_file_of_the_engines_own_name_stays_a_word():
    """*PRIMARY* is every SQL Server's filegroup and a replica's role on the same page; *Export* is in the page's prose."""
    learned = _learned(own=showcase.product_names()).kinds
    assert not {"PRIMARY", "SYSTEM", "Export"} & set(learned)


def test_a_name_the_product_prints_itself_is_not_learned():
    assert "RosterPeriodId" not in _learned(own={"rosterperiodid"}).kinds


def test_a_name_cut_by_the_fields_width_is_the_beginning_of_the_one_it_was_cut_from():
    names = _learned()

    assert names.cut["BonusRul"] == "BonusRule"
    assert names.cut["BonusHo"] == "BonusHour01", "a message is cut too"
    assert "BonusRul" not in names.kinds and "BonusHo" not in names.kinds


def test_a_build_replaces_each_name_once_and_everywhere(build):
    answer, pages = build()

    said = "\n".join(pages.values())
    names = _learned()
    for real in (*names.kinds, *names.cut):
        if showcase_names.is_compound(real):
            assert not re.search(rf"(?<![A-Za-z0-9_]){re.escape(real)}(?![A-Za-z0-9_])", said.replace("\\\\", "\\")), real
    data = json.loads(pages["server-metrics_a.json"])
    made = data["attribution"]["queries"][0]["object"]
    assert made.startswith("usp_") and made in pages["index.html"] and data["linkedServers"][0]["sample"].count(made) == 1
    job = data["jobs"]["jobs"][0]["name"]
    assert job.startswith("Job_") and f"The task {job} runs" in pages["index.html"], "a name of several words, before the words in it"
    cut = data["attribution"]["queries"][0]["text"].rsplit(" ", 1)[1]
    whole = data["attribution"]["queries"][3]["text"].rsplit(".", 1)[1]
    assert whole.startswith(cut) and len(cut) == len("BonusRul")
    said_of = json.dumps(data)
    for real in ("bonus-night-worker", "NIGHTHOUSE", "nightclose", "BNSX", "0123456789ABCDEF0123456789ABCDEF01234567", "1111111111-2222222222"):
        assert real not in said_of, real
    assert re.fullmatch(r"S-1-5-21-\d+-\d+-\d+-500", data["accounts"][0]["sid"]) and data["accounts"][1]["sid"] == "S-1-5-32-544"
    assert "sp_who2 shows who waits" in pages["index.html"] and data["jobs"]["jobs"][1]["name"] == "syspolicy_purge_history"
    assert answer["names_by_kind"]["procedure"] == sum(kind == "procedure" for kind in names.kinds.values())


@pytest.mark.parametrize("missed", ["usp_CancelBooking_ByCustomer", "GetMachineTypes", "Pay - RosterBonus - Every Night"])
def test_a_build_whose_scrub_missed_a_name_is_refused_and_deleted(build, monkeypatch, missed):
    """The mapping loses one name on its way; what was read off the capture still holds it."""
    real = pseudonym.Mapping.add
    monkeypatch.setattr(pseudonym.Mapping, "add", lambda self, term, kind, **k: "" if missed in (term, "Pay - RosterBonus - Every Night")
                        and term in (missed, "RosterBonus") else real(self, term, kind, **k))

    with pytest.raises(showcase.ShowcaseError, match=missed):
        build()

    assert not build.out.exists()


def test_a_value_of_a_statement_is_replaced_between_its_quotes_alone(build, monkeypatch):
    page = build.out.parent / "pages" / "index.html"
    page.write_text(PAGE.replace("shows who waits", "shows who waits for NORTHWIND"), "utf-8")

    _answer, pages = build()

    said = json.loads(pages["server-metrics_a.json"])["attribution"]["queries"][1]["text"]
    assert re.search(r"WHEN '[A-Z]+\d*' THEN N'[A-Z][a-z]+\d*' WHEN 'Normal'", said) and "NORTHWIND" not in said and "Nwd" not in said
    assert "waits for NORTHWIND" in pages["index.html"]
    assert re.search(r"FROM \w+\.(\w+) WHERE T = '\1'", said) and "Gantry" not in said, "a table's name is that table's in quotes too"


def test_a_comment_goes_whole_and_the_code_behind_it_stays(build):
    _answer, pages = build()

    said = json.loads(pages["server-metrics_a.json"])["attribution"]["queries"][2]["text"]
    assert re.fullmatch(r"/\* a note \*/ SELECT 1 -- a note SELECT [A-Z][a-z]+Count", said)


@pytest.mark.parametrize("text", ["SELECT 1 --,convert(char(10), b.gate, 120) x", "SELECT /*+ INDEX(a GATE_IX1) */ 1", "SELECT 1 --exec a.b 'x' "])
def test_code_that_is_commented_out_is_no_prose(text):
    assert "note" not in dict(showcase_names.read_sql(text)).values()


def test_a_value_left_in_a_statement_is_refused(build, monkeypatch):
    real = pseudonym.Mapping.add
    monkeypatch.setattr(pseudonym.Mapping, "add", lambda self, term, kind, **k: "" if term == "'Nwd'" else real(self, term, kind, **k))

    with pytest.raises(showcase.ShowcaseError, match="'Nwd'"):
        build()


def test_a_databases_name_joined_to_a_date_is_looked_for_too(build, monkeypatch):
    """`PAYROLL_77R2_LOG_20260916.trn` is no whole word of the name, and says it."""
    names = _learned()
    (build.out).mkdir()
    (build.out / "a.json").write_text('{"file": "PAYROLL_77R2_LOG_20260916.trn", "word": "xPAYROLL_77R2x"}', "utf-8")

    assert showcase_names.left_in(build.out, names, capture=set(), own=frozenset()) == ["PAYROLL_77R2"]


def _with(build, record, **request):
    """The answer's last series, of a build whose capture has ``record`` too."""
    source = build.out.parent / "pages" / "server-metrics_a.json"
    data = json.loads(source.read_text("utf-8"))
    data["series"].append(record)
    source.write_text(json.dumps(data), "utf-8")
    return json.loads(build(**request)[1]["server-metrics_a.json"])["series"][-1]


@pytest.mark.parametrize("database, folder", [("PAYROLL_77R2", "payroll_77r2"), ("NIGHTPAY_Prod", "NIGHTPAY_Prod")],
                         ids=["called in small letters", "known by a message alone"])
def test_a_folder_called_by_its_database_leaves_the_name_to_the_database(build, database, folder):
    said = _with(build, {"code": "BACKUP_LAST_RESULT", "item": "x", "message":
                         f"database={database}, example=F:\\backup\\{folder}\\{database}_LOG_20260916.trn"})["message"]

    made = re.search(r"database=(\w+),", said).group(1)
    assert made != database and f"{made}\\{made}_LOG_20260916.trn" in said


def test_a_folder_called_by_a_machine_leaves_the_name_to_the_machine(build, monkeypatch):
    monkeypatch.setattr(showcase.identifier_scan, "collect_identifiers", lambda _data_dir=None: {"PAYSQL_01": "host"})

    said = _with(build, {"code": "x", "item": "x", "message": "PAYSQL_01 keeps F:\\backup\\PAYSQL_01\\a_20260916.bak"})["message"]

    assert re.fullmatch(r"(host-\d+) keeps F:\\backup\\\1\\a_20260916\.bak", said)


@pytest.mark.parametrize("request_, stands", [({}, "failed_login"), ({"extra_terms": {"failed_login": "host"}}, "host-")],
                         ids=["read off a page as a domain", "named by hand"])
def test_a_metrics_code_stays_whole_whatever_a_machine_is_called(build, request_, stands):
    said = _with(build, {"code": "SECURITY_FAILED_LOGINS", "item": "failed_login\\bonus_reader", "message": "failed_login, count=3"}, **request_)

    assert said["code"] == "SECURITY_FAILED_LOGINS" and said["message"].startswith(stands)


def test_a_name_of_a_known_form_is_refused_though_nothing_learned_it(build, monkeypatch):
    """A place nobody thought of: the reading is empty, and the form alone finds the name in what was written."""
    monkeypatch.setattr(showcase_names, "learn", lambda *a, **k: showcase_names.Names())

    with pytest.raises(showcase.ShowcaseError, match="FK_RosterBonus_Rule|IX_RosterBonus_Stamp|usp_"):
        build()


def test_a_made_up_name_is_never_a_real_one():
    made = pseudonym.table("OldName")

    mapping = pseudonym.Mapping({"OldName": "table"}, avoid=[made.upper()])

    assert mapping.apply("OldName") not in (made, "OldName")


def test_two_procedures_never_share_a_made_up_name():
    real = [f"usp_Step{number}_Run" for number in range(700)]

    mapping = pseudonym.Mapping(dict.fromkeys(real, "procedure"))

    assert len({mapping.apply(name) for name in real}) == 700


@pytest.mark.parametrize("text, same", [("OpenInventory", True), ("datacenter", True), ("PROD_VENT_2", False), ("VENTerp", False),
                                        ("erpVent", False), ("ErpVentRun", False)])
def test_four_letters_in_the_middle_of_a_word_are_letters_of_it(text, same):
    mapping = pseudonym.Mapping()
    mapping.add("VENT", "host", loose=True)
    mapping.add("ACE", "host", loose=True)

    assert (mapping.apply(text) == text) is same


def test_a_name_of_several_words_begins_and_ends_with_a_word(build):
    mapping = pseudonym.Mapping({"NT GROUP": "host"})
    mapping.add("NT GROUP", "host", loose=True)

    assert mapping.apply("the Assistant Group, NT GROUPS") == "the Assistant Group, NT GROUPS"
    assert "GROUP" not in mapping.apply("NT GROUP\\a, x_NT GROUP_y")
    mapping.add("-- ask Lu", "note")
    assert mapping.apply("SELECT 1 -- ask Lucy") == "SELECT 1 -- a notecy", "one cut shorter than any that was read"


def test_an_account_every_windows_has_is_of_no_companys_domain(build):
    said = _with(build, {"code": "SECURITY_SERVER_PRINCIPALS", "item": "NT SERVICE\\MSSQLSERVER", "message": "the Assistant Service runs, and NT SERVICE"})

    assert said["message"] == "the Assistant Service runs, and NT SERVICE"


def test_a_code_of_the_product_and_the_digits_of_a_hash_stay_whole():
    mapping = pseudonym.Mapping({"failed_login": "host", "ACE": "host"})
    for name in ("failed_login", "ACE"):
        mapping.add(name, "host", loose=True)
    mapping.keep_words([], ["SECURITY_FAILED_LOGINS"])

    for whole in ("SECURITY_FAILED_LOGINS", "0x7E46ACE0AF3A3F1A", "9fb0ace1-0000-4000-8000-00000ACE0001"):
        assert mapping.apply(whole) == whole
    mapping.add_pair("77-8", "113-9", bounded=True)
    assert mapping.apply("9fb0d962-939f-4b77-8d5b-000000000001") == "9fb0d962-939f-4b113-9d5b-000000000001", "the checker reads a machine in it"
    for named in ("ACE-01", "ACE_LOG_20260916", "my_failed_login_2"):
        assert "ace" not in mapping.apply(named).casefold().split("-")[0] and mapping.apply(named) != named


@pytest.mark.parametrize("real, like", [("GATE_DATE", r"[A-Z]+(_[A-Z]+)*_DATE"), ("gateCode", r"[a-z]+([A-Z][a-z]+)*Code"),
                                        ("PayRunId", r"([A-Z][a-z]+)+Id"), ("gate_no", r"[a-z]+(_[a-z]+)*_no")])
def test_a_column_keeps_how_it_is_written_and_what_its_last_word_says(real, like):
    assert re.fullmatch(like, pseudonym.column(real)) and pseudonym.column(real) != real


def test_a_statements_plain_words_are_left_where_they_name_no_object():
    found = dict(showcase_names.read_sql("SELECT qty, status, m.Colour FROM shop.Machine m WHERE note = 'done' -- by OldRobot2"))

    assert found == {"Machine": "table", "shop": "schema", "'done'": "value", "OldRobot2": "column"}


def test_a_hyphen_between_a_name_and_a_number_hides_neither():
    mapping = pseudonym.Mapping({"RosterId": "column", "Roster": "table"})

    assert mapping.apply("a.RosterId-1") == f"a.{pseudonym.column('RosterId')}-1"
    assert mapping.apply("roster-like") == "roster-like"


@pytest.mark.parametrize("text, passes", [
    ("closed by the sweep of ended runs (1.506, 2.7.0.4) from the run's claim", True), ("abandoned (2.7.0.4)", True),
    ("abandoned (2.7.0.4), and 2.7.0.4 answered", False), ("listens on 2.7.0.4", False), ("(2.7.3.4)", False), ("(9.7.0.4)", False),
])
def test_a_number_of_this_projects_own_work_is_no_address(tmp_path, monkeypatch, text, passes):
    monkeypatch.setattr(showcase.identifier_scan, "collect_identifiers", lambda _data_dir=None: {"192.0.2.77": "address"})
    page = tmp_path / "out" / "restore.html"
    page.parent.mkdir()
    page.write_text(f"<p>{text}</p>", "utf-8")

    assert (showcase.certify(page.parent) == []) is passes


def test_a_shared_folder_of_one_plain_word_is_replaced_in_its_cells_and_let_be_elsewhere(build):
    """2.10.0.44: 58 shares, and 30 of their folders were a team, a person, a customer: plain words, which are left everywhere, so the
    pages of a release were certified clean with all of them. In these cells a word is always somebody's."""
    page = build.out.parent / "pages" / "index.html"
    page.write_text(PAGE.replace("shows who waits", "shows who waits for Harker of Payroll"), "utf-8")
    _answer, pages = build()

    table = next(one for one in json.loads(pages["server-metrics_a.json"])["tables"] if one["key"] == "shares")
    row, change = table["rows"][1]["cells"], table["changes"][0]
    said = json.dumps(table)
    assert not [real for real in ("Harker", "Payroll", "NIGHT-FS", "BONUS") if real in said]
    assert row["path"].startswith("D:\\") and row["path"].count("\\") == 2
    assert re.fullmatch(r"\S+\\Domain Users write; \S+\\\S+ read", row["through_the_share"]) and row["anyone_in_the_folder"] == "Everyone write"
    assert change["item"] == f"share:{row['share']}" and change["said"] == f"share:{row['share']}: named accounts only -> anyone writes"
    assert "for Harker of Payroll" in pages["index.html"], "a plain word of the prose is the prose's"


def test_a_shared_folder_the_scrub_missed_is_refused(build, monkeypatch):
    monkeypatch.setattr(showcase_names, "cell_replacements", lambda *_: {})
    with pytest.raises(showcase.ShowcaseError, match="Harker"):
        build()
