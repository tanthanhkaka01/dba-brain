"""Analysis Services has administrators of its own, and nothing said who they are.

It ran on two servers of one estate, on one of them with its port open to the network (2026-12-30). SQL Server's logins and roles say
nothing of it: whoever is in its role reads every cube and gives rights on them, and by default so does every administrator of the host.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from dbabrain.reports.server_tables import build_tables

ROOT = Path(__file__).resolve().parents[2] / "dbabrain"
SCRIPT = ROOT / "metrics" / "collectors" / "os" / "windows" / "041_security_analysis_services.ps1"
TEXT = SCRIPT.read_text(encoding="utf-8")
CODE = re.sub(r"\s+", " ", " ".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("#")))
TABLES = json.loads((ROOT / "reports" / "catalogue" / "reports_config.json").read_text(encoding="utf-8"))["server_tables"]


def _table(*rows):
    given = [{"metric_code": "SECURITY_ANALYSIS_SERVICES", "metric_item": item, "metric_value": value, "metric_unit": unit, "status": "LOGGING",
              "message": message, "collected_at": "2026-12-30T07:00:00Z"} for item, value, unit, message in rows]
    return next((one for one in build_tables(given, [], TABLES) if one["key"] == "analysis_services"), None)


COUNT = ("analysis_services", "1", "summary", "installed=default | account=x")


@pytest.mark.skipif(os.name != "nt", reason="asks a Windows host")
def test_a_host_answers_whether_it_has_one_or_not():
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT)], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    rows = {row["metric_item"]: row for row in json.loads(done.stdout)}
    assert rows["analysis_services"]["metric_unit"] == "summary" and {row["status"] for row in rows.values()} == {"LOGGING"}


def test_the_service_is_asked_and_nothing_of_it_is_changed():
    assert "Roles | Where-Object { $_.ID -eq 'Administrators' }" in CODE and "DISCOVER_XML_METADATA" in CODE, "by either client the host may have"
    for word in (".Update(", ".Add(", ".Drop(", "Alter", "Restart-Service", "Set-", "Out-File", "WriteAll"):
        assert word not in CODE, word


def test_a_service_that_does_not_answer_is_said_to_be_unread_and_its_settings_stand():
    assert "if ($service.State -ne 'Running') { throw" in CODE and 'New-MetricRow "admin:$instance" \'unreadable\' \'unreadable\'' in CODE
    table = _table(COUNT, ("setting:default:the host's Administrators", "administrators", "setting",
                           "instance=default | kind=setting | what=the host's Administrators | state=administrators | detail=x"),
                   ("admin:default", "unreadable", "unreadable", "who administers it is not read as x: refused"))
    assert len(table["rows"]) == 1 and table["notRead"][0]["section"] == "admin:default"


def test_a_host_without_it_has_no_table_and_one_that_lets_anybody_in_has_an_advice():
    assert _table(("analysis_services", "0", "summary", "installed=none | account=x")) is None
    table = _table(COUNT, ("setting:default:who does not say who he is", "let in", "setting",
                           "instance=default | kind=setting | what=who does not say who he is | state=let in | detail=RequireClientAuthentication"),
                   ("admin:default:HOST\\anna", "administrator", "administrator",
                    "instance=default | kind=administrator | what=HOST\\anna | state=administrator | detail=a member | sid=S-1"))
    assert [bool(row["remark"]) for row in table["rows"]] == [True, False] and "without signing in" in table["rows"][0]["remark"]
