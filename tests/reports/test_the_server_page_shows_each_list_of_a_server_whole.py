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
from dbabrain.reports import page_texts, server_report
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


def test_a_remark_on_a_port_is_for_the_one_the_network_can_reach():
    table = _table("ports", [_port("tcp", 5900, scope="loopback"), _port("tcp", 23), _port("udp", 23)])
    assert [bool(row["remark"]) for row in table["rows"]] == [True, False, False] and table["rows"][0]["cells"]["port"] == 23.0


def test_a_setting_has_a_remark_only_at_the_value_it_is_about():
    on, off = (_table("instance_settings", [_row("SQL_CONFIGURATION", "xp_cmdshell", value, "Enable or disable command shell")]) for value in ("1", "0"))
    assert on["rows"][0]["remark"] and not off["rows"][0]["remark"]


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
    change(document["server_tables"][0])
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


# -- the page ---------------------------------------------------------------------------------------------------------- #
PAGE = """
const esc = s => String(s ?? "").replace(/</g, "&lt;"), when = s => s;
%(source)s
const cells = {}, act = () => { const on = {}; return {on, value: "", addEventListener: (kind, does) => { on[kind] = does; }, setAttribute(k, v) { this[k] = v; }}; };
const html = serverTablesBlock(%(tables)s);
const find = act(), heads = [...html.matchAll(/data-st-sort="(\\d+)"/g)].map(act);
const document = {querySelector: () => html.includes("data-st-find") ? find : null, querySelectorAll: () => heads, getElementById: id => (cells[id] ??= {})};
bindServerTables();
const shown = () => [...(cells["st-rows-0"] || {innerHTML: ""}).innerHTML.matchAll(/<tr><td[^>]*>([^<]*)/g)].map(m => m[1]);
const out = [];
%(steps)s
process.stdout.write(JSON.stringify({html, out, count: (cells["st-count-0"] || {}).textContent}));
"""


def _page(tables, steps=""):
    text = TEMPLATE.read_text(encoding="utf-8")
    block = text[text.index("let SERVER_TABLES = [];"):text.index("/* ---------- Capacity forecast")]
    done = subprocess.run([NODE, "-"], input=PAGE % {"source": block, "tables": json.dumps(tables), "steps": steps}, capture_output=True, text=True, encoding="utf-8", timeout=60)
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
    assert "+ serverTablesBlock(d.tables)" in text and re.search(r"^\s*bindServerTables\(\);", text, re.MULTILINE)
