"""``daemon --print-service`` prints a unit or a task that keeps the daemon up, and changes nothing (2.10.0.34).

The guide named systemd and Task Scheduler and left the rest to its reader. A task made in the usual way ends the daemon after 72 hours, and
its *restart on failure* looks at no exit code, so a daemon that had died stayed down.
"""

from __future__ import annotations

import configparser
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from dbabrain.jobs import daemon, service_unit

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


def _unit(**facts):
    said = service_unit.text(service_unit.SYSTEMD, **{"root": Path("/opt/dba brain"), "config": Path("/opt/dba brain/config.json"),
                                                      "python": "/opt/venv/bin/python3", "user": "dba", **facts})
    unit = configparser.ConfigParser(interpolation=None, strict=False)
    unit.optionxform = str
    unit.read_string(said)
    return unit


def _task(**facts):
    return ET.fromstring(service_unit.text(service_unit.TASK, **{"root": Path(r"D:\dba & co"), "config": Path(r"D:\dba & co\config.json"),
                                                                 "python": r"C:\Py\python.exe", "user": r"ACME\dba", **facts}))


def test_the_unit_starts_it_again_whatever_it_ended_with_and_ends_what_it_started():
    unit = _unit()
    service = unit["Service"]
    assert service["Restart"] == "always" and service["KillMode"] == "control-group" and service["User"] == "dba"
    assert Path(service["WorkingDirectory"]).as_posix() == "/opt/dba brain"
    assert unit["Install"]["WantedBy"] == "multi-user.target"


@pytest.mark.parametrize("path, written", [("/opt/x/python", "/opt/x/python"), ("/opt/a b/python", '"/opt/a b/python"'), ("/opt/100%$x", "/opt/100%%$$x")])
def test_a_path_is_one_word_of_the_unit_as_systemd_reads_it(path, written):
    assert _unit(python=path)["Service"]["ExecStart"].startswith(f"{written} -m dbabrain.jobs.daemon --config ")


def test_the_task_has_no_time_limit_and_is_started_again_within_minutes():
    task = _task()
    assert task.findtext("t:Settings/t:ExecutionTimeLimit", namespaces=NS) == "PT0S", "72 hours unless it says otherwise"
    assert task.findtext("t:Settings/t:MultipleInstancesPolicy", namespaces=NS) == "IgnoreNew"
    assert task.findtext("t:Triggers/t:TimeTrigger/t:Repetition/t:Interval", namespaces=NS) == "PT5M"
    assert task.find("t:Triggers/t:BootTrigger", NS) is not None
    assert task.findtext("t:Actions/t:Exec/t:WorkingDirectory", namespaces=NS) == r"D:\dba & co"
    assert task.findtext("t:Actions/t:Exec/t:Arguments", namespaces=NS) == r'-m dbabrain.jobs.daemon --config "D:\dba & co\config.json"'


@pytest.mark.parametrize("kind", service_unit.KINDS)
def test_no_passphrase_is_in_what_is_printed_and_the_steps_ask_for_it(kind, monkeypatch):
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", "the passphrase of this shell")
    said = service_unit.text(kind, root=Path("/x"), config=Path("/x/config.json")) + service_unit.steps(kind)
    assert "the passphrase of this shell" not in said
    assert "read -rsp" in said or "-AsSecureString" in said


def test_the_option_prints_the_text_alone_on_stdout_and_starts_nothing(capsys, monkeypatch):
    monkeypatch.setattr(daemon, "install_shutdown_handlers", lambda: pytest.fail("the daemon was started"))
    assert daemon.main(["--print-service", "systemd"]) == 0
    said = capsys.readouterr()
    assert said.out.splitlines()[-1] == "WantedBy=multi-user.target" and "[Unit]" in said.out and "systemctl" not in said.out
    assert "systemctl daemon-reload" in said.err
    assert daemon.main(["--print-service", "task"]) == 0
    ET.fromstring("\n".join(line for line in capsys.readouterr().out.splitlines() if not line.startswith("[dbabrain.config]")))


def test_with_no_kind_it_is_this_hosts_own():
    assert service_unit.text("", root=Path("/x"), config=Path("/x/c.json")) == service_unit.text(service_unit.for_this_host(), root=Path("/x"), config=Path("/x/c.json"))
